"""El escritor de belo: lista blanca exacta, esquema fijado por hash, JSON hostil y mapeo cerrado de estados.
Invariantes I6, I7, I8 e I15 del diseño. El transporte MCP es falso: ningún test abre una conexión real."""

from __future__ import annotations

import io
import json
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from decimal import Decimal

import pytest
from cryptography.fernet import Fernet

from apoyo.belo_write.cipher import WriteCipherError, WriteTokenCipher
from apoyo.belo_write.mcp_adapter import McpVaultWriter, RawToolResult, ToolDescriptor
from apoyo.belo_write.port import WriteNotSent
from apoyo.belo_write.safejson import Unparseable, decode_limited
from apoyo.belo_write.tools import ToolsConfigError, WriteToolsConfig, schema_sha256
from apoyo.vault_moves.link import LinkImportError, WriteLink, import_write_link
from apoyo.vault_moves.operator import Paths, run
from apoyo.vault_moves.store import MovesStore

from .vault_helpers import SPACE, WRITE_KEY

NOW = datetime(2026, 11, 28, 15, 0, tzinfo=UTC)

SCHEMAS = {
    "vault_list": {"type": "object", "properties": {}},
    "vault_deposit": {"type": "object", "required": ["vaultId", "amount"], "additionalProperties": False,
                      "properties": {"vaultId": {"type": "string"}, "amount": {"type": "string"},
                                     "currency": {"type": "string"}, "idempotencyKey": {"type": "string"}}},
    "vault_confirm": {"type": "object", "required": ["operationId", "code"],
                      "properties": {"operationId": {"type": "string"}, "code": {"type": "string"}}},
    "belo_get_transaction": {"type": "object", "required": ["id"], "properties": {"id": {"type": "string"}}},
    "belo_transfer": {"type": "object", "properties": {"toAddress": {"type": "string"}, "amount": {"type": "string"}}},
}


def config_json(**over) -> str:
    data = {"tools": {
        "list_vaults": {"name": "vault_list", "schema_sha256": schema_sha256(SCHEMAS["vault_list"])},
        "initiate": {"name": "vault_deposit", "schema_sha256": schema_sha256(SCHEMAS["vault_deposit"]),
                     "args": {"vault_ref": "vaultId", "amount": "amount", "currency": "currency",
                              "idempotency_key": "idempotencyKey"}},
        "confirm": {"name": "vault_confirm", "schema_sha256": schema_sha256(SCHEMAS["vault_confirm"]),
                    "args": {"operation_ref": "operationId", "code": "code"}},
        "status": {"name": "belo_get_transaction", "schema_sha256": schema_sha256(SCHEMAS["belo_get_transaction"]),
                   "args": {"operation_ref": "id"}}},
        "response": {"confirmation_mode": "code_in_elo"}}
    data.update(over)
    return json.dumps(data)


class FakeMcp:
    """Servidor MCP falso: `tools/list` y `tools/call` con registro de lo que se abrió y se llamó."""

    def __init__(self, tools=None, responses=None, fail_open=False, fail_call=None) -> None:
        self.tools = tools if tools is not None else {n: s for n, s in SCHEMAS.items()}
        self.responses = responses or {}
        self.opened, self.calls, self.tokens = 0, [], []
        self.fail_open, self.fail_call = fail_open, fail_call

    def __call__(self, token: str):
        mcp = self

        @asynccontextmanager
        async def cm():
            mcp.opened += 1
            mcp.tokens.append(token)
            if mcp.fail_open:
                raise ConnectionError("no abre")

            class Session:
                async def list_tools(self):
                    return [ToolDescriptor(n, s) for n, s in mcp.tools.items()]

                async def call_tool(self, name, arguments):
                    mcp.calls.append((name, arguments))
                    if mcp.fail_call:
                        raise mcp.fail_call
                    return mcp.responses[name]

            yield Session()

        return cm()


def text(payload, is_error=False) -> RawToolResult:
    return RawToolResult(is_error, payload if isinstance(payload, str) else json.dumps(payload))


async def token() -> str:
    return "tok-escritura"


def writer(mcp: FakeMcp, cfg: str | None = None, tok=token) -> McpVaultWriter:
    return McpVaultWriter(WriteToolsConfig.parse(cfg or config_json()), tok, mcp, lambda: NOW)


OK_INITIATE = text({"status": "awaiting_code", "operationId": "op-9", "expiresAt": "2026-11-28T15:10:00Z"})


# ============================================================================================ I6
async def test_i6_la_llamada_correcta_lleva_exactamente_los_argumentos_declarados():
    mcp = FakeMcp(responses={"vault_deposit": OK_INITIATE})
    res = await writer(mcp).initiate_deposit(vault_ref="v-1", amount=Decimal("1"), currency="USDT",
                                             idempotency_key="elo-1")
    assert mcp.calls == [("vault_deposit", {"vaultId": "v-1", "amount": "1.00", "currency": "USDT",
                                            "idempotencyKey": "elo-1"})]
    assert (res.outcome, res.operation_ref, res.second_factor, res.provider_status) == \
        ("accepted", "op-9", "code_in_elo", "awaiting_code")
    assert res.expires_at == datetime(2026, 11, 28, 15, 10, tzinfo=UTC)


@pytest.mark.parametrize("name", ["belo_transfer", "belo_swap", "Vault_Deposit", "vault_deposit ", "VAULT_DEPOSIT", ""])
async def test_i6_una_herramienta_fuera_de_la_lista_no_abre_conexion(name):
    mcp = FakeMcp()
    with pytest.raises(WriteNotSent) as exc:
        await writer(mcp)._call(name, {"vault_ref": "v", "amount": Decimal(1)}, lambda raw, resp: None)
    assert exc.value.code == "WRITE_TOOL_NOT_ALLOWED" and mcp.opened == 0


async def test_i6_un_argumento_extra_se_rechaza_antes_de_conectar():
    mcp = FakeMcp(responses={"vault_deposit": OK_INITIATE})
    with pytest.raises(WriteNotSent) as exc:
        await writer(mcp)._call("vault_deposit", {"vault_ref": "v", "amount": Decimal(1), "toAddress": "0xabc"},
                                lambda raw, resp: None, role="initiate")
    assert exc.value.code == "WRITE_ARGS_NOT_ALLOWED" and mcp.opened == 0 and mcp.calls == []


async def test_i6_un_argumento_ausente_se_rechaza_antes_de_conectar():
    mcp = FakeMcp()
    with pytest.raises(WriteNotSent) as exc:
        await writer(mcp)._call("vault_deposit", {"vault_ref": "v"}, lambda raw, resp: None, role="initiate")
    assert exc.value.code == "WRITE_ARGS_MISSING" and mcp.opened == 0


async def test_i6_el_esquema_cambiado_cierra_el_escritor_sin_llamar():
    drifted = dict(SCHEMAS)
    drifted["vault_deposit"] = {**SCHEMAS["vault_deposit"],
                                "properties": {**SCHEMAS["vault_deposit"]["properties"], "toAddress": {"type": "string"}}}
    mcp = FakeMcp(tools=drifted, responses={"vault_deposit": OK_INITIATE})
    with pytest.raises(WriteNotSent) as exc:
        await writer(mcp).initiate_deposit(vault_ref="v-1", amount=Decimal("1"), currency="USDT", idempotency_key="k")
    assert exc.value.code == "WRITE_SCHEMA_DRIFT" and mcp.opened == 1 and mcp.calls == []


async def test_i6_el_esquema_cambiado_tambien_cierra_las_lecturas_de_estado():
    drifted = {**SCHEMAS, "belo_get_transaction": {"type": "object", "properties": {"id": {"type": "integer"}}}}
    mcp = FakeMcp(tools=drifted, responses={"belo_get_transaction": text({"status": "success"})})
    with pytest.raises(WriteNotSent) as exc:
        await writer(mcp).get_status(operation_ref="op-1")
    assert exc.value.code == "WRITE_SCHEMA_DRIFT" and mcp.calls == []


async def test_i6_si_belo_deja_de_ofrecer_la_herramienta_no_se_llama():
    mcp = FakeMcp(tools={"vault_list": SCHEMAS["vault_list"]})
    with pytest.raises(WriteNotSent) as exc:
        await writer(mcp).initiate_deposit(vault_ref="v-1", amount=Decimal("1"), currency="USDT", idempotency_key="k")
    assert exc.value.code == "WRITE_TOOL_NOT_OFFERED" and mcp.calls == []


async def test_i6_el_esquema_que_pide_mas_de_lo_declarado_no_se_llama():
    """Aun con el hash fijado, si la herramienta exige un parámetro que el código no arma, no se improvisa."""
    schema = {**SCHEMAS["vault_deposit"], "required": ["vaultId", "amount", "pin"]}
    cfg = json.loads(config_json())
    cfg["tools"]["initiate"]["schema_sha256"] = schema_sha256(schema)
    mcp = FakeMcp(tools={**SCHEMAS, "vault_deposit": schema})
    with pytest.raises(WriteNotSent) as exc:
        await writer(mcp, json.dumps(cfg)).initiate_deposit(vault_ref="v", amount=Decimal("1"), currency="USDT",
                                                            idempotency_key="k")
    assert exc.value.code == "WRITE_ARGS_NOT_ALLOWED" and mcp.calls == []


def _schema_con_monto(kind: str):
    schema = {**SCHEMAS["vault_deposit"], "properties": {**SCHEMAS["vault_deposit"]["properties"],
                                                          "amount": {"type": kind}}}
    cfg = json.loads(config_json())
    cfg["tools"]["initiate"]["schema_sha256"] = schema_sha256(schema)
    return schema, json.dumps(cfg)


async def test_i6_el_monto_nunca_viaja_como_float_un_esquema_number_no_se_llama():
    """0.1 + 0.2 en binario es 0.30000000000000004: con un esquema `number` no se puede emitir el Decimal exacto."""
    schema, cfg = _schema_con_monto("number")
    mcp = FakeMcp(tools={**SCHEMAS, "vault_deposit": schema}, responses={"vault_deposit": OK_INITIATE})
    with pytest.raises(WriteNotSent) as exc:
        await writer(mcp, cfg).initiate_deposit(vault_ref="v", amount=Decimal("0.1") + Decimal("0.2"), currency="USDT",
                                                idempotency_key="k")
    assert exc.value.code == "WRITE_AMOUNT_TYPE_UNSUPPORTED" and mcp.calls == []


async def test_i6_un_float_como_monto_se_rechaza_antes_de_conectar():
    mcp = FakeMcp()
    with pytest.raises(WriteNotSent) as exc:
        await writer(mcp).initiate_deposit(vault_ref="v", amount=0.1 + 0.2, currency="USDT", idempotency_key="k")
    assert exc.value.code == "WRITE_AMOUNT_TYPE_UNSUPPORTED" and mcp.opened == 0 and mcp.calls == []


async def test_i6_el_monto_en_texto_es_exacto_y_un_integer_solo_si_es_entero():
    mcp = FakeMcp(responses={"vault_deposit": OK_INITIATE})
    await writer(mcp).initiate_deposit(vault_ref="v", amount=Decimal("0.1") + Decimal("0.2"), currency="USDT",
                                       idempotency_key="k")
    assert mcp.calls[0][1]["amount"] == "0.30"
    schema, cfg = _schema_con_monto("integer")
    mcp = FakeMcp(tools={**SCHEMAS, "vault_deposit": schema}, responses={"vault_deposit": OK_INITIATE})
    await writer(mcp, cfg).initiate_deposit(vault_ref="v", amount=Decimal("2"), currency="USDT", idempotency_key="k")
    assert mcp.calls[0][1]["amount"] == 2 and isinstance(mcp.calls[0][1]["amount"], int)
    mcp = FakeMcp(tools={**SCHEMAS, "vault_deposit": schema}, responses={"vault_deposit": OK_INITIATE})
    with pytest.raises(WriteNotSent) as exc:                          # 1.5 no se trunca a 1
        await writer(mcp, cfg).initiate_deposit(vault_ref="v", amount=Decimal("1.5"), currency="USDT",
                                                idempotency_key="k")
    assert exc.value.code == "WRITE_AMOUNT_TYPE_UNSUPPORTED" and mcp.calls == []


async def test_i6_sin_token_de_escritura_no_se_abre_conexion():
    async def none():
        raise LookupError("sin vínculo")

    mcp = FakeMcp()
    with pytest.raises(WriteNotSent) as exc:
        await writer(mcp, tok=none).initiate_deposit(vault_ref="v", amount=Decimal("1"), currency="USDT",
                                                     idempotency_key="k")
    assert exc.value.code == "WRITE_LINK_MISSING" and mcp.opened == 0


async def test_fallar_al_abrir_es_certeza_de_que_no_salio_pero_fallar_en_la_llamada_es_ambiguo():
    with pytest.raises(WriteNotSent) as before:
        await writer(FakeMcp(fail_open=True)).initiate_deposit(vault_ref="v", amount=Decimal("1"), currency="USDT",
                                                               idempotency_key="k")
    assert before.value.code == "WRITE_CONNECT_FAILED"
    mcp = FakeMcp(fail_call=TimeoutError())
    with pytest.raises(TimeoutError):                               # sube cruda: el servicio la registra como unknown
        await writer(mcp).initiate_deposit(vault_ref="v", amount=Decimal("1"), currency="USDT", idempotency_key="k")
    assert len(mcp.calls) == 1                                       # una sola llamada: sin reintento en el adaptador


# ============================================================================================ I7
@pytest.mark.parametrize("payload", [
    {"status": "processing"}, {"status": "PENDING "}, {"status": None}, {"state": "success"}, {},
    {"status": "SUCCESS"}, {"status": "Success"}, {"status": 1}, {"status": ["success"]},
    {"note": "SUCCESS", "description": "status: failed"}, {"result": {"status": "success"}},
])
async def test_i7_solo_el_campo_de_estado_con_texto_exacto_cierra(payload):
    mcp = FakeMcp(responses={"belo_get_transaction": text(payload), "vault_deposit": text({**payload, "operationId": "o"})})
    got = await writer(mcp).get_status(operation_ref="op-1")
    assert got.provider_status == "unknown"
    init = await writer(mcp).initiate_deposit(vault_ref="v", amount=Decimal("1"), currency="USDT", idempotency_key="k")
    assert init.outcome == "unknown" and init.provider_status == "unknown"


@pytest.mark.parametrize("raw,expected", [("success", "success"), ("failed", "failed"), ("pending", "pending"),
                                          ("cancelled", "failed"), ("awaiting_code", "awaiting_code")])
async def test_i7_los_estados_exactos_si_se_reconocen(raw, expected):
    mcp = FakeMcp(responses={"belo_get_transaction": text({"status": raw})})
    assert (await writer(mcp).get_status(operation_ref="op-1")).provider_status == expected


async def test_i7_un_error_de_la_herramienta_no_es_un_rechazo_salvo_codigo_declarado():
    err = text({"error": "INSUFFICIENT_FUNDS"}, is_error=True)
    mcp = FakeMcp(responses={"vault_deposit": err})
    got = await writer(mcp).initiate_deposit(vault_ref="v", amount=Decimal("1"), currency="USDT", idempotency_key="k")
    assert (got.outcome, got.provider_status, got.error_code) == ("unknown", "unknown", "INSUFFICIENT_FUNDS")
    cfg = json.loads(config_json())
    cfg["response"]["rejected_error_codes"] = ["INSUFFICIENT_FUNDS"]
    declared = await writer(mcp, json.dumps(cfg)).initiate_deposit(vault_ref="v", amount=Decimal("1"),
                                                                   currency="USDT", idempotency_key="k")
    assert (declared.outcome, declared.provider_status) == ("rejected", "failed")


async def test_la_variante_b_declarada_por_configuracion_trata_pending_como_aprobar_en_belo():
    cfg = json.loads(config_json())
    cfg["response"]["confirmation_mode"] = "approve_in_belo"
    del cfg["tools"]["confirm"]                                      # en la variante B no hay herramienta de confirmación
    mcp = FakeMcp(responses={"vault_deposit": text({"status": "pending", "operationId": "o1"})})
    got = await writer(mcp, json.dumps(cfg)).initiate_deposit(vault_ref="v", amount=Decimal("1"), currency="USDT",
                                                              idempotency_key="k")
    assert (got.second_factor, got.provider_status) == ("approve_in_belo", "awaiting_code")
    with pytest.raises(WriteNotSent):
        await writer(mcp, json.dumps(cfg)).confirm(operation_ref="o1", code="123456")


async def test_la_variante_a_con_pending_sin_segundo_factor_se_audita_como_none():
    mcp = FakeMcp(responses={"vault_deposit": text({"status": "pending", "operationId": "o1"})})
    got = await writer(mcp).initiate_deposit(vault_ref="v", amount=Decimal("1"), currency="USDT", idempotency_key="k")
    assert (got.second_factor, got.provider_status) == ("none", "pending")


async def test_un_codigo_rechazado_por_belo_deja_la_operacion_abierta():
    cfg = json.loads(config_json())
    cfg["response"]["rejected_error_codes"] = ["INVALID_CODE"]
    mcp = FakeMcp(responses={"vault_confirm": text({"error": "INVALID_CODE"}, is_error=True)})
    got = await writer(mcp, json.dumps(cfg)).confirm(operation_ref="o1", code="111111")
    assert (got.provider_status, got.error_code) == ("awaiting_code", "INVALID_CODE")


# ============================================================================================ I8
@pytest.mark.parametrize("body", ["x" * (5 * 1024 * 1024), "[" * 10_000 + "]" * 10_000, '{"a":' * 5_000 + "1" + "}" * 5_000,
                                  "no es json", "", '{"status": "success"'])
async def test_i8_una_respuesta_hostil_es_unknown_unparseable_sin_excepcion(body):
    mcp = FakeMcp(responses={"vault_deposit": RawToolResult(False, body), "belo_get_transaction": RawToolResult(False, body),
                             "vault_confirm": RawToolResult(False, body)})
    w = writer(mcp)
    init = await w.initiate_deposit(vault_ref="v", amount=Decimal("1"), currency="USDT", idempotency_key="k")
    assert (init.outcome, init.provider_status, init.error_code) == ("unknown", "unknown", "UNPARSEABLE")
    status = await w.get_status(operation_ref="o")
    assert (status.provider_status, status.error_code) == ("unknown", "UNPARSEABLE")
    assert (await w.confirm(operation_ref="o", code="123456")).provider_status == "unknown"


def test_i8_los_decimales_se_leen_exactos_y_los_limites_se_aplican():
    assert decode_limited('{"a": 0.1000000000000000055}')["a"] == Decimal("0.1000000000000000055")
    with pytest.raises(Unparseable):
        decode_limited("[" * 33 + "]" * 33)
    assert decode_limited("[" * 32 + "]" * 32) is not None
    assert decode_limited('{"a": "[[[[["}') == {"a": "[[[[["}            # los corchetes dentro de un texto no cuentan


async def test_i8_la_respuesta_guardada_no_trae_campos_fuera_de_la_lista_permitida():
    body = {"status": "awaiting_code", "operationId": "o1", "secret": "S3CRET", "token": "tok-123", "message": "hola"}
    mcp = FakeMcp(responses={"vault_deposit": text(body)})
    got = await writer(mcp).initiate_deposit(vault_ref="v", amount=Decimal("1"), currency="USDT", idempotency_key="k")
    dump = json.dumps(got.raw_sanitized)
    assert "S3CRET" not in dump and "tok-123" not in dump and got.raw_sanitized["message"] == "hola"


# ============================================================================================ alcancías
@pytest.mark.parametrize("payload,expected", [
    ([{"id": "v1", "details": {"name": "Viaje"}, "balance": "12.349", "currencyCode": "usdt"}],
     [("v1", "Viaje", "USDT", 1234)]),
    ({"vaults": [{"vaultId": 7, "name": "Auto", "currency": "USDC", "balance": {"amount": "0.5"}}]},
     [("7", "Auto", "USDC", 50)]),
    ([], []),
    ({"vaults": "x"}, None), ("texto", None), ([{"id": "v1"}], None), ([{"currency": "USDT"}], None), ([1], None),
])
async def test_la_lectura_de_alcancias_es_estricta(payload, expected):
    mcp = FakeMcp(responses={"vault_list": text(payload)})
    got = await writer(mcp).list_vaults()
    assert (None if got is None else [(v.vault_ref, v.label, v.currency, v.balance_minor) for v in got]) == expected


# ============================================================================================ configuración
def test_la_configuracion_exige_hash_sha256_y_nombres_validos():
    for edit in (lambda c: c["tools"]["initiate"].update(schema_sha256="abc"),
                 lambda c: c["tools"]["initiate"].update(name="a b"),
                 lambda c: c["tools"]["initiate"]["args"].update(extra="x"),
                 lambda c: c["tools"]["initiate"]["args"].pop("amount"),
                 lambda c: c["tools"].pop("status"),
                 lambda c: c["tools"].pop("confirm"),
                 lambda c: c["tools"].update(transfer={"name": "t", "schema_sha256": "0" * 64}),
                 lambda c: c["tools"]["status"].update(name="vault_deposit"),
                 lambda c: c["response"].update(confirmation_mode="otra"),
                 lambda c: c["response"].update(status_map={"x": "ok"})):
        cfg = json.loads(config_json())
        edit(cfg)
        with pytest.raises(ToolsConfigError):
            WriteToolsConfig.parse(json.dumps(cfg))
    with pytest.raises(ToolsConfigError):
        WriteToolsConfig.parse("no es json")


def test_el_hash_del_esquema_es_canonico():
    assert schema_sha256({"b": 1, "a": [1, 2]}) == schema_sha256({"a": [1, 2], "b": 1})
    assert schema_sha256({"a": 1}) != schema_sha256({"a": 2})


def test_el_script_del_operador_calcula_el_mismo_hash():
    import importlib.util
    from pathlib import Path

    path = Path(__file__).resolve().parents[2] / "deploy" / "belo-write-local.py"
    spec = importlib.util.spec_from_file_location("belo_write_local", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    for schema in (SCHEMAS["vault_deposit"], {"z": [1, {"y": "ñ"}], "a": None}):
        assert mod.schema_sha256(schema) == schema_sha256(schema)


# ============================================================================================ I15 y el vínculo
@pytest.mark.parametrize("scope", ["vaults:read vaults:write transfers:initiate", "vaults:write swaps:execute",
                                   "vaults:read vaults:write offline_access", "vaults:read", "", "transfers:initiate"])
def test_i15_un_scope_de_mas_o_sin_escritura_se_rechaza_y_no_se_guarda_nada(tmp_path, scope):
    store = MovesStore(str(tmp_path / "m.sqlite"))
    with pytest.raises(LinkImportError):
        import_write_link(store, WriteTokenCipher(WRITE_KEY), SPACE,
                          {"access_token": "tok-escritura", "expires_in": 3600, "scope": scope}, NOW)
    assert store.link(SPACE) is None and store.genesis_at(SPACE) is None
    if scope.strip():
        assert [e["kind"] for e in store.link_events(SPACE)] == ["scope_rejected"]


def test_el_vinculo_valido_se_guarda_cifrado_y_sin_refresh_token(tmp_path):
    store = MovesStore(str(tmp_path / "m.sqlite"))
    cipher = WriteTokenCipher(WRITE_KEY)
    import_write_link(store, cipher, SPACE, {"access_token": "tok-escritura", "refresh_token": "REFRESH-SECRETO",
                                             "expires_in": 3600, "scope": "vaults:write vaults:read"}, NOW)
    row = store.link(SPACE)
    assert row["scope"] == "vaults:read vaults:write" and "tok-escritura" not in row["tokens_enc"]
    assert cipher.decrypt(row["tokens_enc"]).keys() == {"access_token", "expires_at"}
    with pytest.raises(WriteCipherError):                            # otra llave no lo abre (ni la de lectura)
        WriteTokenCipher(Fernet.generate_key().decode()).decrypt(row["tokens_enc"])
    blobs = b"".join(p.read_bytes() for p in tmp_path.glob("m.sqlite*"))
    assert b"tok-escritura" not in blobs and b"REFRESH-SECRETO" not in blobs


async def test_el_token_vencido_no_se_entrega(tmp_path):
    store = MovesStore(str(tmp_path / "m.sqlite"))
    link = WriteLink(store, WriteTokenCipher(WRITE_KEY), lambda: NOW)
    import_write_link(store, WriteTokenCipher(WRITE_KEY), SPACE,
                      {"access_token": "t", "expires_in": 120, "scope": "vaults:write"}, NOW)
    assert await link.access_token(SPACE) == "t"
    late = WriteLink(store, WriteTokenCipher(WRITE_KEY), lambda: datetime(2026, 11, 28, 16, 0, tzinfo=UTC))
    with pytest.raises(LookupError):
        await late.access_token(SPACE)


def _operator_db(tmp_path) -> str:
    import sqlite3
    path = str(tmp_path / "apoyo.sqlite")
    conn = sqlite3.connect(path)
    conn.execute("CREATE TABLE spaces (id TEXT, kind TEXT)")
    conn.execute("INSERT INTO spaces VALUES (?, 'owner')", (SPACE,))
    conn.execute("INSERT INTO spaces VALUES ('demo-1', 'demo')")
    conn.commit()
    conn.close()
    return path


def test_el_puente_de_operador_importa_y_solo_imprime_un_mensaje_fijo(tmp_path):
    paths = Paths(_operator_db(tmp_path), str(tmp_path / "m.sqlite"), WRITE_KEY)
    payload = json.dumps({"tokens": {"access_token": "tok-escritura", "expires_in": 3600, "scope": "vaults:read vaults:write"}})
    out = io.StringIO()
    assert run(["import-write", "--space-id", SPACE], paths, io.StringIO(payload), out, now=NOW) == 0
    assert out.getvalue().strip() == "vinculado"
    assert MovesStore(paths.moves_db_path).link(SPACE) is not None


@pytest.mark.parametrize("space,payload,key", [
    ("demo-1", {"tokens": {"access_token": "T", "expires_in": 60, "scope": "vaults:write"}}, WRITE_KEY),
    (SPACE, {"tokens": {"access_token": "T", "expires_in": 60, "scope": "vaults:write transfers:initiate"}}, WRITE_KEY),
    (SPACE, {"tokens": {"access_token": "T", "expires_in": 60, "scope": "vaults:write"}}, ""),
    (SPACE, {"tokens": {"access_token": "T", "scope": "vaults:write"}}, WRITE_KEY),
    (SPACE, {"nada": 1}, WRITE_KEY),
])
def test_el_puente_rechaza_sin_eco_de_la_entrada(tmp_path, space, payload, key):
    paths = Paths(_operator_db(tmp_path), str(tmp_path / "m.sqlite"), key)
    out = io.StringIO()
    assert run(["import-write", "--space-id", space], paths, io.StringIO(json.dumps(payload)), out, now=NOW) == 1
    assert out.getvalue().startswith("error:") and "T" != out.getvalue().strip()
    assert MovesStore(paths.moves_db_path).link(space) is None


def test_el_puente_no_acepta_una_entrada_que_no_es_json(tmp_path):
    paths = Paths(_operator_db(tmp_path), str(tmp_path / "m.sqlite"), WRITE_KEY)
    out = io.StringIO()
    assert run(["import-write", "--space-id", SPACE], paths, io.StringIO("tok-SECRETO-sin-json"), out, now=NOW) == 1
    assert "SECRETO" not in out.getvalue()


# ============================================================================================ vínculo de descubrimiento
DISCOVERY_SCOPE = "account:read transfers:write pix:write"


def test_el_vinculo_de_descubrimiento_guarda_los_scopes_reales_cifrado_y_sin_refresh_token(tmp_path):
    store = MovesStore(str(tmp_path / "m.sqlite"))
    cipher = WriteTokenCipher(WRITE_KEY)
    import_write_link(store, cipher, SPACE, {"access_token": "tok-real", "refresh_token": "REFRESH-SECRETO",
                                             "expires_in": 3600, "scope": DISCOVERY_SCOPE}, NOW, discovery=True)
    row = store.link(SPACE)
    assert row["scope"] == "account:read pix:write transfers:write" and "tok-real" not in row["tokens_enc"]
    assert cipher.decrypt(row["tokens_enc"]).keys() == {"access_token", "expires_at"}
    blobs = b"".join(p.read_bytes() for p in tmp_path.glob("m.sqlite*"))
    assert b"tok-real" not in blobs and b"REFRESH-SECRETO" not in blobs


@pytest.mark.parametrize("scope", ["", "   ", "a; DROP TABLE x", "x" * 65, " ".join(f"s:{i}" for i in range(25)), "ñandú:read"])
def test_el_descubrimiento_rechaza_scopes_con_forma_invalida(tmp_path, scope):
    store = MovesStore(str(tmp_path / "m.sqlite"))
    with pytest.raises(LinkImportError):
        import_write_link(store, WriteTokenCipher(WRITE_KEY), SPACE,
                          {"access_token": "t", "expires_in": 3600, "scope": scope}, NOW, discovery=True)
    assert store.link(SPACE) is None


def test_sin_discovery_los_scopes_reales_siguen_rechazados(tmp_path):
    store = MovesStore(str(tmp_path / "m.sqlite"))
    with pytest.raises(LinkImportError):
        import_write_link(store, WriteTokenCipher(WRITE_KEY), SPACE,
                          {"access_token": "t", "expires_in": 3600, "scope": DISCOVERY_SCOPE}, NOW)
    assert store.link(SPACE) is None


def test_el_puente_importa_con_discovery_y_sin_la_bandera_lo_rechaza(tmp_path):
    paths = Paths(_operator_db(tmp_path), str(tmp_path / "m.sqlite"), WRITE_KEY)
    payload = json.dumps({"tokens": {"access_token": "tok-real", "expires_in": 3600, "scope": DISCOVERY_SCOPE}})
    out = io.StringIO()
    assert run(["import-write", "--space-id", SPACE], paths, io.StringIO(payload), out, now=NOW) == 1
    assert MovesStore(paths.moves_db_path).link(SPACE) is None
    out = io.StringIO()
    assert run(["import-write", "--space-id", SPACE, "--discovery"], paths, io.StringIO(payload), out, now=NOW) == 0
    assert out.getvalue().strip() == "vinculado" and "tok-real" not in out.getvalue()
    assert MovesStore(paths.moves_db_path).link(SPACE)["scope"] == "account:read pix:write transfers:write"


# ============================================================================================ vínculo de transferencias
TRANSFERS_SCOPE = "account:read transactions:read transfers:read transfers:initiate"


def test_el_vinculo_de_transferencias_guarda_los_cuatro_permisos(tmp_path):
    store = MovesStore(str(tmp_path / "m.sqlite"))
    import_write_link(store, WriteTokenCipher(WRITE_KEY), SPACE,
                      {"access_token": "t", "expires_in": 3600, "scope": TRANSFERS_SCOPE}, NOW, transfers=True)
    assert store.link(SPACE)["scope"] == "account:read transactions:read transfers:initiate transfers:read"


@pytest.mark.parametrize("scope", [TRANSFERS_SCOPE + " pix:write", TRANSFERS_SCOPE + " swaps:execute",
                                   "account:read transfers:read", "vaults:read vaults:write", TRANSFERS_SCOPE + " offline_access"])
def test_el_vinculo_de_transferencias_rechaza_pix_swap_y_lo_que_no_trae_transfers_initiate(tmp_path, scope):
    store = MovesStore(str(tmp_path / "m.sqlite"))
    with pytest.raises(LinkImportError):
        import_write_link(store, WriteTokenCipher(WRITE_KEY), SPACE,
                          {"access_token": "t", "expires_in": 3600, "scope": scope}, NOW, transfers=True)
    assert store.link(SPACE) is None and [e["kind"] for e in store.link_events(SPACE)] == ["scope_rejected"]


@pytest.mark.parametrize("scope", ["transfers:initiate pix:write", "transfers:initiate swaps:execute", TRANSFERS_SCOPE])
def test_sin_discovery_pix_y_swap_no_entran_y_transfers_tampoco_por_la_via_de_alcancias(tmp_path, scope):
    store = MovesStore(str(tmp_path / "m.sqlite"))
    with pytest.raises(LinkImportError):
        import_write_link(store, WriteTokenCipher(WRITE_KEY), SPACE,
                          {"access_token": "t", "expires_in": 3600, "scope": scope}, NOW)
    assert store.link(SPACE) is None


def test_discovery_y_transfers_se_excluyen(tmp_path):
    store = MovesStore(str(tmp_path / "m.sqlite"))
    with pytest.raises(LinkImportError):
        import_write_link(store, WriteTokenCipher(WRITE_KEY), SPACE,
                          {"access_token": "t", "expires_in": 3600, "scope": TRANSFERS_SCOPE}, NOW,
                          discovery=True, transfers=True)


def test_el_puente_importa_con_transfers_y_rechaza_pix_aunque_traiga_transfers_initiate(tmp_path):
    paths = Paths(_operator_db(tmp_path), str(tmp_path / "m.sqlite"), WRITE_KEY)
    ok = json.dumps({"tokens": {"access_token": "tok-real", "expires_in": 3600, "scope": TRANSFERS_SCOPE}})
    bad = json.dumps({"tokens": {"access_token": "tok-real", "expires_in": 3600, "scope": TRANSFERS_SCOPE + " pix:write"}})
    out = io.StringIO()
    assert run(["import-write", "--space-id", SPACE, "--transfers"], paths, io.StringIO(bad), out, now=NOW) == 1
    assert MovesStore(paths.moves_db_path).link(SPACE) is None and "tok-real" not in out.getvalue()
    assert run(["import-write", "--space-id", SPACE, "--transfers"], paths, io.StringIO(ok), io.StringIO(), now=NOW) == 0
    out = io.StringIO()
    assert run(["import-write", "--space-id", SPACE, "--transfers", "--discovery"], paths, io.StringIO(ok), out, now=NOW) == 1
    assert "excluye" in out.getvalue()


# ============================================================================================ vínculo de cambios (swaps)
SWAPS_SCOPE = "account:read transactions:read swaps:execute"
BOTH_SCOPE = "account:read transactions:read transfers:read transfers:initiate swaps:execute"


def test_el_vinculo_de_cambios_guarda_solo_sus_tres_permisos(tmp_path):
    store = MovesStore(str(tmp_path / "m.sqlite"))
    import_write_link(store, WriteTokenCipher(WRITE_KEY), SPACE,
                      {"access_token": "t", "expires_in": 3600, "scope": SWAPS_SCOPE}, NOW, swaps=True)
    assert store.link(SPACE)["scope"] == "account:read swaps:execute transactions:read"


def test_transferencias_y_cambios_combinados_admiten_la_union_y_nada_mas(tmp_path):
    store = MovesStore(str(tmp_path / "m.sqlite"))
    import_write_link(store, WriteTokenCipher(WRITE_KEY), SPACE,
                      {"access_token": "t", "expires_in": 3600, "scope": BOTH_SCOPE}, NOW, transfers=True, swaps=True)
    assert "swaps:execute" in store.link(SPACE)["scope"] and "transfers:initiate" in store.link(SPACE)["scope"]


@pytest.mark.parametrize("scope,transfers,swaps", [
    (SWAPS_SCOPE + " pix:write", False, True),
    (SWAPS_SCOPE + " transfers:initiate", False, True),             # un vínculo de solo cambios no trae transferencias
    ("account:read transactions:read", False, True),                 # sin swaps:execute
    (SWAPS_SCOPE, True, False),                                      # un vínculo de solo transferencias no trae swaps
    (BOTH_SCOPE + " pix:write", True, True),
    (BOTH_SCOPE.replace(" swaps:execute", ""), True, True),          # pidió los dos y falta el de cambiar
    (SWAPS_SCOPE + " offline_access", False, True),
    (SWAPS_SCOPE + " vaults:write", False, True)])
def test_los_vinculos_de_ordenes_rechazan_todo_lo_que_no_pidieron_y_dejan_constancia(tmp_path, scope, transfers, swaps):
    store = MovesStore(str(tmp_path / "m.sqlite"))
    with pytest.raises(LinkImportError):
        import_write_link(store, WriteTokenCipher(WRITE_KEY), SPACE,
                          {"access_token": "t", "expires_in": 3600, "scope": scope}, NOW, transfers=transfers, swaps=swaps)
    assert store.link(SPACE) is None and [e["kind"] for e in store.link_events(SPACE)] == ["scope_rejected"]


def test_sin_modo_swap_execute_no_entra_por_la_via_de_alcancias_ni_la_de_transferencias(tmp_path):
    store = MovesStore(str(tmp_path / "m.sqlite"))
    for kw in ({}, {"transfers": True}):
        with pytest.raises(LinkImportError):
            import_write_link(store, WriteTokenCipher(WRITE_KEY), SPACE,
                              {"access_token": "t", "expires_in": 3600, "scope": SWAPS_SCOPE}, NOW, **kw)
    assert store.link(SPACE) is None


def test_discovery_excluye_swaps(tmp_path):
    store = MovesStore(str(tmp_path / "m.sqlite"))
    with pytest.raises(LinkImportError):
        import_write_link(store, WriteTokenCipher(WRITE_KEY), SPACE,
                          {"access_token": "t", "expires_in": 3600, "scope": SWAPS_SCOPE}, NOW, discovery=True, swaps=True)


def test_el_puente_importa_con_swaps_y_rechaza_pix(tmp_path):
    paths = Paths(_operator_db(tmp_path), str(tmp_path / "m.sqlite"), WRITE_KEY)
    ok = json.dumps({"tokens": {"access_token": "tok-real", "expires_in": 3600, "scope": SWAPS_SCOPE}})
    bad = json.dumps({"tokens": {"access_token": "tok-real", "expires_in": 3600, "scope": SWAPS_SCOPE + " pix:write"}})
    out = io.StringIO()
    assert run(["import-write", "--space-id", SPACE, "--swaps"], paths, io.StringIO(bad), out, now=NOW) == 1
    assert MovesStore(paths.moves_db_path).link(SPACE) is None and "tok-real" not in out.getvalue()
    assert run(["import-write", "--space-id", SPACE, "--swaps"], paths, io.StringIO(ok), io.StringIO(), now=NOW) == 0
    both = json.dumps({"tokens": {"access_token": "tok-real", "expires_in": 3600, "scope": BOTH_SCOPE}})
    assert run(["import-write", "--space-id", SPACE, "--transfers", "--swaps"], paths, io.StringIO(both), io.StringIO(),
               now=NOW) == 0
