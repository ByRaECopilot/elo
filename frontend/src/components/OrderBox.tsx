import { Hand, Mic, Send, Square, TriangleAlert } from "lucide-react";
import { LISTENING_TEXT } from "../lib/dictation";
import { MAX_ORDER_CHARS, ORDER_PLACEHOLDER, canSendOrder, liveIntent, orderTone } from "../lib/orders";
import { useCapabilities } from "../lib/useCapabilities";
import { useRouter } from "../router";
import { ApprovalCard } from "../screens/activity/ApprovalCard";
import { useDictation } from "../screens/tell/useDictation";
import { useStore } from "../store/AppStore";
import { Button } from "./Button";
import { Notice } from "./feedback";

const card = "rounded-lg border border-border bg-surface p-4 shadow-card md:p-5";

/**
 * «Pídele algo a Elo»: una orden puntual, escrita o dictada («Paga 200 dólares a mi cuenta del BCP»). Elo la lee, arma el pago
 * y pide tu OK en la tarjeta de siempre; aquí nunca se envía nada. Una cuenta que no registraste no se usa: se te lleva a
 * registrarla con su palabra secreta.
 */
export function OrderBox() {
  const { orderDraft, setOrderDraft, ordering, orderReply, placeOrder, dismissOrder, intents } = useStore();
  const { can } = useCapabilities();
  const { go } = useRouter();
  const dictation = useDictation({ max: MAX_ORDER_CHARS, onText: setOrderDraft });
  const listening = dictation.listening;
  const live = liveIntent(orderReply, intents);
  const open = live?.status === "pending_approval" && live.approval !== null;
  const tone = orderReply ? orderTone(orderReply.kind) : null;

  return (
    <section aria-label="Pídele algo a Elo" className={card}>
      <h2 className="t-h3 flex items-center gap-2">
        <Send size={20} aria-hidden className="text-muted" /> Pídele algo a Elo
      </h2>
      <p className="mt-1 t-small text-muted">
        Dile qué pagar, escribiendo o con tu voz. Elo arma el pago y te pide el OK; sin tu OK, no sale nada.
      </p>
      <label htmlFor="order-text" className="sr-only">
        Tu orden para Elo
      </label>
      <textarea
        id="order-text"
        rows={2}
        value={orderDraft}
        readOnly={ordering || listening}
        maxLength={MAX_ORDER_CHARS}
        placeholder={ORDER_PLACEHOLDER}
        onChange={(e) => setOrderDraft(e.target.value)}
        className="mt-3 w-full resize-none rounded-md border border-border-strong bg-surface p-3 t-body placeholder:text-faint read-only:bg-surface-2"
      />
      <div className="mt-2 flex flex-wrap gap-2">
        <Button
          compact
          variant={listening ? "primary" : "secondary"}
          icon={listening ? <Square size={16} aria-hidden /> : <Mic size={16} aria-hidden />}
          aria-label={listening ? "Detener el dictado" : "Dictar mi orden con el micrófono"}
          aria-expanded={dictation.supported ? undefined : dictation.help !== null}
          disabled={ordering}
          onClick={() => dictation.toggle(orderDraft)}
        >
          {listening ? "Detener" : "Dictar"}
        </Button>
        <Button
          compact
          variant="primary"
          icon={<Send size={16} aria-hidden />}
          loading={ordering}
          loadingText="Leyendo…"
          disabled={!canSendOrder(orderDraft, ordering) || listening}
          onClick={() => void placeOrder(orderDraft.trim())}
        >
          Pedir
        </Button>
      </div>
      <div role="status" aria-live="polite" className="mt-2 t-small text-muted empty:hidden">
        {listening ? LISTENING_TEXT : (dictation.notice ?? dictation.help)}
      </div>
      {dictation.error && (
        <p role="alert" className="mt-2 t-small font-medium text-bloq">
          {dictation.error}
        </p>
      )}
      {!can("transfer") && (
        <p className="mt-2 t-caption text-muted">Elo propone; todavía no mueve dinero en tu belo.</p>
      )}

      {orderReply && (
        <div className="mt-4 space-y-3" aria-live="polite">
          {open && live ? (
            <ApprovalCard intent={live} />
          ) : (
            <Notice
              icon={tone === "ok" ? Hand : TriangleAlert}
              tone={tone === "stop" ? "bloq" : tone === "ask" ? "neutral" : "visto"}
              role="status"
              action={
                orderReply.register ? (
                  <Button compact variant="primary" onClick={() => go("/plan/cuentame")}>
                    Registrar la cuenta
                  </Button>
                ) : undefined
              }
            >
              {orderReply.kind !== "asked" && live && orderReply.intent
                ? live.explanation.text
                : orderReply.message}
            </Notice>
          )}
          <Button variant="ghost" compact onClick={dismissOrder}>
            Cerrar
          </Button>
        </div>
      )}
    </section>
  );
}
