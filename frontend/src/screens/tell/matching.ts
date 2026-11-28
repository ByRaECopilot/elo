// Empareja lo que dijo la persona («mamá», «alquiler») con lo que ya tiene registrado. Solo propone cuando hay UNA
// coincidencia clara; la persona lo ve en el formulario y puede cambiarlo. Sin dependencias de React: se prueba con node:test.
import type { Beneficiary, Destination } from "../../api/types";
import { fold, isTeamRole } from "../../lib/team.ts";

const words = (text: string): string[] =>
  fold(text)
    .replace(/[^a-z0-9]+/g, " ")
    .split(" ")
    .filter(Boolean);

const only = <T>(hits: T[]): T | null => (hits.length === 1 ? hits[0] : null);

/** La persona registrada a la que se refiere el texto («mamá», «Graciela», «mi mamá Graciela»), si es una sola. */
export function matchBeneficiary(hint: string | undefined, people: Beneficiary[]): Beneficiary | null {
  const said = new Set(words(hint ?? ""));
  if (!said.size) return null;
  return only(
    people.filter((p) => {
      if (isTeamRole(p.relationship)) return false;
      const name = words(p.display_name).filter((w) => w.length >= 3);
      const relation = words(p.relationship).join(" ");
      return name.some((w) => said.has(w)) || (relation !== "" && said.has(relation));
    }),
  );
}

/** El destino de pago ya registrado que nombra el texto («alquiler» → «Alquiler · Lima»), si es uno solo. */
export function matchBiller(label: string, destinations: Destination[]): Destination | null {
  const said = words(label).filter((w) => w.length >= 3);
  if (!said.length) return null;
  return only(
    destinations.filter((d) => {
      if (d.kind !== "biller") return false;
      const have = new Set(words(d.label));
      return said.every((w) => have.has(w));
    }),
  );
}
