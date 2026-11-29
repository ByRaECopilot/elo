"""Cliente MCP de las transferencias belo→belo contra un belo falso que sirve el esquema REAL descubierto con el dueño.

Se vigila: nombres e hashes fijados (los mismos de `docs/belo-mcp-tools.json`), solo rieles belo→belo en USDT, argumentos de
forma exacta, deriva de esquema, `confirm` sin `waitForApproval`, y que lo que no se reconoce sea `unknown`.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime
from decimal import Decimal

import pytest

from apoyo.belo_write.mcp_adapter import RawToolResult
from apoyo.belo_write.port import WriteNotSent
from apoyo.belo_write.tools import schema_sha256
from apoyo.belo_write.transfer import (
    ALLOWED_ADDRESS_TYPES,
    TRANSFER_TOOLS,
    McpTransferClient,
    TransferUnavailable,
)

from .transfer_fakes import FakeBelo, catalog

NOW = datetime(2026, 11, 28, 15, 0, tzinfo=UTC)
SPACE = "espacio-a"


async def _token(space_id) -> str:
    return "tok-escritura-SECRETO"


def make(belo=None):
    belo = belo or FakeBelo(lambda: NOW)
    return McpTransferClient(_token, belo, lambda: NOW), belo


def test_los_hashes_fijados_son_los_del_descubrimiento_con_el_dueno():
    tools = {t["name"]: t for t in catalog()["tools"]}
    for name, sha in TRANSFER_TOOLS.values():
        assert tools[name]["schema_sha256"] == sha == schema_sha256(tools[name]["inputSchema"])


def test_el_catalogo_trae_la_clase_de_cada_herramienta_y_las_de_transferencia_son_de_escritura_salvo_el_estado():
    kinds = {t["name"]: t["kind"] for t in catalog()["tools"]}
    assert kinds["belo_preview_transfer"] == kinds["belo_confirm_transfer"] == "write"
    assert kinds["belo_get_transaction"] == "read"


async def test_cotiza_con_argumentos_de_forma_exacta_y_solo_usdt():
    client, belo = make()
    quote = await client.preview(space_id=SPACE, address="arjun.designs", address_type="BELOTAG", amount=Decimal("1"))
    assert belo.args_of("belo_preview_transfer") == [
        {"address": "arjun.designs", "addressType": "BELOTAG", "currency": "USDT", "quoteAmount": "1.00"}]
    assert quote.amount == Decimal("1.00") and quote.fee == 0 and quote.expires_at > NOW
    assert quote.debits == ({"currency": "USDT", "amount": "1.00"},) and quote.exchange_rate == "1"
    assert belo.tokens == ["tok-escritura-SECRETO"]


@pytest.mark.parametrize("address_type", ["CVU", "CBU", "ALIAS", "QR", "TRON", "ETHEREUM", "BITCOIN", "DEPAY_QR", "belotag"])
async def test_un_riel_que_no_es_belo_a_belo_no_se_cotiza_ni_se_conecta(address_type):
    client, belo = make()
    with pytest.raises(WriteNotSent) as err:
        await client.preview(space_id=SPACE, address="x" * 10, address_type=address_type, amount=Decimal("1"))
    assert err.value.code == "TRANSFER_RAIL_NOT_ALLOWED" and belo.sessions == 0 and belo.calls == []
    assert ALLOWED_ADDRESS_TYPES == {"BELOTAG", "EMAIL", "USER"}


@pytest.mark.parametrize("amount", [Decimal("0"), Decimal("-1"), Decimal("NaN"), 1.5])
async def test_un_monto_invalido_no_sale(amount):
    client, belo = make()
    with pytest.raises(WriteNotSent):
        await client.preview(space_id=SPACE, address="arjun.designs", address_type="BELOTAG", amount=amount)
    assert belo.sessions == 0


async def test_si_el_esquema_cambio_no_se_llama():
    client, belo = make()
    belo.schemas["belo_preview_transfer"] = {**belo.schemas["belo_preview_transfer"], "extra": True}
    with pytest.raises(WriteNotSent) as err:
        await client.preview(space_id=SPACE, address="arjun.designs", address_type="BELOTAG", amount=Decimal("1"))
    assert err.value.code == "TRANSFER_SCHEMA_DRIFT" and belo.calls == []


async def test_si_belo_no_ofrece_la_herramienta_no_se_llama():
    client, belo = make()
    del belo.schemas["belo_confirm_transfer"]
    with pytest.raises(WriteNotSent) as err:
        await client.confirm(space_id=SPACE, transaction_id="3b241101-e2bb-4255-8caf-4136c566a962")
    assert err.value.code == "TRANSFER_TOOL_NOT_OFFERED" and belo.calls == []


async def test_sin_vinculo_de_escritura_no_hay_llamada():
    async def no_token(space_id):
        raise LookupError("sin vínculo")

    belo = FakeBelo(lambda: NOW)
    client = McpTransferClient(no_token, belo, lambda: NOW)
    with pytest.raises(WriteNotSent) as err:
        await client.preview(space_id=SPACE, address="arjun.designs", address_type="BELOTAG", amount=Decimal("1"))
    assert err.value.code == "TRANSFER_LINK_MISSING" and belo.sessions == 0


async def test_una_cotizacion_con_forma_inesperada_no_sirve():
    for mode in ("error", "garbage"):
        client, belo = make()
        belo.fail["belo_preview_transfer"] = mode
        with pytest.raises(TransferUnavailable):
            await client.preview(space_id=SPACE, address="arjun.designs", address_type="BELOTAG", amount=Decimal("1"))


async def test_confirmar_manda_solo_el_id_y_en_la_cuenta_propia_queda_esperando_la_aprobacion():
    client, belo = make()
    quote = await client.preview(space_id=SPACE, address="arjun.designs", address_type="BELOTAG", amount=Decimal("1"))
    ack = await client.confirm(space_id=SPACE, transaction_id=quote.transaction_id)
    assert belo.args_of("belo_confirm_transfer") == [{"transactionId": quote.transaction_id}]      # nunca waitForApproval
    assert ack.state == "awaiting_approval" and ack.approval_expires_at is not None and ack.review_url is None


async def test_en_otra_cuenta_belo_devuelve_un_enlace_y_solo_se_acepta_si_es_de_belo():
    client, belo = make(FakeBelo(lambda: NOW, own_account=False))
    quote = await client.preview(space_id=SPACE, address="arjun.designs", address_type="BELOTAG", amount=Decimal("1"))
    ack = await client.confirm(space_id=SPACE, transaction_id=quote.transaction_id)
    assert ack.state == "link" and ack.review_url == "https://app.belo.app/review/abc123"
    belo.review_url = "https://evil.example/belo.app"
    quote = await client.preview(space_id=SPACE, address="arjun.designs", address_type="BELOTAG", amount=Decimal("1"))
    ack = await client.confirm(space_id=SPACE, transaction_id=quote.transaction_id)
    assert ack.review_url is None and ack.state == "unknown"


@pytest.mark.parametrize("mode", ["error", "garbage"])
async def test_un_confirm_que_no_se_entiende_es_unknown_nunca_failed(mode):
    client, belo = make()
    quote = await client.preview(space_id=SPACE, address="arjun.designs", address_type="BELOTAG", amount=Decimal("1"))
    belo.fail["belo_confirm_transfer"] = mode
    ack = await client.confirm(space_id=SPACE, transaction_id=quote.transaction_id)
    assert ack.state == "unknown"


async def test_un_confirm_que_se_cae_sube_como_excepcion_cruda_para_contarlo_como_gastado():
    client, belo = make()
    quote = await client.preview(space_id=SPACE, address="arjun.designs", address_type="BELOTAG", amount=Decimal("1"))
    belo.fail["belo_confirm_transfer"] = "raise"
    with pytest.raises(ConnectionResetError):
        await client.confirm(space_id=SPACE, transaction_id=quote.transaction_id)
    assert belo.count("belo_confirm_transfer") == 1


@pytest.mark.parametrize("bad", ["", "no-es-uuid", "../../etc/passwd", "3b241101e2bb42558caf4136c566a962"])
async def test_un_id_de_transaccion_invalido_no_sale(bad):
    client, belo = make()
    for call in (client.confirm, client.get_transaction):
        with pytest.raises(WriteNotSent):
            await call(space_id=SPACE, transaction_id=bad)
    assert belo.sessions == 0


async def test_el_estado_se_lee_con_el_mapeo_cerrado_de_belo():
    client, belo = make()
    quote = await client.preview(space_id=SPACE, address="arjun.designs", address_type="BELOTAG", amount=Decimal("1"))
    await client.confirm(space_id=SPACE, transaction_id=quote.transaction_id)
    tx = quote.transaction_id
    got = await client.get_transaction(space_id=SPACE, transaction_id=tx)
    assert (got.status, got.approval) == ("awaiting_approval", "awaiting")
    belo.approve(tx)
    assert (await client.get_transaction(space_id=SPACE, transaction_id=tx)).status == "pending"
    belo.settle(tx)
    assert (await client.get_transaction(space_id=SPACE, transaction_id=tx)).status == "success"
    for end, approval in ((belo.reject, "rejected"), (belo.expire, "expired")):
        q = await client.preview(space_id=SPACE, address="arjun.designs", address_type="BELOTAG", amount=Decimal("1"))
        await client.confirm(space_id=SPACE, transaction_id=q.transaction_id)
        end(q.transaction_id)
        got = await client.get_transaction(space_id=SPACE, transaction_id=q.transaction_id)
        assert (got.status, got.approval) == ("failed", approval)


async def test_un_estado_que_no_se_reconoce_es_unknown():
    client, belo = make()
    quote = await client.preview(space_id=SPACE, address="arjun.designs", address_type="BELOTAG", amount=Decimal("1"))
    belo.txs[quote.transaction_id]["status"] = "reversed"
    assert (await client.get_transaction(space_id=SPACE, transaction_id=quote.transaction_id)).status == "unknown"


def test_las_respuestas_no_se_tragan_un_json_gigante():
    client, _ = make()
    huge = RawToolResult(False, json.dumps({"id": "x" * 200_000}))
    assert client._parse_confirm(huge).state == "unknown"
    with pytest.raises(TransferUnavailable):
        client._parse_quote(huge)


# ------------------------------------------------------------------ el filtro de enlaces
BAD_LINKS = [
    "https://evil.com" + chr(92) + ".belo.app/x",
    "https://evil.com" + chr(92) + "@belo.app",
    "https://evil.com;.belo.app",
    "https://evil.com%2f.belo.app",
    "https://evil.com%5C.belo.app",
    "https://evil.com\t.belo.app",
    "http://app.belo.app/x",                          # sin https
    "https://user@app.belo.app/x",                    # userinfo
    "https://user:pw@app.belo.app/x",
    "https://app.belo.app:8443/x",                    # puerto
    "https://app.belo.app:443/x",
    "https://belo.app.evil.com/x",
    "https://evilbelo.app/x",
    "https://-x.belo.app/x",
    "https://a..belo.app/x",
    "https://belo.app\n/x",
    "https://belo.app /x",
    "https://ünico.belo.app/x",
    "https://" + "a" * 64 + ".belo.app/x",
    "//app.belo.app/x",
    "",
]


@pytest.mark.parametrize("url", BAD_LINKS)
def test_el_filtro_de_enlaces_rechaza_las_variantes_que_otros_analizadores_leen_distinto(url):
    from apoyo.belo_write.transfer import _is_belo_url, _review_url

    assert _is_belo_url(url) is False
    assert _review_url({"url": url}) is None and _review_url({"approval": {"link": url}}) is None


@pytest.mark.parametrize("url", ["https://belo.app/review/1", "https://app.belo.app/review/abc123?x=1#f",
                                 "https://a-b.c1.belo.app/x"])
def test_el_filtro_acepta_belo_app_y_sus_subdominios(url):
    from apoyo.belo_write.transfer import _is_belo_url

    assert _is_belo_url(url) is True


def test_solo_vale_la_clave_documentada_del_enlace_no_cualquier_valor_de_la_respuesta():
    from apoyo.belo_write.transfer import _review_url

    assert _review_url({"status": "x", "algo": "https://app.belo.app/ok"}) is None
    assert _review_url({"url": "https://app.belo.app/ok"}) == "https://app.belo.app/ok"


@pytest.mark.parametrize("url", BAD_LINKS[:6])
async def test_un_enlace_malicioso_de_belo_nunca_llega_a_la_persona(url):
    client, belo = make(FakeBelo(lambda: NOW, own_account=False))
    belo.review_url = url
    quote = await client.preview(space_id=SPACE, address="arjun.designs", address_type="BELOTAG", amount=Decimal("1"))
    ack = await client.confirm(space_id=SPACE, transaction_id=quote.transaction_id)
    assert ack.review_url is None and ack.state == "unknown"


# ------------------------------------------------------------------ cambio de moneda (swap) USDT <-> PERt
async def test_cotiza_un_cambio_usdt_a_soles_con_argumentos_de_forma_exacta():
    client, belo = make()
    quote = await client.preview_swap(space_id=SPACE, side="SELL", quote_currency="USDT", amount=Decimal("1"))
    assert belo.args_of("belo_preview_swap") == [
        {"pairCode": "USDT/PERt", "type": "SELL", "quoteCurrency": "USDT", "quoteAmount": "1.00"}]
    assert quote.usdt == Decimal("1.00") and quote.pen == Decimal("3.45") and quote.price == Decimal("3.45")
    assert quote.expires_at > NOW


async def test_cotiza_la_vuelta_soles_a_usdt():
    client, belo = make()
    quote = await client.preview_swap(space_id=SPACE, side="BUY", quote_currency="PERt", amount=Decimal("3.45"))
    assert belo.args_of("belo_preview_swap") == [
        {"pairCode": "USDT/PERt", "type": "BUY", "quoteCurrency": "PERt", "quoteAmount": "3.45"}]
    assert quote.pen == Decimal("3.45") and quote.usdt == Decimal("1.000000")


@pytest.mark.parametrize("side,currency", [("SELL", "PERt"), ("BUY", "USDT"), ("sell", "USDT"), ("SELL", "ARGt"),
                                           ("BUY", "BTC"), ("", "")])
async def test_un_cambio_fuera_de_usdt_y_soles_no_se_cotiza_ni_se_conecta(side, currency):
    client, belo = make()
    with pytest.raises(WriteNotSent) as err:
        await client.preview_swap(space_id=SPACE, side=side, quote_currency=currency, amount=Decimal("1"))
    assert err.value.code == "SWAP_PAIR_NOT_ALLOWED" and belo.sessions == 0


@pytest.mark.parametrize("amount", [Decimal("0"), Decimal("-1"), Decimal("NaN"), 1.5])
async def test_un_monto_invalido_de_swap_no_sale(amount):
    client, belo = make()
    with pytest.raises(WriteNotSent):
        await client.preview_swap(space_id=SPACE, side="SELL", quote_currency="USDT", amount=amount)
    assert belo.sessions == 0


@pytest.mark.parametrize("shape", ["from_to", "legs", "flat"])
async def test_las_dos_patas_se_leen_en_las_formas_plausibles(shape):
    client, belo = make()
    belo.swap_shape = shape
    quote = await client.preview_swap(space_id=SPACE, side="SELL", quote_currency="USDT", amount=Decimal("2"))
    assert (quote.usdt, quote.pen) == (Decimal("2.00"), Decimal("6.9000"))


@pytest.mark.parametrize("override", [
    {"swap_price_override": "9.99"},                                        # el precio no es el de las patas
    {"swap_price_override": "-1"},
    {"swap_price_override": "mucho"},
    {"swap_legs_override": {"usdt": Decimal("0"), "pen": Decimal("3.45")}},  # una pata en cero
])
async def test_un_cambio_incoherente_no_sirve(override):
    client, belo = make()
    for k, v in override.items():
        setattr(belo, k, v)
    with pytest.raises(TransferUnavailable):
        await client.preview_swap(space_id=SPACE, side="SELL", quote_currency="USDT", amount=Decimal("1"))


@pytest.mark.parametrize("mode", ["error", "garbage"])
async def test_una_cotizacion_de_swap_con_forma_inesperada_no_sirve(mode):
    client, belo = make()
    belo.fail["belo_preview_swap"] = mode
    with pytest.raises(TransferUnavailable):
        await client.preview_swap(space_id=SPACE, side="SELL", quote_currency="USDT", amount=Decimal("1"))


def test_las_patas_exigen_exactamente_usdt_y_soles_una_vez_cada_una():
    from apoyo.belo_write.transfer import _swap_legs

    ok = {"from": {"currency": "USDT", "amount": "1"}, "to": {"currency": "PERt", "amount": "3.45"}}
    assert _swap_legs(ok) == {"USDT": Decimal("1"), "PERT": Decimal("3.45")}
    assert _swap_legs({"from": {"currency": "USDT", "amount": "1"}, "to": {"currency": "PEN", "amount": "3.45"}})
    assert _swap_legs({"from": {"currency": "USDT", "amount": "1"}, "to": {"currency": "ARGt", "amount": "1500"}}) is None
    assert _swap_legs({"from": {"currency": "USDT", "amount": "1"}, "to": {"currency": "USDT", "amount": "1"}}) is None
    assert _swap_legs({**ok, "extra": {"currency": "USDC", "amount": "1"}}) is None             # una tercera pata
    assert _swap_legs({**ok, "fee": {"currency": "USDT", "amount": "0.01"}}) == {"USDT": Decimal("1"), "PERT": Decimal("3.45")}
    assert _swap_legs({"from": {"currency": "USDT", "amount": "1"}}) is None
    assert _swap_legs("nada") is None and _swap_legs({}) is None


async def test_confirmar_un_swap_manda_solo_el_id_y_queda_esperando_la_aprobacion_en_belo():
    client, belo = make()
    quote = await client.preview_swap(space_id=SPACE, side="SELL", quote_currency="USDT", amount=Decimal("1"))
    ack = await client.confirm_swap(space_id=SPACE, transaction_id=quote.transaction_id)
    assert belo.args_of("belo_confirm_swap") == [{"transactionId": quote.transaction_id}]       # nunca waitForApproval
    assert ack.state == "awaiting_approval" and ack.review_url is None


async def test_si_el_esquema_del_swap_cambio_no_se_llama():
    client, belo = make()
    belo.schemas["belo_preview_swap"] = {**belo.schemas["belo_preview_swap"], "extra": True}
    with pytest.raises(WriteNotSent) as err:
        await client.preview_swap(space_id=SPACE, side="SELL", quote_currency="USDT", amount=Decimal("1"))
    assert err.value.code == "TRANSFER_SCHEMA_DRIFT" and belo.calls == []


async def test_un_enlace_malicioso_en_el_confirm_del_swap_nunca_llega():
    client, belo = make(FakeBelo(lambda: NOW, own_account=False))
    belo.review_url = "https://evil.com" + chr(92) + ".belo.app/x"
    quote = await client.preview_swap(space_id=SPACE, side="SELL", quote_currency="USDT", amount=Decimal("1"))
    ack = await client.confirm_swap(space_id=SPACE, transaction_id=quote.transaction_id)
    assert ack.review_url is None and ack.state == "unknown"


# ------------------------------------------------------------------ KRATOS M1: la dirección se verifica con los roles de las patas
@pytest.mark.parametrize("shape", ["from_to", "legs"])
@pytest.mark.parametrize("side,currency,amount", [("SELL", "USDT", "1"), ("BUY", "PERt", "3.45")])
async def test_las_patas_con_rol_contrario_a_lo_pedido_no_sirven(shape, side, currency, amount):
    client, belo = make()
    belo.swap_shape, belo.swap_reverse_labels = shape, True
    with pytest.raises(TransferUnavailable) as err:
        await client.preview_swap(space_id=SPACE, side=side, quote_currency=currency, amount=Decimal(amount))
    assert err.value.code == "QUOTE_UNEXPECTED_SHAPE"


def test_los_roles_salen_del_nombre_de_la_pata_o_de_su_campo_side():
    from apoyo.belo_write.transfer import _swap_legs_roles

    got = _swap_legs_roles({"debit": {"currency": "USDT", "amount": "1"}, "credit": {"currency": "PERt", "amount": "3.45"}})
    assert got == {"USDT": (Decimal("1"), "out"), "PERT": (Decimal("3.45"), "in")}
    got = _swap_legs_roles({"legs": [{"currency": "PERt", "amount": "3.45", "side": "credit"},
                                     {"currency": "USDT", "amount": "1", "side": "debit"}]})
    assert got == {"USDT": (Decimal("1"), "out"), "PERT": (Decimal("3.45"), "in")}
    flat = _swap_legs_roles({"fromCurrency": "USDT", "fromAmount": "1", "toCurrency": "PERt", "toAmount": "3.45"})
    assert flat == {"USDT": (Decimal("1"), "out"), "PERT": (Decimal("3.45"), "in")}
    sin_rol = _swap_legs_roles({"baseCurrency": "USDT", "baseAmount": "1", "quoteCurrency": "PERt", "quoteAmount": "3.45"})
    assert sin_rol == {"USDT": (Decimal("1"), None), "PERT": (Decimal("3.45"), None)}      # sin rol no hay qué contradecir


# ------------------------------------------------------------------ cada llamada usa el token de SU espacio
async def test_cada_llamada_pide_el_token_del_espacio_que_la_hace_y_de_ningun_otro():
    pedidos: list[str] = []

    async def token_de(space_id):
        pedidos.append(space_id)
        return f"tok-{space_id}"

    belo = FakeBelo(lambda: NOW)
    client = McpTransferClient(token_de, belo, lambda: NOW)
    await client.preview(space_id="a", address="arjun.designs", address_type="BELOTAG", amount=Decimal("1"))
    await client.preview(space_id="b", address="arjun.designs", address_type="BELOTAG", amount=Decimal("1"))
    assert pedidos == ["a", "b"] and belo.tokens == ["tok-a", "tok-b"]


@pytest.mark.parametrize("space_id", ["", None])
async def test_sin_espacio_no_hay_token_ni_llamada(space_id):
    pedidos: list[str] = []

    async def token_de(sid):
        pedidos.append(sid)
        return "tok"

    belo = FakeBelo(lambda: NOW)
    client = McpTransferClient(token_de, belo, lambda: NOW)
    with pytest.raises(WriteNotSent) as err:
        await client.preview(space_id=space_id, address="arjun.designs", address_type="BELOTAG", amount=Decimal("1"))
    assert err.value.code == "TRANSFER_LINK_MISSING" and pedidos == [] and belo.sessions == 0
