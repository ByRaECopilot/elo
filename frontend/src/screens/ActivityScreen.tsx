import { CircleAlert, Hand, Inbox, Pause } from "lucide-react";
import { useEffect, useMemo, useRef, useState } from "react";
import type { Intent } from "../api/types";
import { Button } from "../components/Button";
import { useSecondsLeft } from "../components/Countdown";
import { EmptyState, ErrorState, Notice } from "../components/feedback";
import { GuideStrip } from "../components/Narrator";
import { PageHeader, Screen } from "../components/Shell";
import { BagHistory } from "../components/Bag";
import { VaultMoveCard } from "../components/VaultMoveCard";
import { mmss } from "../lib/format";
import { useReducedMotion } from "../lib/useReducedMotion";
import { useRouter } from "../router";
import { BUFFER_KEY, useStore } from "../store/AppStore";
import { ApprovalCard } from "./activity/ApprovalCard";
import { CutHeader } from "./activity/IncomeHeader";
import { BufferRow, MovementRow } from "./activity/MovementRow";
import { BeloTxSheet } from "./activity/BeloTxSheet";
import { DetailSheet, ReceiptSheet } from "./activity/Sheets";

type Row = { key: string; intent: Intent | null };

/** Chip fijo cuando la tarjeta de OK sale de pantalla. */
function PendingChip({ intent, onSee }: { intent: Intent; onSee: () => void }) {
  const { offsetOf } = useStore();
  const a = intent.approval!;
  const left = useSecondsLeft(a.expires_at, offsetOf(a.id));
  return (
    <div className="pointer-events-none sticky bottom-0 z-10 flex justify-center pt-3">
      <div className="pointer-events-auto flex items-center gap-3 rounded-full border border-visto-bd bg-visto-bg py-1 pl-4 pr-1 shadow-card anim-rise">
        <Hand size={16} className="text-visto" aria-hidden />
        <span className="t-small font-medium">
          1 OK pendiente · vence en <span className="money">{mmss(Math.max(0, left))}</span>
        </span>
        <Button compact variant="primary" onClick={onSee}>
          Ver
        </Button>
      </div>
    </div>
  );
}

export function ActivityScreen() {
  const { app, cut, cutFresh, intents, hidden, processing, revealing, hasRun, setPaused } = useStore();
  const { go } = useRouter();
  const reduced = useReducedMotion();
  const [detail, setDetail] = useState<Intent | null>(null);
  const [receipt, setReceipt] = useState<Intent | null>(null);
  const [txRef, setTxRef] = useState<string | null>(null);
  const [cardVisible, setCardVisible] = useState(true);
  const endRef = useRef<HTMLDivElement>(null);
  const lastTouch = useRef(0);
  const cardVisibleRef = useRef(true);
  cardVisibleRef.current = cardVisible;

  const plan = cut?.outcome === "planned" ? cut : null;

  const rows = useMemo<Row[]>(() => {
    const out: Row[] = [];
    const byId = new Map(intents.map((i) => [i.id, i]));
    // Un OK abierto de un corte anterior no puede quedar fuera de la vista.
    // Una orden tuya («Paga…») no es parte de ningún corte: queda en la lista con su desenlace, no solo mientras espera OK.
    for (const i of intents)
      if (i.cut_run_id !== plan?.id && (i.status === "pending_approval" || i.order)) out.push({ key: i.id, intent: i });
    if (plan) {
      const ordered = plan.intents.map((i) => byId.get(i.id) ?? i);
      const savingsIdx = ordered.findIndex((i) => i.kind === "savings_conversion");
      ordered.forEach((i, n) => {
        if (n === savingsIdx) out.push({ key: BUFFER_KEY, intent: null });
        out.push({ key: i.id, intent: i });
      });
      if (savingsIdx === -1 && ordered.length) out.push({ key: BUFFER_KEY, intent: null });
    }
    return out.filter((r) => !hidden.has(r.key));
  }, [intents, hidden, plan]);

  const shown = rows.flatMap((r) => (r.intent && !processing.has(r.key) ? [r.intent] : []));
  const bufferShown = rows.some((r) => r.key === BUFFER_KEY);
  const pending = rows.map((r) => r.intent).find((i): i is Intent => !!i && i.status === "pending_approval" && !!i.approval);
  const pendingId = pending?.approval?.id;

  /* ¿Sigue a la vista la tarjeta de OK? Si no, aparece el chip. */
  useEffect(() => {
    if (!pendingId) return;
    const el = document.getElementById(`approval-${pendingId}`);
    if (!el) return;
    const io = new IntersectionObserver(([e]) => setCardVisible(e.isIntersecting), {
      root: el.closest("[data-scroll]"),
      threshold: 0.25,
    });
    io.observe(el);
    return () => io.disconnect();
  }, [pendingId]);

  /* Mientras se reparte, la vista sigue a la fila nueva, salvo que la persona haya tocado el scroll. */
  useEffect(() => {
    const root = endRef.current?.closest("[data-scroll]");
    if (!root) return;
    const mark = () => (lastTouch.current = Date.now());
    const evs = ["wheel", "touchstart", "pointerdown", "keydown"] as const;
    evs.forEach((e) => root.addEventListener(e, mark, { passive: true }));
    return () => evs.forEach((e) => root.removeEventListener(e, mark));
  }, []);
  useEffect(() => {
    if (!revealing || Date.now() - lastTouch.current < 3500 || cardVisibleRef.current) return;
    endRef.current?.scrollIntoView({ behavior: reduced ? "auto" : "smooth", block: "end" });
  }, [rows.length, revealing, reduced]);
  /* La tarjeta de OK, al aparecer, se trae a la vista (sin animar al recargar). */
  useEffect(() => {
    if (!pendingId) return;
    document
      .getElementById(`approval-${pendingId}`)
      ?.scrollIntoView({ behavior: reduced || !revealing ? "auto" : "smooth", block: "nearest" });
    // Solo al aparecer la tarjeta.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [pendingId]);

  const empty = !cut && rows.length === 0;
  const done = hasRun && !revealing && app;
  const waiting = done ? app.pending_approvals : 0;
  const note = cut && cut.outcome !== "planned" ? cut : null;

  return (
    <Screen>
      <PageHeader title="Actividad" />
      <GuideStrip />

      {note && (
        <div className="mb-4">
          {note.outcome === "error" ? (
            <ErrorState title="No pude repartir lo cobrado." safe="No se movió nada de tu dinero." />
          ) : (
            <Notice
              icon={note.outcome === "paused" ? Pause : CircleAlert}
              tone={note.outcome === "paused" ? "neutral" : "visto"}
              role="status"
              action={
                note.outcome === "paused" ? (
                  <Button compact variant="primary" onClick={() => void setPaused(false)}>
                    Reanudar
                  </Button>
                ) : note.outcome === "no_mandate" ? (
                  <Button compact variant="primary" onClick={() => go("/plan/cuentame")}>
                    Firmar mi plan
                  </Button>
                ) : undefined
              }
            >
              {note.explanation}
            </Notice>
          )}
        </div>
      )}

      {empty && (
        <EmptyState
          icon={Inbox}
          title="Todavía no hubo ningún corte."
          text="Cuando llegue el próximo corte, Elo reparte lo cobrado y lo verás aquí."
          action={
            <Button variant="primary" onClick={() => go("/panel")}>
              Ir al Panel
            </Button>
          }
        />
      )}

      {plan && <CutHeader cut={plan} fresh={cutFresh} shown={shown} bufferShown={bufferShown} onCollection={(c) => setTxRef(c.belo_ref ?? null)} />}

      <VaultMoveCard />

      <BagHistory />

      <div aria-live="polite" className="space-y-3">
        {rows.map((r) => {
          if (!r.intent) return <BufferRow key={r.key} buffer={plan!.buffer_reserved} />;
          const i = r.intent;
          if (i.status === "pending_approval" && i.approval && !processing.has(r.key)) return <ApprovalCard key={r.key} intent={i} />;
          return (
            <MovementRow
              key={r.key}
              intent={i}
              processing={processing.has(r.key)}
              onDetail={() => setDetail(i)}
              onReceipt={() => setReceipt(i)}
            />
          );
        })}
      </div>

      {done && (
        <p className="mt-4 rounded-lg bg-surface-2 p-4 t-small anim-fade">
          {waiting > 0 ? (
            <>
              Listo. {waiting === 1 ? "Falta 1 OK" : `Faltan ${waiting} OK`} ({app.balances.reserved.display}{" "}
              reservados). En tu cuenta queda tu reserva ({app.balances.buffer.display})
              {app.balances.free ? ` y ${app.balances.free.display} libres.` : "."}
            </>
          ) : (
            <>
              Listo. Todo en orden. En tu cuenta queda tu reserva ({app.balances.buffer.display})
              {app.balances.free ? ` y ${app.balances.free.display} libres.` : "."}
            </>
          )}
        </p>
      )}

      <div ref={endRef} aria-hidden />

      {pending?.approval && !cardVisible && (
        <PendingChip
          intent={pending}
          onSee={() =>
            document
              .getElementById(`approval-${pending.approval!.id}`)
              ?.scrollIntoView({ behavior: reduced ? "auto" : "smooth", block: "center" })
          }
        />
      )}

      <DetailSheet intent={detail} onClose={() => setDetail(null)} />
      <ReceiptSheet intent={receipt} onClose={() => setReceipt(null)} />
      <BeloTxSheet txRef={txRef} onClose={() => setTxRef(null)} />
    </Screen>
  );
}
