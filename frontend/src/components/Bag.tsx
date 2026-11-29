import { ArrowRight, Moon, Pause, Play, ShieldAlert } from "lucide-react";
import { useEffect, useState } from "react";
import type { BagProfile, BagRun, BagView } from "../api/types";
import { usdToMinor, whenText } from "../lib/bag";
import { useCapabilities } from "../lib/useCapabilities";
import { useStore } from "../store/AppStore";
import { Button } from "./Button";
import { useRouter } from "../router";

/* «Bolsa para Elo»: el monto, el perfil y la frecuencia con que Elo mueve de noche entre tus alcancías, y lo que hizo.
   Elo propone o simula: en una cuenta con belo nada se mueve sin tu código en belo. */

const card = "rounded-lg border border-border bg-surface p-4 shadow-card md:p-5";
const PROFILE_LABEL: Record<BagProfile, string> = { conservative: "Conservador", moderate: "Moderado", aggressive: "Arriesgado" };

function modeChip(run: BagRun): { label: string; tone: string } {
  if (run.mode === "executed") return { label: "Simulado en la demo", tone: "border-auto-bd bg-auto-bg text-auto" };
  if (run.mode === "proposed") return { label: run.status ?? "Esperando tu código en belo", tone: "border-visto-bd bg-visto-bg text-visto" };
  return { label: run.mode === "none" ? "Sin cambios" : "Sin datos", tone: "border-border-strong bg-surface-2 text-muted" };
}

function vaultText(v: { name: string; currency: string | null; rate_pct: string | null }) {
  const rate = v.rate_pct ? `${v.rate_pct.replace(".", ",")} %` : null;
  return `«${v.name}»${v.currency || rate ? ` (${[v.currency, rate].filter(Boolean).join(", ")})` : ""}`;
}

/** Una noche de Elo: lo que hizo (o no), con su explicación completa. */
export function BagRunView({ run, risk }: { run: BagRun; risk: string }) {
  const chip = modeChip(run);
  const moved = run.mode === "executed" || run.mode === "proposed";
  return (
    <div>
      <span className={`inline-flex h-6 items-center rounded-full border px-2 t-caption font-semibold ${chip.tone}`}>{chip.label}</span>
      {moved && run.amount && run.from && run.to && (
        <p className="mt-2 flex flex-wrap items-center gap-x-2 t-body font-semibold">
          <span className="money">{run.amount.display}</span>
          <span className="font-normal text-muted">{vaultText(run.from)}</span>
          <ArrowRight size={16} aria-hidden className="text-muted" />
          <span>{vaultText(run.to)}</span>
        </p>
      )}
      <p className="mt-2 t-small text-text">{run.text}</p>
      {moved && !run.text.includes(risk) && <p className="mt-1 t-caption text-muted">{risk}</p>}
    </div>
  );
}

/** Panel: lo que hizo Elo esta noche. Solo aparece cuando hay una bolsa fijada. */
export function BagCard() {
  const { bag, setBagPaused } = useStore();
  const { can } = useCapabilities();
  if (!bag || !bag.configured || !bag.bag || !can("read_vaults") || !can("read_vault_yields")) return null;
  const last = bag.last;
  const stopped = bag.paused || bag.agent_paused || bag.global_kill_switch;
  const stoppedBy = bag.global_kill_switch
    ? "El operador detuvo todos los movimientos."
    : bag.agent_paused
      ? "Tu asistente está en pausa."
      : "Pausaste la bolsa.";
  return (
    <section aria-label="Lo que hizo Elo esta noche" className={`${card} anim-rise`}>
      <h2 className="t-h3 flex items-center gap-2">
        <Moon size={20} aria-hidden className="text-muted" /> Lo que hizo Elo esta noche
      </h2>
      <p className="mt-1 t-caption text-muted">
        Bolsa de {bag.bag.amount.display} · perfil {PROFILE_LABEL[bag.bag.profile].toLowerCase()}
        {bag.location ? ` · hoy en «${bag.location}»` : ""}
      </p>
      <div className="mt-3">
        {last ? (
          <BagRunView run={last} risk={bag.risk_line} />
        ) : (
          <p className="t-small text-muted">
            Todavía no hubo una noche. Elo revisa tus alcancías a las {bag.bag.run_at}, hora de {bag.timezone.split("/").pop()?.replace("_", " ")}.
          </p>
        )}
      </div>
      {stopped ? (
        <p role="status" className="mt-3 flex items-start gap-2 t-small font-medium text-visto">
          <ShieldAlert size={16} className="mt-0.5 shrink-0" aria-hidden /> {stoppedBy} Elo no toca la bolsa hasta que se reanude.
        </p>
      ) : (
        bag.next_run && <p className="mt-3 t-caption text-muted">Próxima revisión: {whenText(bag.next_run, bag.timezone)}.</p>
      )}
      <Button
        compact
        className="mt-3"
        icon={bag.paused ? <Play size={16} aria-hidden /> : <Pause size={16} aria-hidden />}
        onClick={() => void setBagPaused(!bag.paused)}
      >
        {bag.paused ? "Reanudar la bolsa" : "Pausar la bolsa"}
      </Button>
    </section>
  );
}

/** Actividad: cada noche de Elo, de la más nueva a la más vieja (las que movieron o propusieron y las sin cambios). */
export function BagHistory() {
  const { bag } = useStore();
  if (!bag || !bag.configured || bag.runs.length === 0) return null;
  return (
    <section aria-label="Las noches de Elo" className="mb-4 space-y-3">
      <h2 className="t-h3 flex items-center gap-2">
        <Moon size={20} aria-hidden className="text-muted" /> Elo de noche
      </h2>
      {bag.runs.map((r) => (
        <article key={r.id} className={card}>
          <p className="mb-2 t-caption font-semibold text-muted">Noche del {r.night.split("-").reverse().slice(0, 2).join("/")}</p>
          <BagRunView run={r} risk={bag.risk_line} />
        </article>
      ))}
    </section>
  );
}

/** Plan: fija la bolsa (monto, perfil, frecuencia). Guardarla firma una versión nueva del plan. */
export function BagPlanSection() {
  const { bag } = useStore();
  const { can } = useCapabilities();
  if (!bag || !bag.has_plan) return null;
  if (!can("read_vaults") || !can("read_vault_yields")) {
    return (
      <section aria-label="Bolsa para Elo" className={`mt-5 ${card}`}>
        <h2 className="t-h3 flex items-center gap-2">
          <Moon size={20} aria-hidden className="text-muted" /> Bolsa para Elo
        </h2>
        <p className="mt-1 t-small text-muted">
          Para que Elo cuide una bolsa de noche necesita leer tus alcancías y sus tasas en belo. Conecta belo con ese permiso y la
          fijas aquí.
        </p>
      </section>
    );
  }
  // La clave reinicia el formulario cuando lo guardado cambia (otra pestaña, otro dispositivo, o tras guardar).
  return <BagForm key={JSON.stringify(bag.bag)} bag={bag} />;
}

function BagForm({ bag }: { bag: BagView }) {
  const { saveBag, setBagPaused, app } = useStore();
  const { can } = useCapabilities();
  const saved = bag.bag;
  const [amount, setAmount] = useState(saved ? String(saved.amount_minor / 100) : "100");
  const [profile, setProfile] = useState<BagProfile>(saved?.profile ?? "moderate");
  const [frequency, setFrequency] = useState<"daily" | "weekly">(saved?.frequency ?? "daily");
  const [runAt, setRunAt] = useState(saved?.run_at ?? "03:00");
  const [vault, setVault] = useState(saved?.start_vault ?? "");
  const [working, setWorking] = useState(false);
  const [msg, setMsg] = useState<{ ok: boolean; text: string } | null>(null);

  const minor = usdToMinor(amount);
  const dirty =
    !saved ||
    minor !== saved.amount_minor ||
    profile !== saved.profile ||
    frequency !== saved.frequency ||
    runAt !== saved.run_at ||
    (vault.trim() || null) !== saved.start_vault;
  // cambios de la persona sin guardar: con la bolsa activa, cualquier diferencia; sin activar, solo si tocó algo
  const edited = saved
    ? dirty
    : amount !== "100" || profile !== "moderate" || frequency !== "daily" || runAt !== "03:00" || vault.trim() !== "";
  const { setDirty } = useRouter();
  useEffect(() => {
    setDirty(edited, "bag");
    return () => setDirty(false, "bag");
  }, [edited, setDirty]);
  const proposes = !can("move_between_vaults");
  const goal = app?.balances.goal.name;

  const status = bagStatus(bag, Boolean(saved));

  // Guardar y activar son dos gestos: guardar deja la bolsa lista pero en pausa (la primera vez); activar la pone a correr.
  async function save(): Promise<boolean> {
    if (minor === null) return false;
    setWorking(true);
    setMsg(null);
    const first = !saved;
    let ok = await saveBag({ amount_minor: minor, profile, frequency, run_at: runAt, start_vault: vault.trim() || null });
    if (ok && first) ok = await setBagPaused(true).then(() => true, () => false);
    setMsg(
      ok
        ? { ok: true, text: first ? "Bolsa guardada. Actívala cuando quieras que Elo empiece." : "Cambios guardados." }
        : { ok: false, text: "No pude guardar la bolsa. Tu plan sigue igual y no se movió nada." },
    );
    setWorking(false);
    return ok;
  }

  async function activate() {
    if (dirty && !(await save())) return;
    setWorking(true);
    const ok = await setBagPaused(false).then(() => true, () => false);
    setMsg(ok ? { ok: true, text: "Bolsa activada. Elo la revisa desde esta noche." } : { ok: false, text: "No pude activar la bolsa." });
    setWorking(false);
  }

  async function pause() {
    setWorking(true);
    const ok = await setBagPaused(true).then(() => true, () => false);
    setMsg(ok ? { ok: true, text: "Bolsa desactivada. Elo no la revisa hasta que la actives." } : { ok: false, text: "No pude desactivar la bolsa." });
    setWorking(false);
  }

  return (
    <section aria-label="Bolsa para Elo" className={`mt-5 ${card}`}>
      <div className="flex flex-wrap items-center justify-between gap-2">
        <h2 className="t-h3 flex items-center gap-2">
          <Moon size={20} aria-hidden className="text-muted" /> Bolsa para Elo
        </h2>
        <span role="status" className={`inline-flex items-center rounded-full border px-2.5 py-0.5 t-caption font-semibold ${status.tone}`}>
          {status.label}
        </span>
      </div>
      {status.next && <p className="mt-1 t-caption text-muted">{status.next}</p>}
      <p className="mt-1 t-small text-muted">
        Un monto que ya tienes en tus alcancías (ahorro o libre) para que Elo lo ponga donde más rinda mientras duermes. Nunca sale de
        tu reserva ni de tus pagos, mueve como máximo una vez al día y nunca más que este monto.
        {proposes ? " Con tu belo, Elo te lo propone y tú lo apruebas en la app de belo." : ""}
      </p>

      <label htmlFor="bag-amount" className="mt-4 block t-small font-semibold">
        Monto de la bolsa (USD)
      </label>
      <input
        id="bag-amount"
        inputMode="decimal"
        value={amount}
        onChange={(e) => setAmount(e.target.value.replace(/[^\d.,]/g, "").slice(0, 12))}
        aria-invalid={minor === null}
        className="mt-1 min-h-12 w-full rounded-md border border-border-strong bg-surface px-3 t-body money"
      />
      {minor === null && <p className="mt-1 t-caption font-medium text-bloq">Escribe un monto de USD 1 o más.</p>}

      <div role="radiogroup" aria-label="Perfil de riesgo" className="mt-4 space-y-2">
        <p className="t-small font-semibold">Perfil</p>
        {bag.profiles.map((p) => (
          <button
            key={p.key}
            type="button"
            role="radio"
            aria-checked={profile === p.key}
            onClick={() => setProfile(p.key)}
            className={`w-full rounded-md border p-3 text-left transition-colors duration-[var(--dur-fast)] ${
              profile === p.key ? "border-primary bg-primary-soft" : "border-border bg-surface hover:bg-surface-2"
            }`}
          >
            <span className="t-small block font-semibold">{p.title}</span>
            <span className="t-caption block text-muted">{p.summary}</span>
          </button>
        ))}
      </div>

      <div role="radiogroup" aria-label="Frecuencia" className="mt-4 grid grid-cols-2 gap-1 rounded-md bg-surface-2 p-1">
        {(["daily", "weekly"] as const).map((f) => (
          <button
            key={f}
            type="button"
            role="radio"
            aria-checked={frequency === f}
            onClick={() => setFrequency(f)}
            className={`min-h-11 rounded-sm px-3 t-small font-semibold transition-colors duration-[var(--dur-fast)] ${
              frequency === f ? "bg-surface text-primary shadow-card" : "text-muted hover:text-text"
            }`}
          >
            {f === "daily" ? "Cada noche" : "Una vez por semana (lunes)"}
          </button>
        ))}
      </div>

      <div className="mt-4 grid grid-cols-2 gap-3">
        <div>
          <label htmlFor="bag-time" className="block t-small font-semibold">
            Hora (tu zona)
          </label>
          <input
            id="bag-time"
            type="time"
            value={runAt}
            onChange={(e) => setRunAt(e.target.value)}
            className="mt-1 min-h-12 w-full rounded-md border border-border-strong bg-surface px-3 t-body money"
          />
        </div>
        <div>
          <label htmlFor="bag-vault" className="block t-small font-semibold">
            Alcancía de hoy (opcional)
          </label>
          <input
            id="bag-vault"
            value={vault}
            maxLength={80}
            placeholder={goal ?? "La de tu meta"}
            onChange={(e) => setVault(e.target.value)}
            className="mt-1 min-h-12 w-full rounded-md border border-border-strong bg-surface px-3 t-body"
          />
        </div>
      </div>

      <p className="mt-3 flex items-start gap-2 t-caption text-muted">
        <ShieldAlert size={14} className="mt-0.5 shrink-0" aria-hidden /> {bag.risk_line} Las tasas son estimadas y variables: nada está garantizado.
      </p>
      {msg && (
        <p role={msg.ok ? "status" : "alert"} className={`mt-3 t-small font-medium ${msg.ok ? "text-auto" : "text-bloq"}`}>
          {msg.text}
        </p>
      )}

      <div className="mt-4 flex flex-wrap gap-2">
        <Button compact disabled={minor === null || !dirty || working} onClick={() => void save()}>
          Guardar
        </Button>
        {!saved || bag.paused ? (
          <Button variant="primary" compact icon={<Play size={16} aria-hidden />} disabled={minor === null || working} onClick={() => void activate()}>
            Activar
          </Button>
        ) : (
          <Button compact icon={<Pause size={16} aria-hidden />} disabled={working} onClick={() => void pause()}>
            Desactivar
          </Button>
        )}
      </div>
    </section>
  );
}

/** Estado de la bolsa en una etiqueta: sin activar, en pausa (por ti, por Elo o por el freno general) o activa con su próxima revisión. */
export function bagStatus(bag: BagView, saved: boolean): { label: string; tone: string; next: string | null } {
  if (!saved) return { label: "Sin activar", tone: "border-border bg-surface-2 text-muted", next: null };
  if (bag.paused || bag.agent_paused || bag.global_kill_switch)
    return { label: "Inactiva", tone: "border-visto-bd bg-visto-bg text-visto", next: "Guardada. No revisa tus alcancías hasta que toques Activar." };
  const at = bag.next_run ? new Date(bag.next_run) : null;
  const next =
    at && !Number.isNaN(at.getTime())
      ? `Próxima revisión: ${at.toLocaleString("es", { weekday: "short", day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" })}`
      : null;
  return { label: "Activa", tone: "border-auto-bd bg-auto-bg text-auto", next };
}

/** Para pruebas y el guion de la demo: ¿hay algo fijado? */
export const hasBag = (bag: BagView | null): boolean => Boolean(bag?.configured);
