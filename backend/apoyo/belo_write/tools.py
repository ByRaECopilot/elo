"""Lista blanca de herramientas de escritura: nombres exactos, forma exacta de los argumentos y hash del `inputSchema`.

La configuración (`BELO_WRITE_TOOLS`, JSON) la fija el operador DESPUÉS de listar las herramientas reales con
`deploy/belo-write-local.py tools`; nada de esto está en el repo con valores reales. Forma:

    {"tools": {
       "list_vaults": {"name": "...", "schema_sha256": "<64 hex>"},
       "initiate":    {"name": "...", "schema_sha256": "...",
                       "args": {"vault_ref": "<param>", "amount": "<param>", "currency": "<param>|null",
                                "idempotency_key": "<param>|null"},
                       "fixed": {"<param>": "<constante>"}},
       "confirm":     {"name": "...", "schema_sha256": "...", "args": {"operation_ref": "<param>", "code": "<param>"}},
       "status":      {"name": "...", "schema_sha256": "...", "args": {"operation_ref": "<param>"}}},
     "response": {"confirmation_mode": "code_in_elo" | "approve_in_belo", "status_field": "status",
                  "op_ref_fields": ["id"], "status_map": {"<texto exacto>": "success|failed|pending|awaiting_code"},
                  "rejected_error_codes": ["<codigo>"]}}

Los argumentos los arma el código con exactamente las claves de `args` (más `fixed`): sin campos extra ni ausentes.
Una lista de prohibidas no existe: lo que no está aquí no se llama.
"""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass, field
from typing import Any

SHA_RE = re.compile(r"^[0-9a-f]{64}$")
# role -> (argumentos lógicos obligatorios, argumentos lógicos opcionales)
ROLES: dict[str, tuple[frozenset[str], frozenset[str]]] = {
    "list_vaults": (frozenset(), frozenset()),
    "initiate": (frozenset({"vault_ref", "amount"}), frozenset({"currency", "idempotency_key"})),
    "confirm": (frozenset({"operation_ref", "code"}), frozenset()),
    "status": (frozenset({"operation_ref"}), frozenset()),
}
REQUIRED_ROLES = ("list_vaults", "initiate", "status")        # `confirm` solo existe en la variante A
PROVIDER_STATUSES = frozenset({"awaiting_code", "pending", "success", "failed"})

# Mapeo CERRADO y sensible a mayúsculas, sin recortar espacios: lo que no esté aquí (o en la configuración) es `unknown`.
DEFAULT_STATUS_MAP: dict[str, str] = {
    "success": "success", "succeeded": "success", "completed": "success",
    "failed": "failed", "rejected": "failed", "cancelled": "failed", "canceled": "failed", "expired": "failed",
    "pending": "pending",
    "awaiting_code": "awaiting_code", "awaiting_confirmation": "awaiting_code",
    "pending_confirmation": "awaiting_code", "requires_code": "awaiting_code",
}


class ToolsConfigError(ValueError):
    """La configuración de herramientas es inválida: con el flag prendido, el backend no arranca."""


def schema_sha256(input_schema: Any) -> str:
    """Hash canónico del `inputSchema` (JSON con claves ordenadas y sin espacios). El script de operador usa la misma regla."""
    canonical = json.dumps(input_schema, sort_keys=True, separators=(",", ":"), ensure_ascii=True, default=str)
    return hashlib.sha256(canonical.encode("ascii")).hexdigest()


@dataclass(frozen=True)
class ToolSpec:
    role: str
    name: str
    schema_sha256: str
    args: dict[str, str | None] = field(default_factory=dict)      # argumento lógico -> parámetro de la herramienta
    fixed: dict[str, str | int] = field(default_factory=dict)      # constantes que la herramienta exige

    def param_names(self, logical: set[str]) -> set[str]:
        return {self.args[k] for k in logical if self.args.get(k)} | set(self.fixed)


@dataclass(frozen=True)
class ResponseMap:
    confirmation_mode: str = "code_in_elo"
    status_field: str = "status"
    op_ref_fields: tuple[str, ...] = ("operationId", "operation_id", "transactionId", "transaction_id", "id")
    status_map: dict[str, str] = field(default_factory=lambda: dict(DEFAULT_STATUS_MAP))
    rejected_error_codes: frozenset[str] = frozenset()


@dataclass(frozen=True)
class WriteToolsConfig:
    tools: dict[str, ToolSpec]
    response: ResponseMap

    @property
    def allowed_names(self) -> frozenset[str]:
        return frozenset(t.name for t in self.tools.values())

    @staticmethod
    def parse(text: str) -> "WriteToolsConfig":
        try:
            data = json.loads(text)
        except ValueError:
            raise ToolsConfigError("BELO_WRITE_TOOLS no es JSON") from None
        if not isinstance(data, dict) or not isinstance(data.get("tools"), dict):
            raise ToolsConfigError("BELO_WRITE_TOOLS: falta «tools»")
        resp = _parse_response(data.get("response") or {})
        tools: dict[str, ToolSpec] = {}
        for role, raw in data["tools"].items():
            if role not in ROLES:
                raise ToolsConfigError(f"BELO_WRITE_TOOLS: rol desconocido {role!r}")
            tools[role] = _parse_tool(role, raw)
        need = REQUIRED_ROLES + (("confirm",) if resp.confirmation_mode == "code_in_elo" else ())
        missing = [r for r in need if r not in tools]
        if missing:
            raise ToolsConfigError(f"BELO_WRITE_TOOLS: faltan las herramientas {missing}")
        names = [t.name for t in tools.values()]
        if len(set(names)) != len(names):
            raise ToolsConfigError("BELO_WRITE_TOOLS: dos roles apuntan a la misma herramienta")
        return WriteToolsConfig(tools, resp)


def _parse_tool(role: str, raw: Any) -> ToolSpec:
    if not isinstance(raw, dict):
        raise ToolsConfigError(f"{role}: debe ser un objeto")
    name, sha = raw.get("name"), raw.get("schema_sha256")
    if not isinstance(name, str) or not re.fullmatch(r"[A-Za-z0-9_.-]{1,80}", name):
        raise ToolsConfigError(f"{role}: nombre de herramienta inválido")
    if not isinstance(sha, str) or not SHA_RE.match(sha):
        raise ToolsConfigError(f"{role}: schema_sha256 debe ser sha256 en hex minúsculas")
    required, optional = ROLES[role]
    args = raw.get("args") or {}
    if not isinstance(args, dict) or not set(args) <= required | optional:
        raise ToolsConfigError(f"{role}: «args» con claves fuera de {sorted(required | optional)}")
    for key in required:
        if not isinstance(args.get(key), str) or not args[key]:
            raise ToolsConfigError(f"{role}: falta el parámetro de «{key}»")
    clean = {k: (v if isinstance(v, str) and v else None) for k, v in args.items()}
    fixed = raw.get("fixed") or {}
    if not isinstance(fixed, dict) or any(not isinstance(v, (str, int)) or isinstance(v, bool) for v in fixed.values()):
        raise ToolsConfigError(f"{role}: «fixed» solo admite constantes de texto o entero")
    params = [v for v in clean.values() if v] + list(fixed)
    if len(set(params)) != len(params):
        raise ToolsConfigError(f"{role}: un parámetro aparece dos veces")
    return ToolSpec(role, name, sha, clean, dict(fixed))


def _parse_response(raw: Any) -> ResponseMap:
    if not isinstance(raw, dict):
        raise ToolsConfigError("response: debe ser un objeto")
    base = ResponseMap()
    mode = raw.get("confirmation_mode", base.confirmation_mode)
    if mode not in ("code_in_elo", "approve_in_belo"):
        raise ToolsConfigError("response.confirmation_mode: code_in_elo o approve_in_belo")
    status_map = dict(base.status_map)
    extra = raw.get("status_map") or {}
    if not isinstance(extra, dict) or any(v not in PROVIDER_STATUSES for v in extra.values()):
        raise ToolsConfigError(f"response.status_map: valores permitidos {sorted(PROVIDER_STATUSES)}")
    status_map.update({str(k): v for k, v in extra.items()})
    refs = raw.get("op_ref_fields", list(base.op_ref_fields))
    if not isinstance(refs, list) or not refs or not all(isinstance(x, str) and x for x in refs):
        raise ToolsConfigError("response.op_ref_fields: lista de nombres de campo")
    sf = raw.get("status_field", base.status_field)
    if not isinstance(sf, str) or not sf:
        raise ToolsConfigError("response.status_field inválido")
    codes = raw.get("rejected_error_codes") or []
    if not isinstance(codes, list) or not all(isinstance(c, str) for c in codes):
        raise ToolsConfigError("response.rejected_error_codes: lista de textos")
    return ResponseMap(mode, sf, tuple(refs), status_map, frozenset(codes))
