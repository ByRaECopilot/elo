// El plan de cortes del onboarding: opciones, resumen y valores válidos.
import assert from "node:assert/strict";
import { test } from "node:test";
import {
  CUT_HOURS,
  choiceOf,
  customLabel,
  cutExplain,
  cutPlanSummary,
  dayOf,
  isValidDay,
  isValidTime,
  planOf,
  scheduleOfSelection,
  selectionOfSchedule,
  timeOf,
} from "../src/lib/cutPlan.ts";

test("el resumen dice los tres planes y el default", () => {
  assert.equal(cutPlanSummary("twice_monthly"), "Cortes: 15 y fin de mes · 18:00");
  assert.equal(cutPlanSummary(undefined), "Cortes: 15 y fin de mes · 18:00");
  assert.equal(cutPlanSummary("month_end"), "Cortes: fin de mes · 18:00");
  assert.equal(cutPlanSummary({ monthly_day: 10 }), "Cortes: día 10 · 18:00");
});

test("de plan a opción y de opción a plan", () => {
  assert.equal(choiceOf("month_end"), "month_end");
  assert.equal(choiceOf({ monthly_day: 3 }), "monthly_day");
  assert.equal(choiceOf(undefined), "twice_monthly");
  assert.equal(dayOf({ monthly_day: 3 }), 3);
  assert.equal(dayOf("month_end"), null);
  assert.deepEqual(planOf("monthly_day", 12), { monthly_day: 12 });
  assert.deepEqual(planOf("monthly_day", null), { monthly_day: 5 });
  assert.equal(planOf("twice_monthly", 12), "twice_monthly");
});

test("el día va de 1 a 28", () => {
  assert.ok(isValidDay(1) && isValidDay(28));
  assert.ok(!isValidDay(0) && !isValidDay(29) && !isValidDay(1.5) && !isValidDay(Number.NaN));
});

// Editor del plan firmado: reglas de corte <-> opción.
const end = { kind: "month_end", time: "18:00" } as const;
const day = (d: number, time = "18:00") => ({ kind: "monthly_day", day: d, time }) as const;

test("las reglas encajan en las tres opciones y vuelven iguales", () => {
  const twice = { rules: [day(15), end] };
  const monthEnd = { rules: [end] };
  const on10 = { rules: [day(10)] };
  assert.equal(selectionOfSchedule(twice).choice, "twice_monthly");
  assert.equal(selectionOfSchedule({ rules: [end, day(15)] }).choice, "twice_monthly");
  assert.equal(selectionOfSchedule(monthEnd).choice, "month_end");
  assert.equal(selectionOfSchedule(on10).choice, "monthly_day");
  assert.equal(selectionOfSchedule(on10).day, 10);
  for (const s of [twice, monthEnd, on10]) assert.deepEqual(scheduleOfSelection(selectionOfSchedule(s)), s);
});

test("sin reglas: dos veces al mes; elegir otra opción da las reglas de esa opción a las 18:00", () => {
  const base = selectionOfSchedule(undefined);
  assert.equal(base.choice, "twice_monthly");
  assert.deepEqual(scheduleOfSelection({ ...base, choice: "month_end" }), { rules: [end] });
  assert.deepEqual(scheduleOfSelection({ ...base, choice: "monthly_day", day: 28 }), { rules: [day(28)] });
  assert.deepEqual(scheduleOfSelection(base), { rules: [day(15), end] });
});

test("cualquier otra combinación queda «Personalizado» y se conserva tal cual, también si la cambian y vuelven", () => {
  const odd = [
    { rules: [{ kind: "weekly", weekday: 5, time: "18:00" }] },
    { rules: [day(10), end] },
    { rules: [day(15, "09:00"), { kind: "month_end", time: "10:00" }] },
    { rules: [day(31)] },
    { rules: [] },
  ] as const;
  for (const s of odd) {
    const sel = selectionOfSchedule(s as never);
    assert.equal(sel.choice, "custom");
    assert.deepEqual(scheduleOfSelection(sel), s);
    assert.deepEqual(scheduleOfSelection({ ...sel, choice: "month_end" }), { rules: [end] });
    assert.deepEqual(scheduleOfSelection({ ...sel, choice: "custom" }), s);
  }
  assert.equal(customLabel(selectionOfSchedule({ rules: [day(10), end] })), "Personalizado: el 10 y a fin de mes, 18:00");
});

test("la hora elegida va en todas las reglas y vuelve igual", () => {
  const at = (time: string) =>
    ({
      twice: { rules: [day(15, time), { kind: "month_end", time }] },
      monthEnd: { rules: [{ kind: "month_end", time }] },
      on10: { rules: [day(10, time)] },
    }) as const;
  for (const time of ["00:00", "07:00", "09:30", "23:00"]) {
    const { twice, monthEnd, on10 } = at(time);
    for (const s of [twice, monthEnd, on10]) {
      const sel = selectionOfSchedule(s as never);
      assert.notEqual(sel.choice, "custom");
      assert.equal(sel.time, time);
      assert.deepEqual(scheduleOfSelection(sel), s);
    }
  }
  const base = selectionOfSchedule(undefined);
  assert.equal(base.time, "18:00");
  assert.deepEqual(scheduleOfSelection({ ...base, time: "06:00" }), { rules: [day(15, "06:00"), { kind: "month_end", time: "06:00" }] });
  assert.deepEqual(scheduleOfSelection({ ...base, choice: "monthly_day", day: 3, time: "21:00" }), { rules: [day(3, "21:00")] });
});

test("horas del selector, validación y texto con la hora elegida", () => {
  assert.equal(CUT_HOURS.length, 24);
  assert.equal(CUT_HOURS[0], "00:00");
  assert.equal(CUT_HOURS[23], "23:00");
  assert.ok(isValidTime("00:00") && isValidTime("23:59") && isValidTime("18:00"));
  assert.ok(!isValidTime("24:00") && !isValidTime("9:00") && !isValidTime("18:60") && !isValidTime(""));
  assert.equal(timeOf(undefined), "18:00");
  assert.equal(timeOf(null), "18:00");
  assert.equal(timeOf("basura"), "18:00");
  assert.equal(timeOf("07:00"), "07:00");
  assert.ok(cutExplain("07:00").startsWith("Cuando llegue ese día, a las 07:00, haré solo los pagos de tu plan"));
  assert.ok(cutExplain(undefined).includes("a las 18:00,"));
  assert.equal(cutPlanSummary("month_end", "07:00"), "Cortes: fin de mes · 07:00");
  assert.equal(cutPlanSummary({ monthly_day: 10 }, "21:00"), "Cortes: día 10 · 21:00");
  assert.equal(cutPlanSummary("twice_monthly", null), "Cortes: 15 y fin de mes · 18:00");
});
