import { CircleCheck, Mail, PiggyBank } from "lucide-react";
import { useCallback, useEffect, useRef, useState } from "react";
import { api, ApiError } from "../api";
import type { VaultMove, VaultMovesOverview, VaultOption, VaultSource } from "../api/types";
import { useAuth } from "../auth/AuthContext";
import { Button } from "./Button";
import { Skeleton } from "./feedback";
import { StatusBadge, type BadgeStatus } from "./StatusBadge";
import { useCapabilities } from "../lib/useCapabilities";
import { useToast } from "./Toast";

/** Centavos -> «1,00». Los montos de este camino son enteros del servidor: aquí solo se les pone la coma. */
const money = (minor: number, currency: string) =>
  `${(minor / 100).toLocaleString("es", { minimumFractionDigits: 2, maximumFractionDigits: 2 })} ${currency}`;

const FINAL = new Set(["expired", "rejected", "blocked", "reconciled", "failed", "mismatch"]);
const POLL_MS = 5000;
const CODE_RE = /^[0-9]{4,10}$/;

type Badge = { status: BadgeStatus | null; text: string };

/** Los cuatro estados que ve la persona: pendiente, confirmado, fallido y «en revisión» (belo no confirmó ni rechazó). */
function badgeOf(m: VaultMove): Badge {
  switch (m.status) {
    case "proposed":
      return { status: null, text: "" };
    case "approved":
    case "submitting":
    case "awaiting_code":
    case "settling":
      return { status: "pendiente", text: "Pendiente" };
    case "succeeded":
    case "reconciled":
      return { status: "hecho", text: "Confirmado" };
    case "unknown":
    case "mismatch":
      return { status: "en-revision", text: "En revisión" };
    default:
      return { status: "no-enviado", text: "Fallido" };
  }
}

function hhmm(iso: string | null): string {
  if (!iso) return "";
  const d = new Date(iso);
  return Number.isNaN(d.getTime()) ? "" : d.toLocaleTimeString("es", { hour: "2-digit", minute: "2-digit", hour12: false });
}

const BLOCK_TEXT: Record<string, string> = {
  GLOBAL_KILL_SWITCH: "El interruptor general está activo.",
  PAUSED: "Tu espacio está en pausa.",
  VAULT_MOVES_PAUSED: "Los movimientos reales están en pausa hasta revisar una discrepancia.",
  BALANCE_UNKNOWN: "No pude leer tu saldo real de belo.",
  INSUFFICIENT_BALANCE: "Tu saldo no alcanza.",
  PROPOSAL_CHANGED: "La propuesta cambió. Pide una nueva.",
  VAULT_NOT_FOUND_NOW: "No encuentro tu alcancía en belo.",
  VAULT_CURRENCY_NOT_SUPPORTED: "Solo muevo a alcancías en USDT o USDC.",
  OVER_DAILY_CAP: "Superaría el tope de 24 horas.",
  OVER_MONTHLY_CAP: "Superaría el tope del mes.",
  OVER_PER_MOVE_CAP: "Superaría el tope por movimiento.",
  OVER_FIRST_TIME_CAP: "Superaría el monto de la primera vez.",
  MOVE_IN_FLIGHT: "Hay otro movimiento sin confirmar.",
  WRITE_LINK_MISSING: "Falta reconectar belo para mover dinero.",
};

/** Una línea que dice, siempre, que el monto es el MENOR entre el ahorro y el tope. */
function AmountExplainer({ source, amount, currency, label }: { source: number; amount: number; currency: string; label: string }) {
  return (
    <p className="mt-2 t-small">
      Tu corte apartó <span className="money font-semibold">USD {(source / 100).toLocaleString("es", { minimumFractionDigits: 2 })}</span>{" "}
      de ahorro. Muevo el <strong>menor entre ese ahorro y el tope vigente</strong>: esta vez{" "}
      <span className="money font-semibold">{money(amount, currency)}</span> reales de tu belo a tu alcancía «{label}».
    </p>
  );
}

function CodeForm({ move, onDone }: { move: VaultMove; onDone: (m: VaultMove) => void }) {
  const toast = useToast();
  const [code, setCode] = useState("");
  const [working, setWorking] = useState(false);
  const valid = CODE_RE.test(code);

  async function send() {
    if (!valid || working) return;
    setWorking(true);
    try {
      const m = await api.vaultMoveCode(move.id, code);
      setCode("");
      if (m.status === "awaiting_code") toast("Ese código no sirvió. Revisa tu correo e inténtalo de nuevo.");
      onDone(m);
    } catch (e) {
      toast(e instanceof ApiError ? e.message : "No pude enviar el código ahora.");
    } finally {
      setCode("");
      setWorking(false);
    }
  }

  return (
    <form
      className="mt-3"
      onSubmit={(e) => {
        e.preventDefault();
        void send();
      }}
    >
      <p className="flex items-start gap-2 t-small">
        <Mail size={16} className="mt-0.5 shrink-0" aria-hidden />
        <span>
          belo te mandó un código a tu correo. Escríbelo aquí
          {move.code_window_ends_at ? ` antes de las ${hhmm(move.code_window_ends_at)}` : ""}. No lo guardo.
        </span>
      </p>
      <label className="mt-3 block t-small font-semibold" htmlFor="vault-code">
        Código del correo
      </label>
      <input
        id="vault-code"
        value={code}
        onChange={(e) => setCode(e.target.value.replace(/\D/g, "").slice(0, 10))}
        inputMode="numeric"
        autoComplete="one-time-code"
        maxLength={10}
        className="mt-1 min-h-12 w-full rounded-md border border-border-strong bg-surface px-3 t-body money"
        aria-describedby="vault-code-help"
      />
      <p id="vault-code-help" className="mt-1 t-caption text-muted">
        De 4 a 10 dígitos. Te quedan {move.code_attempts_left} {move.code_attempts_left === 1 ? "intento" : "intentos"}.
      </p>
      <Button type="submit" variant="primary" className="mt-3" disabled={!valid} loading={working} loadingText="Enviando…">
        Enviar código
      </Button>
    </form>
  );
}

function MoveBlock({ move, onChange }: { move: VaultMove; onChange: (m: VaultMove) => void }) {
  const toast = useToast();
  const [working, setWorking] = useState<null | "approve" | "reject">(null);
  const badge = badgeOf(move);
  const amount = money(move.amount_minor, move.currency);

  async function decide(decision: "approve" | "reject") {
    if (working) return;
    setWorking(decision);
    try {
      onChange(await api.vaultMoveDecide(move.id, decision, move.proposal_sha256));
    } catch (e) {
      toast(e instanceof ApiError ? e.message : "No pude seguir ahora. No se movió nada de tu dinero.");
      if (e instanceof ApiError) void api.vaultMove(move.id).then(onChange, () => {});
    } finally {
      setWorking(null);
    }
  }

  return (
    <div className="mt-3 rounded-md border border-border bg-surface-2 p-3">
      <div className="flex items-start justify-between gap-3">
        <h3 className="t-body font-semibold">
          Mover <span className="money">{amount}</span> a tu alcancía
        </h3>
        {badge.status && <StatusBadge status={badge.status} />}
      </div>
      <AmountExplainer source={move.source_amount_minor} amount={move.amount_minor} currency={move.currency} label={move.vault_label} />
      {move.first_time && <p className="mt-1 t-caption text-muted">Es la primera vez: el monto es el mínimo para probar el camino.</p>}

      {move.status === "proposed" && (
        <>
          <p className="mt-3 t-small text-muted">Dos firmas: tu aprobación aquí y el código que belo te manda por correo.</p>
          <div className="mt-3 flex gap-3">
            <Button className="flex-1" disabled={!!working} loading={working === "reject"} onClick={() => void decide("reject")}>
              No mover
            </Button>
            <Button variant="primary" className="flex-1" disabled={!!working} loading={working === "approve"} loadingText="Comprobando…" onClick={() => void decide("approve")}>
              Aprobar
            </Button>
          </div>
        </>
      )}

      {move.status === "awaiting_code" && move.second_factor === "code_in_elo" && <CodeForm move={move} onDone={onChange} />}
      {move.status === "awaiting_code" && move.second_factor === "approve_in_belo" && (
        <p role="status" className="mt-3 flex items-start gap-2 t-small">
          <Mail size={16} className="mt-0.5 shrink-0" aria-hidden />
          <span>Apruébalo en belo: te llegó un correo con el aviso. Aquí verás cuándo belo lo confirme.</span>
        </p>
      )}
      {(move.status === "approved" || move.status === "submitting" || move.status === "settling") && (
        <p role="status" className="mt-3 t-small">
          belo lo está procesando. Puedes cerrar esta pantalla: no inicio nada más.
        </p>
      )}
      {(move.status === "succeeded" || move.status === "reconciled") && (
        <p role="status" className="mt-3 flex items-start gap-2 t-small">
          <CircleCheck size={16} className="mt-0.5 shrink-0 text-hecho" aria-hidden />
          <span>
            {move.status === "reconciled"
              ? `Listo: ${amount} ya están en tu alcancía «${move.vault_label}».`
              : "belo lo confirmó. Falta verificar el saldo de tu alcancía."}
          </span>
        </p>
      )}
      {move.status === "unknown" && (
        <p role="status" className="mt-3 t-small">
          <strong>belo todavía no confirmó ni rechazó este movimiento.</strong> Lo cuento como ya movido y no inicio otro hasta
          que se aclare. Revisa tu app de belo.
        </p>
      )}
      {move.status === "mismatch" && (
        <p role="alert" className="mt-3 t-small">
          <strong>belo dijo que sí, pero tu alcancía no subió.</strong> Pausé los movimientos reales hasta revisarlo.
        </p>
      )}
      {move.status === "failed" && (
        <p role="status" className="mt-3 t-small">
          belo no hizo el movimiento. No se movió nada de tu dinero.
        </p>
      )}
      {move.status === "blocked" && (
        <p role="status" className="mt-3 t-small">
          No lo moví: {(move.codes.length ? move.codes : move.reason_code ? [move.reason_code] : []).map((c) => BLOCK_TEXT[c] ?? c).join(" ")}{" "}
          No se movió nada de tu dinero.
        </p>
      )}
      {move.status === "expired" && <p className="mt-3 t-small">Venció sin tu OK. No se movió nada de tu dinero.</p>}
      {move.status === "rejected" && <p className="mt-3 t-small">Dijiste que no. No se movió nada de tu dinero.</p>}
    </div>
  );
}

function SourceBlock({ source, vault, onMoved }: { source: VaultSource; vault: VaultOption; onMoved: (m: VaultMove) => void }) {
  const toast = useToast();
  const [working, setWorking] = useState(false);
  const amount = money(source.amount_minor, source.currency);

  async function approve() {
    if (working) return;
    setWorking(true);
    try {
      const m = await api.vaultMovePropose(source.intent_id);
      // Lo que se aprueba es lo que se vio: si la propuesta salió distinta, se muestra de nuevo y se aprueba con otro clic.
      if (m.amount_minor !== source.amount_minor || m.vault_label !== vault.label) {
        onMoved(m);
        toast("La propuesta cambió. Revísala antes de aprobar.");
        return;
      }
      onMoved(await api.vaultMoveDecide(m.id, "approve", m.proposal_sha256));
    } catch (e) {
      toast(e instanceof ApiError ? e.message : "No pude seguir ahora. No se movió nada de tu dinero.");
    } finally {
      setWorking(false);
    }
  }

  return (
    <div className="mt-3 rounded-md border border-border bg-surface-2 p-3">
      <h3 className="t-body font-semibold">
        Mover <span className="money">{amount}</span> a tu alcancía
      </h3>
      <AmountExplainer source={source.source_amount_minor} amount={source.amount_minor} currency={source.currency} label={vault.label} />
      {source.first_time && <p className="mt-1 t-caption text-muted">Es la primera vez: el monto es el mínimo para probar el camino.</p>}
      <p className="mt-3 t-small text-muted">Dos firmas: tu aprobación aquí y el código que belo te manda por correo.</p>
      <Button variant="primary" className="mt-3" loading={working} loadingText="Comprobando…" onClick={() => void approve()}>
        Aprobar
      </Button>
    </div>
  );
}

function VaultPicker({ onPinned }: { onPinned: (v: VaultOption[]) => void }) {
  const toast = useToast();
  const [vaults, setVaults] = useState<VaultOption[] | null>(null);
  const [working, setWorking] = useState<string | null>(null);
  const [failed, setFailed] = useState(false);

  useEffect(() => {
    api.vaultMoveVaults().then(setVaults, () => setFailed(true));
  }, []);

  async function pin(ref: string) {
    if (working) return;
    setWorking(ref);
    try {
      onPinned(await api.vaultMovePin(ref));
    } catch (e) {
      toast(e instanceof ApiError ? e.message : "No pude fijar esa alcancía ahora.");
    } finally {
      setWorking(null);
    }
  }

  if (failed) return <p className="mt-3 t-small">No pude leer tus alcancías ahora. No se movió nada de tu dinero.</p>;
  if (!vaults) return <Skeleton className="mt-3 h-16" />;
  if (!vaults.length) return <p className="mt-3 t-small text-muted">No encuentro alcancías en USDT o USDC en tu belo. Crea una en la app de belo.</p>;
  return (
    <div className="mt-3">
      <p className="t-small">Elige a qué alcancía muevo tu ahorro. Solo aparecen las de USDT o USDC.</p>
      <ul className="mt-2 divide-y divide-border">
        {vaults.map((v) => (
          <li key={v.vault_ref} className="flex items-center justify-between gap-3 py-2 t-small">
            <span className="min-w-0 truncate font-medium">
              {v.label} <span className="text-muted">· {v.currency}</span>
            </span>
            <Button compact loading={working === v.vault_ref} onClick={() => void pin(v.vault_ref)}>
              Elegir
            </Button>
          </li>
        ))}
      </ul>
    </div>
  );
}

/**
 * Mover el ahorro del corte a una alcancía real de belo. Solo existe para la cuenta owner con vínculo de escritura:
 * en la demo (y con la función apagada) el servidor responde 404 y la tarjeta no se dibuja.
 */
export function VaultMoveCard() {
  const { kind } = useAuth();
  const { can } = useCapabilities();
  const [ov, setOv] = useState<VaultMovesOverview | null>(null);
  const [hidden, setHidden] = useState(false);
  const live = useRef<VaultMove | null>(null);

  const load = useCallback(async () => {
    try {
      setOv(await api.vaultMoves());
    } catch (e) {
      if (e instanceof ApiError && [401, 403, 404].includes(e.status)) setHidden(true);
    }
  }, []);

  const offered = kind === "owner" && can("write_vault_deposit");
  useEffect(() => {
    if (offered) void load();
  }, [offered, load]);

  const current = ov?.moves.find((m) => !FINAL.has(m.status) || m.id === live.current?.id) ?? null;
  const currentId = current?.id;
  const currentStatus = current?.status;

  /* Mientras el movimiento está abierto, se pregunta su estado (el servidor limita el sondeo a belo). */
  useEffect(() => {
    if (!currentId || !currentStatus || currentStatus === "proposed" || FINAL.has(currentStatus)) return;
    const t = window.setInterval(() => {
      api.vaultMove(currentId).then((m) => replace(m), () => {});
    }, POLL_MS);
    return () => window.clearInterval(t);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [currentId, currentStatus]);

  function replace(m: VaultMove) {
    live.current = m;
    setOv((o) => {
      if (!o) return o;
      const known = o.moves.some((x) => x.id === m.id);
      const moves = known ? o.moves.map((x) => (x.id === m.id ? m : x)) : [m, ...o.moves];
      return { ...o, moves, sources: o.sources.map((s) => (s.intent_id === m.source_intent_id ? { ...s, move_id: m.id } : s)) };
    });
  }

  if (!offered || hidden) return null;
  if (!ov) return <Skeleton className="mb-4 h-24" />;
  if (!ov.link_present) return null;

  const vault = ov.vaults.find((v) => v.pinned) ?? null;
  const free = ov.sources.filter((s) => !s.move_id);
  const done = ov.moves.filter((m) => m.id !== current?.id && FINAL.has(m.status)).slice(0, 2);

  return (
    <section aria-label="Mover tu ahorro a tu alcancía" className="mb-4 rounded-lg border border-border bg-surface p-4 shadow-card md:p-5">
      <h2 className="t-h3 flex items-center gap-2">
        <PiggyBank size={20} aria-hidden className="text-muted" /> Tu ahorro a tu alcancía
      </h2>
      <p className="mt-1 t-caption text-muted">Dinero real de tu belo. Solo muevo a una alcancía tuya, nunca a otra persona.</p>

      {ov.paused && (
        <p role="alert" className="mt-3 t-small font-medium">
          Los movimientos reales están en pausa hasta revisar una discrepancia.
        </p>
      )}

      {!vault && <VaultPicker onPinned={() => void load()} />}

      {vault && current && <MoveBlock move={current} onChange={replace} />}
      {vault && !current && free[0] && !ov.paused && <SourceBlock source={free[0]} vault={vault} onMoved={replace} />}
      {vault && !current && !free[0] && (
        <p className="mt-3 t-small text-muted">
          Cuando un corte aparte ahorro, aquí podrás moverlo a tu alcancía «{vault.label}».
        </p>
      )}

      {done.map((m) => (
        <p key={m.id} className="mt-3 flex items-center justify-between gap-3 t-small text-muted">
          <span>
            <span className="money">{money(m.amount_minor, m.currency)}</span> a «{m.vault_label}»
          </span>
          {badgeOf(m).status && <StatusBadge status={badgeOf(m).status!} />}
        </p>
      ))}
    </section>
  );
}
