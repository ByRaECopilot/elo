"""I16: aislamiento del firmante. Solo `apoyo.vault_moves` y `apoyo.transfers` importan `apoyo.belo_write` (el escritor que mueve dinero real);
ni el LLM, ni Telegram, ni la API, ni el lector `apoyo.belo` lo alcanzan, ni directa ni transitivamente.

Misma técnica que `test_import_boundaries.py` (AST, sin grep) y la misma regla: cada forma de import tiene su SONDA
NEGATIVA, un árbol sintético que debe hacer fallar la guarda; una guarda sin sondas negativas no cuenta como entregada.
"""

from __future__ import annotations

import re

import pytest

from .test_import_boundaries import DYNAMIC, ROOT, build_graph, load_real_tree, reachable

SIGNER = "apoyo.belo_write"
SERVICE = "apoyo.vault_moves"
TRANSFERS = "apoyo.transfers"
SERVICES = (SERVICE, TRANSFERS)
CANNOT_REACH_SIGNER = ("apoyo.agent", "apoyo.llm", "apoyo.telegram", "apoyo.api", "apoyo.belo", "apoyo.verification",
                       "apoyo.executor", "apoyo.guardian", "apoyo.pipeline", "apoyo.observer", "apoyo.ledger",
                       "apoyo.vault_contract")
COMPOSITION = {"apoyo.app", "apoyo.main"}


def signer_violations(graph: dict[str, set[str]]) -> list[str]:
    bad = []
    for start in CANNOT_REACH_SIGNER:
        reach = reachable(graph, start)
        bad += [f"{start} -> {m}" for m in sorted(reach & {SIGNER, *SERVICES})]
        if DYNAMIC in graph.get(start, ()):
            bad.append(f"{start} usa un import dinámico no resoluble")
    importers = {m for m, deps in graph.items() if SIGNER in deps}
    bad += [f"{m} importa {SIGNER}" for m in sorted(importers - set(SERVICES))]
    for service in SERVICES:
        service_importers = {m for m, deps in graph.items() if service in deps}
        bad += [f"{m} importa {service}" for m in sorted(service_importers - COMPOSITION)]
    return bad


def test_el_arbol_real_aisla_al_firmante():
    graph = build_graph(load_real_tree())
    assert signer_violations(graph) == []
    assert {m for m, deps in graph.items() if SIGNER in deps} == set(SERVICES)      # y alguien sí lo usa: el test no es vacío
    assert {m for m, deps in graph.items() if SERVICE in deps} == {"apoyo.app"}
    assert {m for m, deps in graph.items() if TRANSFERS in deps} == {"apoyo.app"}


def test_la_api_solo_conoce_el_contrato_no_el_servicio():
    graph = build_graph(load_real_tree())
    assert "apoyo.vault_contract" in graph["apoyo.api"]
    assert not graph["apoyo.api"] & {SIGNER, SERVICE}
    assert graph.get("apoyo.vault_contract", set()) <= set()                           # el contrato no importa a nadie del Olimpo


def test_nadie_mas_que_la_config_y_el_firmante_nombra_la_llave_de_escritura():
    owners = set()
    for module, (src, _) in load_real_tree().items():
        if re.search(r"BELO_WRITE_TOKEN_KEY|belo_write_token_key", src):
            owners.add(".".join(module.split(".")[:2]))
    assert owners == {"apoyo.config", "apoyo.vault_moves", "apoyo.belo_write"}


def test_el_lector_de_belo_no_tiene_herramientas_de_escritura():
    """El lector sigue con su lista cerrada de lectura (security.md §3.2): ninguna herramienta de escritura la comparte."""
    from apoyo.belo.mcp_link import READ_TOOLS
    from apoyo.belo_write.tools import ROLES

    assert set(READ_TOOLS) == {"balances", "transactions", "transaction", "vaults", "vault", "contacts", "contact",
                              "deposit_addresses"}
    assert not set(READ_TOOLS) & set(ROLES)


# ---------------------------------------------------------------- sondas negativas: cada forma de import debe fallar
PROBES = {
    "import x": "import apoyo.belo_write",
    "import x as y": "import apoyo.belo_write as bw",
    "from x import y": "from apoyo.belo_write import port",
    "from x.y import z": "from apoyo.belo_write.mcp_adapter import McpVaultWriter",
    "from paquete import x": "from apoyo import belo_write",
    "relativo from .. import x": "from .. import belo_write",
    "relativo from ..x import y": "from ..belo_write import fake",
    "importlib.import_module": 'import importlib\nimportlib.import_module("apoyo.belo_write")',
    "import_module suelto": 'from importlib import import_module\nimport_module("apoyo.belo_write")',
    "__import__": '__import__("apoyo.belo_write")',
    "import dinámico no resoluble": "import importlib\nimportlib.import_module('apoyo.' + 'belo_' + 'write')",
    "import dentro de una función": "def f():\n    from apoyo import belo_write",
    "el servicio en vez del escritor": "from apoyo import vault_moves",
    "el servicio de transferencias": "from apoyo import transfers",
}
STARTS = ["apoyo.agent", "apoyo.llm", "apoyo.telegram", "apoyo.api", "apoyo.belo", "apoyo.verification"]


def _probe(start: str, src: str, extra: dict | None = None) -> list[str]:
    tree = {start: (src, True), SIGNER: ("X = 1", True), SERVICE: ("Y = 1", True), TRANSFERS: ("W = 1", True),
            "apoyo.domain": ("Z = 1", True),
            **(extra or {})}
    return signer_violations(build_graph(tree))


@pytest.mark.parametrize("start", STARTS)
@pytest.mark.parametrize("label", sorted(PROBES))
def test_sonda_negativa_cada_forma_de_import_hace_fallar_la_guarda(start, label):
    assert _probe(start, PROBES[label]), f"la guarda no detectó «{label}» en {start}"


def test_sonda_negativa_transitiva():
    assert _probe("apoyo.api", "from apoyo import domain", {"apoyo.domain": ("from apoyo import belo_write", True)})
    assert _probe("apoyo.telegram", "from apoyo import ledger",
                  {"apoyo.ledger": ("from apoyo import vault_contract", True),
                   "apoyo.vault_contract": ("from apoyo import vault_moves", True)})


def test_sonda_negativa_un_modulo_cualquiera_que_importe_al_firmante():
    assert signer_violations(build_graph({"apoyo.policy": ("import apoyo.belo_write", True), SIGNER: ("X=1", True)}))


def test_sonda_negativa_importar_el_servicio_fuera_de_la_raiz_de_composicion():
    assert signer_violations(build_graph({"apoyo.expenses": ("from apoyo import vault_moves", True),
                                          SERVICE: ("from apoyo import belo_write", True), SIGNER: ("X=1", True)}))


def test_sonda_positiva_el_servicio_y_la_raiz_de_composicion_pasan():
    tree = {SERVICE: ("from apoyo.belo_write import port\nfrom apoyo.vault_contract import VaultMoveError", True),
            "apoyo.app": ("from apoyo.vault_moves import build_vault_moves", True),
            "apoyo.api": ("from apoyo.vault_contract import VaultMovesPort", True),
            SIGNER: ("X = 1", True), "apoyo.vault_contract": ("Z = 1", True)}
    assert signer_violations(build_graph(tree)) == []


def test_el_arbol_real_existe_en_disco():
    assert (ROOT / "belo_write").is_dir() and (ROOT / "vault_moves").is_dir()


def test_sonda_negativa_el_servicio_de_transferencias_fuera_de_la_raiz_de_composicion():
    assert signer_violations(build_graph({"apoyo.expenses": ("from apoyo import transfers", True),
                                          TRANSFERS: ("from apoyo import belo_write", True), SIGNER: ("X=1", True)}))
    assert signer_violations(build_graph({"apoyo.guardian": ("from apoyo import transfers", True),
                                          TRANSFERS: ("from apoyo import belo_write", True), SIGNER: ("X=1", True)}))


def test_sonda_positiva_las_transferencias_y_la_raiz_de_composicion_pasan():
    tree = {TRANSFERS: ("from apoyo.belo_write.transfer import McpTransferClient\nfrom apoyo.domain import ports", True),
            "apoyo.app": ("from apoyo.transfers import build_transfers", True),
            "apoyo.pipeline": ("from apoyo.domain.ports import TransferDesk", True),
            SIGNER: ("X = 1", True), "apoyo.domain": ("Z = 1", True)}
    assert signer_violations(build_graph(tree)) == []
