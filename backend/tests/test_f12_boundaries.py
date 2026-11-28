"""F-12: un mensaje de Telegram no puede crear un pago. `apoyo.telegram` no alcanza, ni transitivamente, el ejecutor,
el adaptador de Belo ni el pipeline; la API no importa al bot. Cada forma de import tiene su sonda negativa."""

from __future__ import annotations

import pytest

from .test_import_boundaries import build_graph, load_real_tree, reachable

FORBIDDEN = {"apoyo.executor", "apoyo.belo", "apoyo.pipeline", "apoyo.guardian", "apoyo.planner", "apoyo.policy",
             "apoyo.verification", "apoyo.api", "apoyo.scheduler"}
ALLOWED_DIRECT = {"apoyo.domain", "apoyo.config", "apoyo.ledger", "apoyo.explain", "apoyo.agent"}


def telegram_violations(graph: dict[str, set[str]]) -> list[str]:
    bad = [f"apoyo.telegram -> {m}" for m in sorted(reachable(graph, "apoyo.telegram") & FORBIDDEN)]
    if "<dynamic>" in graph.get("apoyo.telegram", ()):
        bad.append("import dinámico no resoluble")
    return bad


def test_el_arbol_real_respeta_la_frontera_del_bot():
    graph = build_graph(load_real_tree())
    assert telegram_violations(graph) == []
    assert graph["apoyo.telegram"] <= ALLOWED_DIRECT, sorted(graph["apoyo.telegram"] - ALLOWED_DIRECT)


def test_la_api_no_importa_al_bot_y_el_bot_no_importa_a_la_api():
    graph = build_graph(load_real_tree())
    assert "apoyo.telegram" not in graph["apoyo.api"]
    assert "apoyo.api" not in graph["apoyo.telegram"]


def test_solo_la_raiz_de_composicion_conoce_al_bot():
    graph = build_graph(load_real_tree())
    importers = {m for m, deps in graph.items() if "apoyo.telegram" in deps}
    assert importers == {"apoyo.app", "apoyo.views"}


PROBES = {
    "import x": "import apoyo.executor",
    "from x import y": "from apoyo.pipeline import Pipeline",
    "from paquete import x": "from apoyo import belo",
    "relativo": "from .. import executor",
    "guardián": "from apoyo.guardian import Guardian",
    "verificación": "from apoyo.verification import VerificationService",
    "dinámico": "import importlib\nimportlib.import_module('apoyo.' + 'executor')",
    "en una función": "def f():\n    from apoyo import executor",
}


@pytest.mark.parametrize("label", sorted(PROBES))
def test_sonda_negativa_el_bot_importando_algo_prohibido_falla(label):
    tree = {"apoyo.telegram.bot": (PROBES[label], False), "apoyo.executor": ("X=1", True),
            "apoyo.belo": ("Y=1", True), "apoyo.pipeline": ("Z=1", True), "apoyo.guardian": ("G=1", True),
            "apoyo.verification": ("V=1", True)}
    assert telegram_violations(build_graph(tree)), f"la guarda no detectó: {label}"


def test_sonda_negativa_transitiva():
    tree = {"apoyo.telegram.bot": ("from apoyo import ledger", False), "apoyo.ledger": ("from apoyo import belo", True),
            "apoyo.belo": ("Y=1", True)}
    assert telegram_violations(build_graph(tree)) == ["apoyo.telegram -> apoyo.belo"]


def test_sonda_positiva_un_bot_limpio_pasa():
    tree = {"apoyo.telegram.bot": ("from apoyo.domain import Money\nfrom apoyo.ledger import Ledger", False),
            "apoyo.domain": ("Z=1", True), "apoyo.ledger": ("from apoyo import domain", True)}
    assert telegram_violations(build_graph(tree)) == []
