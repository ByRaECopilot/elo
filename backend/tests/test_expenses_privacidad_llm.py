"""Lo que sale hacia el modelo al categorizar gastos: en una cuenta real de belo, solo lo mínimo."""

from __future__ import annotations

import pytest

from apoyo.expenses.privacy import llm_safe_text

from .helpers import make, new_space


@pytest.mark.parametrize("text,sent", [
    ("Inversiones Delta S.A.C.", "Inversiones Delta S.A.C."),
    ("Plaza Vea", "Plaza Vea"),
    ("Netflix", "Netflix"),
    ("  UBER   *trip  ", "UBER *trip"),
    ("Tienda 24", "Tienda 24"),
    ("x" * 200, "x" * 80),
])
def test_un_comercio_pasa_recortado(text, sent):
    assert llm_safe_text(text) == sent


@pytest.mark.parametrize("text", [
    "Juan Pérez", "JUAN PEREZ", "Pago a María López", "Transferencia Ana Ruiz Soto",
    "Pago 0011223344556677", "Yape 999888777", "CBU 12345", "mama@correo.com", "@juanperez", "https://pago.ejemplo/x",
    "www.tienda.pe", "Cliente 12 34 56 78", "", "   ", None,
    "Cafetería Don Pepe",             # la heurística prefiere callar: «Don Pepe» parece un nombre de persona
])
def test_con_datos_personales_no_sale_nada(text):
    assert llm_safe_text(text) is None


class SpyLlm:
    def __init__(self):
        self.seen: list[str] = []

    async def __call__(self, text, space_id):
        self.seen.append(text)
        return "leisure"


def real_expense(c, space: str, ext: str, counterparty: str | None, description: str | None, provider: str = "mcp"):
    c.ledger.insert_movement(space_id=space, provider=provider, external_id=ext, direction="out", amount_minor=1_500,
                             currency="USD", counterparty=counterparty, description=description,
                             occurred_at=c.clock(), observed_at=c.clock(), classification="other", provider_ref=ext,
                             raw_json="{}")


async def test_en_una_cuenta_real_el_modelo_solo_recibe_comercios_sin_datos_personales(settings, clock, prices):
    c = make(settings, clock, prices)
    space = await new_space(c, kind="owner")
    spy = SpyLlm()
    c.expenses._categorize = spy
    real_expense(c, space, "r1", "Inversiones Delta S.A.C.", None)
    real_expense(c, space, "r2", "Juan Pérez", "Pago 0011223344556677")
    real_expense(c, space, "r3", None, "Yape a 999888777")
    await c.expenses.ingest(space)
    assert spy.seen == ["Inversiones Delta S.A.C."]                       # los otros dos ni salieron
    rows = {r["external_id"]: r for r in c.ledger.conn.execute(
        "SELECT m.external_id, l.category, l.categorized_by FROM observed_movements m JOIN expense_labels l "
        "ON l.movement_id=m.id WHERE m.space_id=?", (space,)).fetchall()}
    assert (rows["r1"]["category"], rows["r1"]["categorized_by"]) == ("leisure", "llm")
    assert (rows["r2"]["category"], rows["r2"]["categorized_by"]) == ("other", "rules")      # queda para que la persona lo corrija
    assert (rows["r3"]["category"], rows["r3"]["categorized_by"]) == ("other", "rules")


async def test_las_reglas_siguen_categorizando_aunque_el_texto_traiga_datos_personales(settings, clock, prices):
    c = make(settings, clock, prices)
    space = await new_space(c, kind="owner")
    spy = SpyLlm()
    c.expenses._categorize = spy
    real_expense(c, space, "r1", "Uber", "Viaje de Juan Pérez 0011223344")
    await c.expenses.ingest(space)
    assert spy.seen == []
    [row] = c.ledger.expenses.month(space, "2026-11", "America/Lima")
    assert (row["category"], row["categorized_by"]) == ("transport", "rules")


async def test_la_demo_manda_su_texto_de_ejemplo_sin_cambios(settings, clock, prices):
    c = make(settings, clock, prices)
    space = await new_space(c)
    spy = SpyLlm()
    c.expenses._categorize = spy
    c.ledger.insert_movement(space_id=space, provider="simulated", external_id="d1", direction="out", amount_minor=1_500,
                             currency="USD", counterparty="Juan Pérez Distribuciones", description=None,
                             occurred_at=c.clock(), observed_at=c.clock(), classification="other", provider_ref="d1",
                             raw_json="{}")
    await c.expenses.ingest(space)
    assert spy.seen == ["Juan Pérez Distribuciones"]
