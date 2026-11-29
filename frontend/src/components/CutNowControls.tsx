import { Send } from "lucide-react";
import { useCallback, useEffect, useState } from "react";
import { api, ApiError } from "../api";
import type { AssistantView } from "../api/types";
import { useAuth } from "../auth/AuthContext";
import { MONEY_HINT, MONEY_WARNING, acceptMatches } from "../lib/acceptText";
import { NOTHING_TO_SPLIT, cutNowMessage } from "../lib/cutNow";
import { isShort, previewRows } from "../lib/cutPreview";
import { useStore } from "../store/AppStore";
import { Button } from "./Button";
import { Sheet } from "./Sheet";
import { useToast } from "./Toast";

const GRID = "grid grid-cols-[minmax(0,1fr)_6.25rem_6.25rem] items-baseline gap-x-2";

/** El aviso en rojo y el campo donde se escribe la aceptación; el servidor la verifica de nuevo. */
function AcceptField({ expected, value, onChange, error }: { expected: string | null | undefined; value: string; onChange: (v: string) => void; error: string | null }) {
  return (
    <div className="mt-3">
      <p role="alert" className="t-body font-bold text-bloq">
        {MONEY_WARNING}
      </p>
      <p className="mt-1 t-small">{MONEY_HINT}</p>
      <label htmlFor="accept-text" className="mt-3 block t-small font-medium">
        Para continuar escribe: <span className="font-semibold">{expected ?? "…"}</span>
      </label>
      <input
        id="accept-text"
        value={value}
        onChange={(e) => onChange(e.target.value)}
        autoComplete="off"
        autoCapitalize="off"
        spellCheck={false}
        aria-invalid={error ? true : undefined}
        className="mt-1 h-11 w-full rounded-md border border-border-strong bg-surface px-3 t-small"
      />
      {error && (
        <p role="alert" className="mt-1 t-small text-bloq">
          {error}
        </p>
      )}
    </div>
  );
}

function errorText(e: unknown): string {
  return e instanceof ApiError ? e.message : "No pude completarlo ahora. No moví nada; inténtalo en un momento.";
}

/** «Asistente activo» y «Repartir ahora» dentro de la tarjeta «¿Cuándo reparto?» del plan firmado. Solo cuentas reales. */
export function CutNowControls() {
  const { kind } = useAuth();
  const { period, mandate, refreshAll } = useStore();
  const toast = useToast();
  const [assistant, setAssistant] = useState<AssistantView | null>(null);
  const [cutOpen, setCutOpen] = useState(false);
  const [asstOpen, setAsstOpen] = useState(false);
  const [typed, setTyped] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const loadAssistant = useCallback(async () => {
    try {
      setAssistant(await api.getAssistant());
    } catch {
      setAssistant(null);
    }
  }, []);
  useEffect(() => {
    if (kind === "owner") void loadAssistant();
  }, [kind, loadAssistant]);

  if (kind !== "owner") return null;

  const preview = period?.preview ?? null;
  const assisted = preview?.assisted === true;
  const closeCut = () => {
    if (busy) return;
    setCutOpen(false);
    setTyped("");
    setError(null);
  };
  const closeAsst = () => {
    if (busy) return;
    setAsstOpen(false);
    setTyped("");
    setError(null);
  };

  async function runNow() {
    setBusy(true);
    setError(null);
    try {
      const r = await api.runCutNow(assisted ? typed : null);
      setCutOpen(false);
      setTyped("");
      toast(cutNowMessage(r));
      await refreshAll();
    } catch (e) {
      setError(errorText(e));
      await refreshAll();
    } finally {
      setBusy(false);
    }
  }

  async function switchAssistant(active: boolean, text?: string) {
    setBusy(true);
    setError(null);
    try {
      setAssistant(await api.setAssistant(active, text));
      setAsstOpen(false);
      setTyped("");
      toast(active ? "Asistente activo: los cortes mueven dinero real." : "Asistente apagado: los cortes solo proponen.");
      await refreshAll();
    } catch (e) {
      setError(errorText(e));
    } finally {
      setBusy(false);
    }
  }

  const rows = preview ? previewRows(preview, mandate?.mandate?.rules.priority_order) : [];
  const canRun = preview !== null && (!assisted || acceptMatches(typed, preview.accept_text));

  return (
    <div className="mt-4 border-t border-border pt-3">
      <div className="flex items-center justify-between gap-3">
        <span id="assistant-label" className="t-small font-semibold">
          Asistente activo
        </span>
        <button
          type="button"
          role="switch"
          aria-checked={assistant?.active === true}
          aria-labelledby="assistant-label"
          disabled={busy || assistant === null || (!assistant.active && !assistant.available)}
          onClick={() => (assistant?.active ? void switchAssistant(false) : setAsstOpen(true))}
          className={`inline-flex min-h-11 min-w-14 items-center rounded-full border px-1 transition-colors disabled:opacity-45 ${
            assistant?.active ? "justify-end border-primary bg-primary" : "justify-start border-border-strong bg-surface"
          }`}
        >
          <span aria-hidden className="h-8 w-8 rounded-full bg-white shadow-card" />
          <span className="sr-only">{assistant?.active ? "Encendido" : "Apagado"}</span>
        </button>
      </div>
      {assistant !== null && !assistant.available && !assistant.active && (
        <p className="mt-1 t-caption text-muted">Las transferencias no están habilitadas para tu cuenta.</p>
      )}

      <Button className="mt-3" full icon={<Send size={18} aria-hidden />} onClick={() => setCutOpen(true)}>
        Repartir ahora
      </Button>

      <Sheet
        open={cutOpen}
        onClose={closeCut}
        title="¿Repartir ahora?"
        footer={
          <>
            <Button data-autofocus className="flex-1" onClick={closeCut}>
              Cancelar
            </Button>
            <Button variant="primary" className="flex-1" disabled={!canRun} loading={busy} loadingText="Repartiendo…" onClick={() => void runNow()}>
              Confirmar
            </Button>
          </>
        }
      >
        <p className="t-body text-muted">Elo hará los pagos de tu plan con lo cobrado hasta ahora. Lo que supere tu tope espera tu OK.</p>
        {preview ? (
          <div className="mt-3">
            <div className={`${GRID} t-caption text-muted`} aria-hidden="true">
              <span />
              <span className="text-right">Requerido</span>
              <span className="text-right">Proyectado</span>
            </div>
            <ul className="divide-y divide-border">
              {rows.map((r) => (
                <li key={r.key} className={`${GRID} py-2 t-small`}>
                  <span className="min-w-0">{r.label}</span>
                  <span className="money text-right">
                    <span className="sr-only">Requerido: </span>
                    {r.required.display}
                  </span>
                  <span className={`money text-right font-semibold ${isShort(r.required, r.projected) ? "text-visto" : ""}`}>
                    <span className="sr-only">Proyectado: </span>
                    {r.projected.display}
                  </span>
                </li>
              ))}
            </ul>
          </div>
        ) : (
          <p className="mt-3 t-small text-muted">{NOTHING_TO_SPLIT}</p>
        )}
        {assisted && <AcceptField expected={preview?.accept_text} value={typed} onChange={setTyped} error={error} />}
        {!assisted && error && (
          <p role="alert" className="mt-3 t-small text-bloq">
            {error}
          </p>
        )}
      </Sheet>

      <Sheet
        open={asstOpen}
        onClose={closeAsst}
        title="¿Activar el asistente?"
        footer={
          <>
            <Button data-autofocus className="flex-1" onClick={closeAsst}>
              Cancelar
            </Button>
            <Button
              variant="primary"
              className="flex-1"
              disabled={!acceptMatches(typed, assistant?.accept_text)}
              loading={busy}
              loadingText="Activando…"
              onClick={() => void switchAssistant(true, typed)}
            >
              Confirmar
            </Button>
          </>
        }
      >
        <p className="t-body text-muted">Con el asistente activo, cada corte de tu plan hará los pagos por ti. Lo que supere tu tope espera tu OK.</p>
        <AcceptField expected={assistant?.accept_text} value={typed} onChange={setTyped} error={error} />
      </Sheet>
    </div>
  );
}
