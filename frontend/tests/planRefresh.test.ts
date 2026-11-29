// Tras firmar o cambiar el plan, el Panel debe refrescarse entero (corte, meta del mes, estado), no solo el plan.
import assert from "node:assert/strict";
import { readFileSync, readdirSync, statSync } from "node:fs";
import { join } from "node:path";
import { test } from "node:test";
import { PLAN_DEPENDENTS, refreshPlanWith, type PlanReaders } from "../src/lib/planRefresh.ts";

const readers = (log: string[], fail?: string): PlanReaders =>
  Object.fromEntries(
    PLAN_DEPENDENTS.map((key) => [
      key,
      async () => {
        log.push(key);
        if (key === fail) throw new Error(`falló ${key}`);
      },
    ]),
  ) as PlanReaders;

test("cambiar el plan vuelve a leer el plan, el estado, el próximo corte y la meta del mes", async () => {
  const log: string[] = [];
  await refreshPlanWith(readers(log));
  assert.deepEqual([...log].sort(), ["mandate", "month", "period", "state"]);
});

test("si una lectura falla, el conjunto falla (quien firmó no ve un Panel a medias como bueno)", async () => {
  await assert.rejects(refreshPlanWith(readers([], "period")), /falló period/);
});

const files = (dir: string): string[] =>
  readdirSync(dir).flatMap((n) => {
    const p = join(dir, n);
    return statSync(p).isDirectory() ? files(p) : p.endsWith(".tsx") ? [p] : [];
  });

test("toda pantalla que firma un plan refresca con refreshPlan, no a mano", () => {
  const signers = files("src").filter((f) => readFileSync(f, "utf8").includes("api.saveMandate("));
  assert.ok(signers.length >= 3, `se esperaban al menos 3 pantallas que firman, hay ${signers.length}`);
  for (const f of signers) {
    const src = readFileSync(f, "utf8");
    assert.ok(src.includes("refreshPlan()"), `${f} firma pero no llama a refreshPlan()`);
    assert.ok(!/Promise\.all\(\[\s*refreshMandate\(\),\s*refreshState\(\)/.test(src), `${f} refresca a mano solo el plan y el estado`);
  }
});
