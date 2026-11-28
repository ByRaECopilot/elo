"""Frontera dura: `agent` y `llm` nunca alcanzan `executor` ni `belo`, ni directa ni transitivamente.

La guarda recorre el AST (no hace grep). Cada forma de import tiene su SONDA NEGATIVA: un árbol sintético que debe
hacer fallar la guarda; una guarda sin sondas negativas no cuenta como entregada.
"""

from __future__ import annotations

import ast
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent / "apoyo"
DYNAMIC = "<dynamic>"
FORBIDDEN_FOR_MODEL = {"apoyo.executor", "apoyo.belo"}


def _top(name: str) -> str | None:
    parts = name.split(".")
    return ".".join(parts[:2]) if parts[0] == "apoyo" and len(parts) >= 2 else None


def _resolve(module: str, is_pkg: bool, level: int, target: str | None) -> str:
    if level == 0:
        return target or ""
    pkg = module.split(".") if is_pkg else module.split(".")[:-1]
    base = pkg[: len(pkg) - (level - 1)]
    return ".".join(base + ([target] if target else []))


def imports_of(source: str, module: str, is_pkg: bool) -> set[str]:
    """Nombres absolutos importados. Un import dinámico no resoluble se marca con DYNAMIC."""
    found: set[str] = set()
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Import):
            found.update(a.name for a in node.names)
        elif isinstance(node, ast.ImportFrom):
            base = _resolve(module, is_pkg, node.level, node.module)
            found.add(base)
            found.update(f"{base}.{a.name}" for a in node.names if a.name != "*")  # `from paquete import x`
        elif isinstance(node, ast.Call):
            fn = node.func
            name = fn.attr if isinstance(fn, ast.Attribute) else getattr(fn, "id", None)
            if name in ("import_module", "__import__"):
                arg = node.args[0] if node.args else None
                if isinstance(arg, ast.Constant) and isinstance(arg.value, str):
                    found.add(arg.value)
                else:
                    found.add(DYNAMIC)
    return found


def build_graph(sources: dict[str, tuple[str, bool]]) -> dict[str, set[str]]:
    graph: dict[str, set[str]] = {}
    for module, (src, is_pkg) in sources.items():
        node = _top(module)
        if node is None:
            continue
        edges = graph.setdefault(node, set())
        for imp in imports_of(src, module, is_pkg):
            if imp == DYNAMIC:
                edges.add(DYNAMIC)
            elif (t := _top(imp)) and t != node:
                edges.add(t)
    return graph


def reachable(graph: dict[str, set[str]], start: str) -> set[str]:
    seen, todo = set(), [start]
    while todo:
        cur = todo.pop()
        for nxt in graph.get(cur, ()):
            if nxt not in seen:
                seen.add(nxt)
                todo.append(nxt)
    return seen


def model_boundary_violations(graph: dict[str, set[str]]) -> list[str]:
    bad = []
    for start in ("apoyo.agent", "apoyo.llm"):
        reach = reachable(graph, start)
        bad += [f"{start} -> {m}" for m in sorted(reach & FORBIDDEN_FOR_MODEL)]
        if DYNAMIC in graph.get(start, ()):
            bad.append(f"{start} usa un import dinámico no resoluble")
    return bad


def load_real_tree() -> dict[str, tuple[str, bool]]:
    out = {}
    for path in ROOT.rglob("*.py"):
        rel = path.relative_to(ROOT.parent).with_suffix("")
        is_pkg = rel.name == "__init__"
        parts = rel.parts[:-1] if is_pkg else rel.parts
        out[".".join(parts)] = (path.read_text(encoding="utf-8"), is_pkg)
    return out


# ---------------------------------------------------------------- el árbol real
def test_el_arbol_real_respeta_la_frontera():
    assert model_boundary_violations(build_graph(load_real_tree())) == []


def test_imports_directos_permitidos_por_modulo():
    allowed = {
        "apoyo.domain": set(), "apoyo.config": set(), "apoyo.planner": {"apoyo.domain"},
        "apoyo.policy": {"apoyo.domain"}, "apoyo.llm": {"apoyo.domain", "apoyo.config"},
        "apoyo.agent": {"apoyo.domain", "apoyo.llm"}, "apoyo.ledger": {"apoyo.domain"},
        "apoyo.explain": {"apoyo.domain"}, "apoyo.belo": {"apoyo.domain"},
        "apoyo.prices": {"apoyo.domain", "apoyo.config"},
        "apoyo.executor": {"apoyo.domain", "apoyo.ledger", "apoyo.belo", "apoyo.config"},
    }
    graph = build_graph(load_real_tree())
    for module, ok in allowed.items():
        extra = {m for m in graph.get(module, set()) if m not in ok}
        assert not extra, f"{module} importa fuera de su frontera: {sorted(extra)}"


def test_la_api_no_importa_executor_ni_el_modelo():
    graph = build_graph(load_real_tree())
    assert not graph["apoyo.api"] & {"apoyo.executor", "apoyo.llm", "apoyo.agent"}
    assert "apoyo.executor" not in graph["apoyo.pipeline"]


def test_solo_guardian_y_la_raiz_de_composicion_importan_el_ejecutor():
    graph = build_graph(load_real_tree())
    importers = {m for m, deps in graph.items() if "apoyo.executor" in deps}
    assert importers == {"apoyo.guardian", "apoyo.app"}


# ---------------------------------------------------------------- sondas negativas: cada forma de import debe fallar
def _probe(agent_src: str, extra: dict[str, tuple[str, bool]] | None = None, module="apoyo.agent", is_pkg=True):
    tree = {
        module: (agent_src, is_pkg),
        "apoyo.executor": ("X = 1", True),
        "apoyo.belo": ("Y = 1", True),
        "apoyo.domain": ("Z = 1", True),
        "apoyo.llm": ("W = 1", True),
        **(extra or {}),
    }
    return model_boundary_violations(build_graph(tree))


PROBES = {
    "import x": "import apoyo.executor",
    "import x as y": "import apoyo.executor as ex",
    "from x import y": "from apoyo.executor import run",
    "from paquete import x": "from apoyo import executor",
    "from paquete import x (belo)": "from apoyo import belo",
    "from x.y import z": "from apoyo.belo.port import BeloOperator",
    "relativo from .. import x": "from .. import executor",
    "relativo from ..x import y": "from ..executor import run",
    "importlib.import_module": 'import importlib\nimportlib.import_module("apoyo.executor")',
    "import_module suelto": 'from importlib import import_module\nimport_module("apoyo.belo")',
    "__import__": '__import__("apoyo.executor")',
    "import dinámico no constante": "import importlib\nname = 'apoyo.' + 'exec' + 'utor'\nimportlib.import_module(name)",
    "import dentro de una función": "def f():\n    from apoyo import executor",
}


@pytest.mark.parametrize("label", sorted(PROBES))
def test_sonda_negativa_en_agent(label):
    assert _probe(PROBES[label]), f"la guarda no detectó: {label}"


@pytest.mark.parametrize("label", sorted(PROBES))
def test_sonda_negativa_en_llm(label):
    tree = {"apoyo.llm": (PROBES[label], True), "apoyo.executor": ("X=1", True), "apoyo.belo": ("Y=1", True),
            "apoyo.agent": ("Q=1", True)}
    assert model_boundary_violations(build_graph(tree)), f"la guarda no detectó en llm: {label}"


def test_sonda_negativa_transitiva():
    # agent -> domain -> belo: ningún import directo en agent, pero alcanza al adaptador
    assert _probe("from apoyo import domain", {"apoyo.domain": ("from apoyo import belo", True)})
    # agent -> llm -> executor
    assert _probe("from apoyo.llm import X", {"apoyo.llm": ("import apoyo.executor", True)})


def test_sonda_positiva_un_agent_limpio_pasa():
    assert _probe("from apoyo.domain import Money\nfrom apoyo.llm import LLMClient") == []


# ---------------------------------------------------------------- toda intención nace de un corte
def insert_intent_callers(sources: dict[str, tuple[str, bool]]) -> set[str]:
    """Módulos que LLAMAN a `insert_intent` (la definición en `apoyo.ledger` no es una llamada)."""
    found = set()
    for module, (src, _) in sources.items():
        for node in ast.walk(ast.parse(src)):
            if isinstance(node, ast.Call):
                fn = node.func
                if (fn.attr if isinstance(fn, ast.Attribute) else getattr(fn, "id", None)) == "insert_intent":
                    found.add(module)
    return found


def test_solo_el_pipeline_crea_intenciones():
    callers = insert_intent_callers(load_real_tree())
    assert callers <= {"apoyo.pipeline"}, f"insert_intent se llama fuera del pipeline: {sorted(callers)}"


@pytest.mark.parametrize("src", [
    "ledger.insert_intent(**f)",
    "self.ledger.insert_intent(space_id='s')",
    "def f(L):\n    return L.insert_intent()",
    "insert_intent()",
])
def test_sonda_negativa_insert_intent_fuera_del_pipeline_se_detecta(src):
    assert insert_intent_callers({"apoyo.telegram": (src, True)}) == {"apoyo.telegram"}


def test_sonda_positiva_la_definicion_no_cuenta_como_llamada():
    assert insert_intent_callers({"apoyo.ledger": ("class L:\n    def insert_intent(self, **f): ...", True)}) == set()


# ---------------------------------------------------------------- Telegram y verificación no alcanzan el dinero
def money_reach_violations(graph: dict[str, set[str]]) -> list[str]:
    bad = []
    for start in ("apoyo.telegram", "apoyo.verification"):
        reach = reachable(graph, start)
        bad += [f"{start} -> {m}" for m in sorted(reach & {"apoyo.executor", "apoyo.belo", "apoyo.pipeline"})]
    return bad


def test_telegram_y_verification_no_alcanzan_executor_belo_ni_pipeline():
    assert money_reach_violations(build_graph(load_real_tree())) == []


@pytest.mark.parametrize("src", ["from apoyo import pipeline", "import apoyo.executor", "from apoyo.belo.port import X"])
def test_sonda_negativa_telegram_que_alcanza_el_dinero_se_detecta(src):
    tree = {"apoyo.telegram": (src, True), "apoyo.pipeline": ("X = 1", True), "apoyo.executor": ("Y = 1", True),
            "apoyo.belo": ("Z = 1", True)}
    assert money_reach_violations(build_graph(tree))


def test_sonda_negativa_telegram_transitivo_via_otro_modulo():
    tree = {"apoyo.verification": ("from apoyo import ledger", True), "apoyo.ledger": ("from apoyo import belo", True),
            "apoyo.belo": ("Z = 1", True)}
    assert money_reach_violations(build_graph(tree)) == ["apoyo.verification -> apoyo.belo"]
