import type { Bucket, Money, PeriodView, PlannedMove, ShortfallMode, SupportShare } from "../api/types";

/** La vista previa «Si el corte fuera ahora» avisa cuando lo proyectado queda por debajo de lo requerido. */
export function isShort(required: Money, projected: Money): boolean {
  return projected.amount_minor < required.amount_minor;
}

export type PreviewRowData = { key: string; label: string; required: Money; projected: Money; bucket: Bucket };
type Preview = NonNullable<PeriodView["preview"]>;

const DEFAULT_ORDER: Bucket[] = ["obligations", "team", "support", "buffer", "savings"];

function bucketOf(m: PlannedMove): Bucket {
  if (m.kind === "own_payment") return "obligations";
  if (m.kind === "savings_conversion") return "savings";
  return m.team ? "team" : "support";
}

/** Filas de la vista previa en el MISMO orden de reparto del plan (`priority_order`); dentro de un cubo, el orden del servidor.
 * Incluye lo que quedó sin un centavo (solo para verlo) y la reserva. */
export function previewRows(pv: Preview, order: Bucket[] = DEFAULT_ORDER): PreviewRowData[] {
  const move = (m: PlannedMove): PreviewRowData => ({ key: m.move_key, label: m.label, required: m.required ?? m.debit, projected: m.debit, bucket: bucketOf(m) });
  const zero = (required: Money): Money => ({ amount_minor: 0, currency: required.currency, display: "USD 0,00" });
  const unfunded = (pv.unfunded ?? []).map((u) => ({ key: u.move_key, label: u.label, required: u.required, projected: zero(u.required), bucket: "support" as Bucket }));
  const rows: PreviewRowData[] = [
    ...pv.moves.map(move),
    ...unfunded,
    { key: "buffer", label: "Reserva", required: pv.buffer_required ?? pv.buffer_reserved, projected: pv.buffer_reserved, bucket: "buffer" },
  ];
  const rank = (b: Bucket) => {
    const i = order.indexOf(b);
    return i < 0 ? order.length : i;
  };
  return rows
    .map((r, i) => ({ r, i }))
    .sort((a, b) => rank(a.r.bucket) - rank(b.r.bucket) || a.i - b.i)
    .map(({ r }) => r);
}

export const SHORTFALL_MODES: { mode: ShortfallMode; label: string }[] = [
  { mode: "support_prorata", label: "Proporcional a cada monto" },
  { mode: "support_by_priority", label: "Completo en orden (el primero primero)" },
  { mode: "support_hold", label: "Retener hasta el próximo corte" },
];

const STATIC_LINE: Record<ShortfallMode, string> = {
  support_prorata: "Si no alcanza, cada persona recibe el mismo porcentaje de su monto.",
  support_by_priority: "Si no alcanza, la primera recibe todo su monto, luego la siguiente, hasta donde llegue.",
  support_hold: "Si no alcanza, no envío apoyo y lo cobrado queda para el próximo corte.",
};

function joinEs(parts: string[]): string {
  return parts.length <= 1 ? (parts[0] ?? "") : `${parts.slice(0, -1).join(", ")} y ${parts[parts.length - 1]}`;
}

/** UNA línea con lo que pasaría HOY con la forma elegida, calculada con el reparto real del período. */
export function shortfallLine(
  mode: ShortfallMode,
  period: PeriodView | null,
  nameOf: (beneficiaryId: string) => string,
): string {
  const pv = period?.preview;
  if (!period || !pv) return STATIC_LINE[mode];
  const option = pv.by_mode?.find((o) => o.option_key === mode);
  if (!option) return "Con lo cobrado hoy alcanza para todo el apoyo.";
  const head = `Con lo cobrado hoy (${period.collected.display}),`;
  const shares: SupportShare[] = option.support;
  const required = shares.reduce((n, s) => n + s.required.amount_minor, 0);
  const given = shares.reduce((n, s) => n + s.projected.amount_minor, 0);
  if (shares.length === 0 || given === 0) return `${head} nadie recibiría apoyo: queda para el próximo corte.`;
  if (mode === "support_prorata") return `${head} cada persona recibiría el ${Math.round((given * 100) / required)} % de su monto.`;
  const got = shares.filter((s) => s.projected.amount_minor > 0).map((s) => `${nameOf(s.beneficiary_id)} recibiría ${s.projected.display}`);
  const none = shares.filter((s) => s.projected.amount_minor === 0).map((s) => nameOf(s.beneficiary_id));
  const first = joinEs(got);
  return none.length ? `${head} ${first} y ${joinEs(none)} nada.` : `${head} ${first}.`;
}
