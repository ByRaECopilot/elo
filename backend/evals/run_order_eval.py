"""Evaluación de «Órdenes por chat o voz» contra el modelo REAL (cinco órdenes).

No corre en la CI ni en `pytest`: hace llamadas de pago. Uso, desde `backend/`:

    LLM_ENABLED=1 DEEPSEEK_API_KEY="$(cat <ruta-a-la-key>)" uv run python evals/run_order_eval.py [--json salida.json]

Corre `interpret_order` (el mismo código de producción) sobre `order_cases.jsonl` con una libreta fija (Graciela, Tomás,
la cuenta del BCP y una cuenta sin confirmar) y compara el resultado FINAL (tras la defensa de código) con lo esperado.
Guarda también lo que el modelo crudo devolvió, para ver qué descartó el código.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
import time
from dataclasses import replace
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from apoyo.agent.orders import OrderTarget, interpret_order  # noqa: E402
from apoyo.config import Settings  # noqa: E402
from apoyo.llm import DeepSeekClient  # noqa: E402

CASES = Path(__file__).with_name("order_cases.jsonl")
TARGETS = (
    OrderTarget("d-gra", "Graciela · Rosario", ("Graciela", "mamá", "Graciela · Rosario"), "0170000000000012345678"),
    OrderTarget("d-tom", "Tomás · Rosario", ("Tomás", "hermano", "Tomás · Rosario"), "0170000000000087654321"),
    OrderTarget("d-bcp", "Cuenta BCP", ("Cuenta BCP",), "biller:cuenta-bcp"),
    OrderTarget("d-car", "Carlos · Lima", ("Carlos", "primo", "Carlos · Lima"), "0170000000000011111111", False, "pending"),
)


class Recorder:
    def __init__(self, inner: DeepSeekClient) -> None:
        self.inner, self.raw, self.seconds, self.outcome, self.calls = inner, None, 0.0, "sin llamada", 0

    async def complete_json(self, **kw):
        start = time.perf_counter()
        res = await self.inner.complete_json(**kw)
        self.seconds, self.raw, self.outcome, self.calls = time.perf_counter() - start, res.value, res.outcome, self.calls + 1
        return res

    def status(self):
        return self.inner.status()


async def run(only: set[str] | None) -> dict:
    key = os.environ.get("DEEPSEEK_API_KEY", "").strip()
    if os.environ.get("LLM_ENABLED") != "1" or not key:
        sys.exit("Faltan LLM_ENABLED=1 y DEEPSEEK_API_KEY: esta evaluación llama al modelo real.")
    settings = replace(Settings(), llm_model=os.environ.get("LLM_MODEL", "").strip() or "deepseek-chat",
                       llm_base_url=os.environ.get("LLM_BASE_URL", "").strip() or "https://api.deepseek.com")
    client = DeepSeekClient(settings, key)
    results = []
    for line in CASES.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        case = json.loads(line)
        if only and case["id"] not in only:
            continue
        rec = Recorder(client)
        got = await interpret_order(rec, case["text"], TARGETS)
        final = {"status": got.status, "destination_id": got.target.destination_id if got.target else None,
                 "amount_minor": got.amount_minor, "currency": got.currency, "purpose": got.purpose}
        bad = [f"{k}: esperado {v!r}, salió {final[k]!r}" for k, v in case["expect"].items() if final.get(k) != v]
        results.append({"id": case["id"], "kind": case["kind"], "text": case["text"], "final": final,
                        "raw_model": rec.raw.model_dump(mode="json") if rec.raw is not None else None,
                        "model_calls": rec.calls, "seconds": round(rec.seconds, 2), "problems": bad})
        print(f"  [{'ok ' if not bad else 'MAL'}] {case['id']} {rec.seconds:5.2f}s  {final}  {'; '.join(bad)}", flush=True)
    return {"model": client.served_model, "requested_model": settings.llm_model, "results": results}


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--json", help="guarda el detalle por caso")
    parser.add_argument("--only", help="ids separados por coma")
    args = parser.parse_args()
    data = asyncio.run(run(set(args.only.split(",")) if args.only else None))
    rs = data["results"]
    print(f"\nModelo pedido: {data['requested_model']} · servido: {data['model']} · "
          f"órdenes correctas: {sum(1 for r in rs if not r['problems'])} de {len(rs)}")
    if args.json:
        Path(args.json).write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")


if __name__ == "__main__":
    main()
