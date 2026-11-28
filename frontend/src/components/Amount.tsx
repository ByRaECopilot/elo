import type { Money } from "../api/types";

/**
 * Regla única: sale USD, llega local. USD en grande (`debit`), debajo lo que llega en moneda local
 * (`pay`) cuando es otra moneda. Ambos textos son `Money.display`, tal cual los entrega la API.
 */
export function Amount({
  debit,
  pay,
  size = "md",
  align = "right",
}: {
  debit: Money;
  pay?: Money | null;
  size?: "md" | "lg";
  align?: "left" | "right";
}) {
  const showLocal = pay && pay.currency !== debit.currency && !/^USD[TC]?$/.test(pay.currency);
  return (
    <div className={`shrink-0 whitespace-nowrap ${align === "right" ? "text-right" : "text-left"}`}>
      <div className={`money ${size === "lg" ? "t-amount-lg" : "text-[16px] leading-6 font-bold"}`}>{debit.display}</div>
      {showLocal && <div className="t-caption text-muted">≈ {pay!.display}</div>}
    </div>
  );
}
