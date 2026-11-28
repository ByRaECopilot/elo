import type { Intent } from "../../api/types";
import { Button } from "../../components/Button";
import { Sheet } from "../../components/Sheet";
import { StatusBadge } from "../../components/StatusBadge";
import { hhmm } from "../../lib/format";
import { badgeFor, intentTitle, ruleName } from "../../lib/intent";
import { useStore } from "../../store/AppStore";

const SOURCE: Record<string, string> = {
  belo_public_api: "cotización de la API pública de Belo",
  belo_public_api_fallback: "cotización de respaldo",
  simulated_fixed: "cotización simulada",
  static_fallback: "cotización fija de respaldo",
};

function Row({ label, children }: { label: string; children: React.ReactNode }) {
  return (
    <div className="flex items-start justify-between gap-4 border-b border-border py-2.5 last:border-b-0 t-small">
      <dt className="text-muted">{label}</dt>
      <dd className="text-right font-medium">{children}</dd>
    </div>
  );
}

function fxLine(i: Intent): string | null {
  if (!i.fx || i.pay.currency === i.debit.currency) return null;
  return `1 USD = ${i.fx.rate} ${i.pay.currency} · ${SOURCE[i.fx.source] ?? i.fx.source}`;
}

const Close = ({ onClose }: { onClose: () => void }) => (
  <Button data-autofocus variant="primary" full onClick={onClose}>
    Entendido
  </Button>
);

/** Detalle del movimiento (P3): frase completa, regla, montos, hora, cotización y estado. */
export function DetailSheet({ intent, onClose }: { intent: Intent | null; onClose: () => void }) {
  const { mandate } = useStore();
  const fx = intent ? fxLine(intent) : null;
  return (
    <Sheet open={intent !== null} onClose={onClose} title="Detalle del movimiento" footer={<Close onClose={onClose} />}>
      {intent && (
        <div className="space-y-3">
          <p className="t-body">{intent.explanation.text}</p>
          <dl>
            <Row label="Movimiento">{intentTitle(intent)}</Row>
            <Row label="Regla">{ruleName(intent, mandate?.mandate?.rules ?? null)}</Row>
            <Row label="Sale de tu cuenta">{intent.debit.display}</Row>
            {intent.pay.currency !== intent.debit.currency && <Row label="Llega">{intent.pay.display}</Row>}
            <Row label="Hora">{hhmm(intent.created_at)}</Row>
            {fx && <Row label="Cotización">{fx}</Row>}
            <Row label="Estado">
              <StatusBadge status={badgeFor(intent)} />
            </Row>
            {intent.kind === "support_transfer" && (
              <Row label="Cómo llega">
                {intent.team
                  ? "Dólares digitales (USDT) a su belo, en minutos: simulado"
                  : "Transferencia simulada al destino registrado"}
              </Row>
            )}
          </dl>
          {intent.execution?.rail && (
            <details className="rounded-md bg-surface-2 p-3 t-caption text-muted">
              <summary className="cursor-pointer font-semibold">Detalle técnico (simulado)</summary>
              <p className="mt-1">
                Activo {intent.execution.rail.token} · red {intent.execution.rail.network}
                {intent.execution.provider_ref ? ` · ref. ${intent.execution.provider_ref}` : ""}
              </p>
            </details>
          )}
        </div>
      )}
    </Sheet>
  );
}

/** Comprobante de un envío aprobado (P4a, H10). */
export function ReceiptSheet({ intent, onClose }: { intent: Intent | null; onClose: () => void }) {
  const { mandate } = useStore();
  const fx = intent ? fxLine(intent) : null;
  return (
    <Sheet open={intent !== null} onClose={onClose} title="Comprobante" footer={<Close onClose={onClose} />}>
      {intent && (
        <div className="space-y-3">
          <div>
            <div className="t-h3">
              Cubre: {intent.purpose ?? "tu apoyo"}
              {intent.beneficiary ? ` · ${intent.beneficiary.display_name}` : ""}
            </div>
            <div className="t-amount-lg money">{intent.debit.display}</div>
            <div className="t-small text-muted">≈ {intent.pay.display}</div>
          </div>
          <dl>
            <Row label="Cómo llegó">Transferencia simulada al destino registrado</Row>
            {intent.execution && intent.approval?.decision === "approved" && (
              <Row label="Aprobado">Por ti a las {hhmm(intent.execution.recorded_at)}</Row>
            )}
            <Row label="Regla">{ruleName(intent, mandate?.mandate?.rules ?? null)}</Row>
            {fx && <Row label="Cotización">{fx}</Row>}
            <Row label="Marca">Simulado</Row>
          </dl>
        </div>
      )}
    </Sheet>
  );
}
