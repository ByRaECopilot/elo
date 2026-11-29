import { BookUser, CircleAlert, CircleCheck, Mic, Plus, Square, Trash2, UserPlus } from "lucide-react";
import { useEffect, useMemo, useRef, useState } from "react";
import { api, ApiError } from "../../api";
import type { BeloContact, DestinationKind, PaymentRow } from "../../api/types";
import { useBeloConnect } from "../../components/BeloConnect";
import { Button } from "../../components/Button";
import { Skeleton } from "../../components/feedback";
import { Sheet } from "../../components/Sheet";
import { useToast } from "../../components/Toast";
import { LISTENING_TEXT, hasSpeechSupport } from "../../lib/dictation";
import { MAX_NAMES_CHARS, MAX_NAME_LEN, MAX_RELATION_LEN, parseDictatedContacts, type DictatedChannel } from "../../lib/dictatedNames";
import { contactsOf, contactsWithPayments, hasAccount, type Contact } from "../../lib/onboardingPayments";
import { clearImportIntent, hasImportIntent, markImportIntent } from "../../lib/onboardingSession";
import { useStore } from "../../store/AppStore";
import { EditSheet, type Field } from "../tell/EditSheet";
import { useDictation } from "../tell/useDictation";
import { KINDS, RegisterSheet, required, secretWord, type RegisterKind } from "../tell/Register";
import { Footer } from "./Footer";
import type { StepCtx } from "./Steps";

const NEW_KINDS: { kind: RegisterKind; label: string; hint: string }[] = [
  { kind: "person", label: "Persona", hint: "Familia o amistad a quien envías dinero" },
  { kind: "collaborator", label: "Colaborador", hint: "Alguien que trabaja contigo" },
  { kind: "biller", label: "Servicio o proveedor", hint: "Alquiler, luz, celular…" },
];

/** Una fila de contacto: inicial, nombre, relación y el estado de su cuenta (ícono + texto, nunca solo color). */
export function ContactRow({ contact, fresh, noPayment, onAddAccount }: { contact: Contact; fresh?: boolean; noPayment?: boolean; onAddAccount?: () => void }) {
  return (
    <li className={`flex min-h-16 items-center gap-3 px-1 ${fresh ? "row-new anim-rise" : ""}`}>
      <span aria-hidden className="flex size-10 shrink-0 items-center justify-center rounded-full bg-surface-2 t-small font-semibold">
        {contact.name.trim().charAt(0).toUpperCase()}
      </span>
      <div className="min-w-0 flex-1">
        <div className="truncate t-small font-medium">{contact.name}</div>
        <div className="t-caption text-muted">{contact.relationship}</div>
        <div className="mt-0.5 flex flex-wrap gap-1.5">
          {hasAccount(contact) ? (
            <span className="inline-flex items-center gap-1 rounded-full border border-auto-bd bg-auto-bg px-2 t-caption font-semibold text-auto">
              <CircleCheck size={12} aria-hidden /> Cuenta lista
            </span>
          ) : (
            <span className="inline-flex items-center gap-1 rounded-full border border-visto-bd bg-visto-bg px-2 t-caption font-semibold text-visto">
              <CircleAlert size={12} aria-hidden /> Falta completar
            </span>
          )}
          {noPayment && (
            <span className="inline-flex items-center rounded-full border border-caduc-bd bg-caduc-bg px-2 t-caption font-semibold text-caduc">
              Sin pago aún
            </span>
          )}
        </div>
      </div>
      {onAddAccount && !hasAccount(contact) && (
        <Button compact aria-label={`Agregar cuenta de ${contact.name}`} onClick={onAddAccount}>
          Agregar cuenta
        </Button>
      )}
    </li>
  );
}

/* ---------------- O4 · Contactos ---------------- */
export function ContactsStep({ ctx }: { ctx: StepCtx }) {
  const { mandate } = useStore();
  const contacts = useMemo(() => contactsOf(mandate), [mandate]);
  // sin cuenta de destino no hay a dónde pagarle: el paso de pagos la exigiría más adelante
  const missing = contacts.filter((c) => !hasAccount(c));
  return (
    <>
      <ContactsPanel connected={ctx.view.belo_connected} payments={ctx.view.draft.payments} onChanged={() => void ctx.reload()} />
      <Footer
        onBack={ctx.goBack}
        onNext={ctx.goNext}
        nextDisabled={contacts.length === 0 || missing.length > 0}
        note={
          contacts.length === 0
            ? "Agrega al menos un contacto."
            : missing.length > 0
              ? `Agrega la cuenta de destino de ${missing.map((c) => c.name).join(", ")}: sin ella no puedo pagarle.`
              : null
        }
      />
    </>
  );
}

/**
 * La lista de contactos con sus acciones (dictar, importar de belo, nuevo contacto, agregar cuenta). La comparten el
 * asistente y la pestaña Plan: `payments` marca quién aún no tiene pago y `onChanged` avisa tras cada cambio.
 */
export function ContactsPanel({
  connected,
  payments,
  onChanged,
}: {
  connected: boolean;
  payments: Pick<PaymentRow, "beneficiary_id" | "destination_id">[];
  onChanged?: () => void;
}) {
  const { mandate, refreshMandate } = useStore();
  const belo = useBeloConnect();
  const contacts = useMemo(() => contactsOf(mandate), [mandate]);
  const initial = useRef(new Set(contacts.map((c) => c.key)));
  const withPayments = contactsWithPayments(contacts, payments);
  const [chooser, setChooser] = useState(false);
  const [register, setRegister] = useState<RegisterKind | null>(null);
  const [importing, setImporting] = useState(false);
  const [dictating, setDictating] = useState(false);
  const [accountFor, setAccountFor] = useState<Contact | null>(null);
  /** Por dónde dijo la persona que recibe cada contacto dictado (`p:<id>` → canal): solo preselecciona al agregar su cuenta. */
  const [hints, setHints] = useState<Record<string, DictatedChannel>>({});
  const canDictate = useMemo(() => typeof window !== "undefined" && hasSpeechSupport(window), []);

  // Quien pidió «Importar de belo» sin tenerlo conectado vuelve conectado: se abre la importación.
  useEffect(() => {
    if (connected && hasImportIntent()) {
      clearImportIntent();
      setImporting(true);
    }
  }, [connected]);

  const changed = () => void Promise.all([refreshMandate(), onChanged?.()]);

  function importFromBelo() {
    if (connected) {
      setImporting(true);
      return;
    }
    markImportIntent();
    void belo.connect();
  }

  return (
    <>
      {belo.sheet}

      {!mandate ? (
        <Skeleton className="h-16" />
      ) : contacts.length === 0 ? (
        <p className="py-3 t-small text-muted">Aún no agregaste a nadie.</p>
      ) : (
        <ul className="divide-y divide-border">
          {contacts.map((c) => (
            <ContactRow
              key={c.key}
              contact={c}
              fresh={!initial.current.has(c.key)}
              noPayment={!withPayments.has(c.key)}
              onAddAccount={() => setAccountFor(c)}
            />
          ))}
        </ul>
      )}

      <div className="mt-3 flex flex-col gap-2">
        {canDictate && (
          <Button full icon={<Mic size={18} aria-hidden />} onClick={() => setDictating(true)}>
            Te dicto los nombres
          </Button>
        )}
        <Button full icon={<BookUser size={18} aria-hidden />} loading={belo.working} loadingText="Abriendo belo…" onClick={importFromBelo}>
          Importar de belo
        </Button>
        <Button full icon={<Plus size={18} aria-hidden />} onClick={() => setChooser(true)}>
          Nuevo contacto
        </Button>
      </div>

      {dictating && (
        <DictateSheet
          onClose={() => {
            setDictating(false);
            changed();
          }}
          onSaved={(made) => setHints((h) => ({ ...h, ...made }))}
        />
      )}

      <Sheet
        open={chooser}
        onClose={() => setChooser(false)}
        title="Nuevo contacto"
        footer={
          <Button className="flex-1" onClick={() => setChooser(false)}>
            Cancelar
          </Button>
        }
      >
        <p className="mb-2 t-body text-muted">¿A quién vas a enviar o pagar?</p>
        <ul className="space-y-2">
          {NEW_KINDS.map((k, n) => (
            <li key={k.kind}>
              <button
                type="button"
                data-autofocus={n === 0 ? true : undefined}
                onClick={() => {
                  setChooser(false);
                  setRegister(k.kind);
                }}
                className="flex min-h-14 w-full items-center gap-3 rounded-md border border-border-strong bg-surface px-3 text-left hover:bg-surface-2"
              >
                <UserPlus size={20} aria-hidden className="shrink-0 text-primary" />
                <span>
                  <span className="block t-body font-semibold">{k.label}</span>
                  <span className="block t-small text-muted">{k.hint}</span>
                </span>
              </button>
            </li>
          ))}
        </ul>
      </Sheet>

      <RegisterSheet
        kind={register}
        onClose={() => {
          setRegister(null);
          changed();
        }}
      />
      <BeloImportSheet
        open={importing}
        known={contacts.map((c) => c.name)}
        onClose={() => {
          setImporting(false);
          changed();
        }}
      />
      <AccountSheet
        contact={accountFor}
        hint={accountFor ? (hints[accountFor.key] ?? null) : null}
        onClose={() => {
          setAccountFor(null);
          changed();
        }}
      />
    </>
  );
}

/* ---------------- S0 · Te dicto los nombres ---------------- */
type Row = { id: number; name: string; relationship: string; channel: DictatedChannel | "" };

const EXAMPLE = ["María, es mi mamá, recibe en su cuenta de banco.", "Luis, mi hermano, recibe en su celular.", "Ana, la del alquiler, recibe en su belo."];
const FIELD = "h-11 w-full min-w-0 rounded-md border border-border-strong bg-surface px-3 t-small";

/** Dictado en la misma pantalla: la voz arma una lista que la persona corrige y confirma antes de guardar nada. */
function DictateSheet({ onClose, onSaved }: { onClose: () => void; onSaved: (made: Record<string, DictatedChannel>) => void }) {
  const toast = useToast();
  const [text, setText] = useState("");
  const [rows, setRows] = useState<Row[] | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const nextId = useRef(0);
  const dictation = useDictation({ max: MAX_NAMES_CHARS, onText: setText });

  function review() {
    dictation.stop();
    const found = parseDictatedContacts(text);
    setRows(found.map((c) => ({ id: nextId.current++, name: c.name, relationship: c.relationship, channel: c.channel ?? "" })));
    setError(null);
  }

  const edit = (id: number, patch: Partial<Row>) => setRows((all) => all && all.map((r) => (r.id === id ? { ...r, ...patch } : r)));

  async function save() {
    if (!rows) return;
    const todo = rows.filter((r) => r.name.trim());
    setBusy(true);
    setError(null);
    const made: Record<string, DictatedChannel> = {};
    const done = new Set<number>();
    try {
      for (const r of todo) {
        const b = await api.createBeneficiary({
          display_name: r.name.trim().slice(0, MAX_NAME_LEN),
          relationship: r.relationship.trim().slice(0, MAX_RELATION_LEN) || "contacto",
        });
        done.add(r.id);
        if (r.channel) made[`p:${b.id}`] = r.channel;
      }
    } catch (e) {
      setError(e instanceof ApiError && e.code === "RATE_LIMITED" ? e.message : "No pude guardar a todos. Los que faltan siguen en la lista.");
    }
    onSaved(made);
    setBusy(false);
    if (done.size > 0 && done.size === todo.length) {
      toast(done.size === 1 ? "Agregué 1 contacto. Falta completar su cuenta." : `Agregué ${done.size} contactos. Falta completar sus cuentas.`);
      onClose();
    } else setRows((all) => all && all.filter((r) => !done.has(r.id)));
  }

  const listening = dictation.listening;
  const count = rows ? rows.filter((r) => r.name.trim()).length : 0;
  const found = parseDictatedContacts(text).length;
  const close = () => {
    dictation.stop();
    onClose();
  };

  return (
    <Sheet
      open
      onClose={close}
      title="Te dicto los nombres"
      footer={
        rows === null ? (
          <>
            <Button className="flex-1" onClick={close}>
              Cancelar
            </Button>
            <Button variant="primary" className="flex-1" disabled={found === 0} onClick={review}>
              Revisar contactos
            </Button>
          </>
        ) : (
          <>
            <Button className="flex-1" disabled={busy} onClick={() => setRows(null)}>
              Regresar
            </Button>
            <Button variant="primary" className="flex-1" disabled={count === 0} loading={busy} loadingText="Guardando…" onClick={() => void save()}>
              {count === 1 ? "Guardar 1 contacto" : `Guardar ${count} contactos`}
            </Button>
          </>
        )
      }
    >
      {rows === null ? (
        <>
          <div className="rounded-md border border-border bg-surface-2 p-3 t-small">
            <p className="t-caption font-semibold text-muted">Ejemplo</p>
            <ol className="mt-1 space-y-1">
              {EXAMPLE.map((line, n) => (
                <li key={line}>
                  {n + 1}. {line}
                </li>
              ))}
            </ol>
          </div>
          <p className="mt-2 t-small text-muted">El número de cuenta y la palabra secreta de cada contacto los agregas después, editándolo.</p>
          <Button
            compact
            className="mt-3"
            variant={listening ? "primary" : "secondary"}
            icon={listening ? <Square size={16} aria-hidden /> : <Mic size={16} aria-hidden />}
            aria-label={listening ? "Detener el dictado" : "Dictar los nombres con el micrófono"}
            onClick={() => dictation.toggle(text)}
          >
            {listening ? "Detener" : "Dictar"}
          </Button>
          <div role="status" aria-live="polite" className="mt-2 t-small text-muted empty:hidden">
            {listening ? LISTENING_TEXT : (dictation.notice ?? dictation.help)}
          </div>
          {dictation.error && (
            <p role="alert" className="mt-2 t-small font-medium text-bloq">
              {dictation.error}
            </p>
          )}
          <label htmlFor="dictated-names" className="sr-only">
            Lo que dictaste
          </label>
          <textarea
            id="dictated-names"
            data-autofocus
            rows={4}
            maxLength={MAX_NAMES_CHARS}
            value={text}
            onChange={(e) => setText(e.target.value)}
            className="mt-2 w-full rounded-md border border-border-strong bg-surface p-3 t-small"
          />
        </>
      ) : (
        <>
          {rows.length === 0 && <p className="t-small text-muted">No quedan contactos por guardar.</p>}
          <ul className="space-y-3">
            {rows.map((r) => (
              <li key={r.id} className="rounded-md border border-border p-3">
                <div className="flex items-center gap-2">
                  <input aria-label="Nombre" className={FIELD} maxLength={MAX_NAME_LEN} value={r.name} onChange={(e) => edit(r.id, { name: e.target.value })} />
                  <Button
                    compact
                    aria-label={`Quitar a ${r.name || "este contacto"}`}
                    icon={<Trash2 size={16} aria-hidden />}
                    onClick={() => setRows((all) => all && all.filter((x) => x.id !== r.id))}
                  >
                    <span className="sr-only">Quitar</span>
                  </Button>
                </div>
                <div className="mt-2 grid grid-cols-2 gap-2">
                  <input
                    aria-label="Quién es para ti"
                    placeholder="Quién es"
                    className={FIELD}
                    maxLength={MAX_RELATION_LEN}
                    value={r.relationship}
                    onChange={(e) => edit(r.id, { relationship: e.target.value })}
                  />
                  <select aria-label="Dónde recibe" className={FIELD} value={r.channel} onChange={(e) => edit(r.id, { channel: e.target.value as DictatedChannel | "" })}>
                    <option value="">Dónde recibe</option>
                    {KINDS.map((k) => (
                      <option key={k.value} value={k.value}>
                        {k.label}
                      </option>
                    ))}
                  </select>
                </div>
                <span className="mt-2 inline-flex items-center gap-1 rounded-full border border-visto-bd bg-visto-bg px-2 t-caption font-semibold text-visto">
                  <CircleAlert size={12} aria-hidden /> Falta completar
                </span>
              </li>
            ))}
          </ul>
          {error && (
            <p role="alert" className="mt-3 t-small font-medium text-bloq">
              {error}
            </p>
          )}
        </>
      )}
    </Sheet>
  );
}

/* ---------------- S1 · Traer de belo ---------------- */
type List = { kind: "loading" } | { kind: "done"; ok: boolean; contacts: BeloContact[] };

function BeloImportSheet({ open, known, onClose }: { open: boolean; known: string[]; onClose: () => void }) {
  const toast = useToast();
  const [list, setList] = useState<List>({ kind: "loading" });
  const [picked, setPicked] = useState<Set<string>>(new Set());
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const taken = new Set(known.map((n) => n.trim().toLowerCase()));

  useEffect(() => {
    if (!open) return;
    let live = true;
    setList({ kind: "loading" });
    setPicked(new Set());
    setError(null);
    api
      .beloContacts()
      // todo lo que no sea `ok` se trata como lista vacía: nunca bloquea el paso
      .then((r) => live && setList({ kind: "done", ok: r.status === "ok", contacts: r.status === "ok" ? (r.contacts ?? []) : [] }))
      .catch(() => live && setList({ kind: "done", ok: false, contacts: [] }));
    return () => {
      live = false;
    };
  }, [open]);

  async function bring() {
    if (list.kind !== "done") return;
    setBusy(true);
    setError(null);
    const chosen = list.contacts.filter((c) => picked.has(c.id));
    let brought = 0;
    try {
      for (const c of chosen) {
        await api.createBeneficiary({ display_name: c.name.trim().slice(0, 60), relationship: "contacto" });
        brought += 1;
      }
    } catch (e) {
      setError(e instanceof ApiError && e.code === "RATE_LIMITED" ? e.message : "No pude traer a todos tus contactos. Puedes agregarlos a mano.");
    }
    setBusy(false);
    if (brought > 0 && brought === chosen.length) {
      toast(brought === 1 ? "Traje 1 contacto. Falta agregar su cuenta de destino." : `Traje ${brought} contactos. Falta agregar sus cuentas de destino.`);
      onClose();
    }
  }

  const count = picked.size;
  return (
    <Sheet
      open={open}
      onClose={onClose}
      title="Traer de belo"
      footer={
        <>
          <Button className="flex-1" disabled={busy} onClick={onClose}>
            Cancelar
          </Button>
          <Button variant="primary" className="flex-1" disabled={count === 0} loading={busy} loadingText="Trayendo…" onClick={() => void bring()}>
            {count === 1 ? "Traer 1 contacto" : `Traer ${count} contactos`}
          </Button>
        </>
      }
    >
      <p className="mb-2 t-body text-muted">Elige a quién traer.</p>
      {list.kind === "loading" && <Skeleton className="h-24" />}
      {list.kind === "done" && !list.ok && (
        <p role="status" className="t-small">
          No pude leer tus contactos de belo. Puedes agregarlos a mano.
        </p>
      )}
      {list.kind === "done" && list.ok && list.contacts.length === 0 && (
        <p className="t-small text-muted">No encontré contactos en belo. Puedes agregarlos a mano.</p>
      )}
      {list.kind === "done" && list.contacts.length > 0 && (
        <ul className="divide-y divide-border">
          {list.contacts.map((c) => {
            const already = taken.has(c.name.trim().toLowerCase());
            return (
              <li key={c.id}>
                <label className={`flex min-h-12 items-center gap-3 py-2 ${already ? "opacity-55" : ""}`}>
                  <input
                    type="checkbox"
                    className="size-5 shrink-0 accent-[var(--primary)]"
                    disabled={already}
                    checked={picked.has(c.id)}
                    onChange={(e) =>
                      setPicked((p) => {
                        const n = new Set(p);
                        if (e.target.checked) n.add(c.id);
                        else n.delete(c.id);
                        return n;
                      })
                    }
                  />
                  <span className="min-w-0">
                    <span className="block t-small font-semibold">{c.name}</span>
                    <span className="block t-caption text-muted">{already ? "Ya está en tu lista" : "Se trae sin cuenta: la agregas tú"}</span>
                  </span>
                </label>
              </li>
            );
          })}
        </ul>
      )}
      {error && (
        <p role="alert" className="mt-3 t-small font-medium text-bloq">
          {error}
        </p>
      )}
    </Sheet>
  );
}

/* ---------------- cuenta de un contacto que ya existe ---------------- */
const ADDRESS_LABEL: Partial<Record<DestinationKind, string>> = {
  bank_account: "Número de cuenta bancaria",
  phone: "Número de celular",
  belo_tag: "Usuario de belo",
};

function AccountSheet({ contact, hint, onClose }: { contact: Contact | null; hint: DictatedChannel | null; onClose: () => void }) {
  const toast = useToast();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const team = contact?.kind === "team";

  const fields: Field[] = [
    { name: "kind", label: "Dónde recibe", kind: "select", options: KINDS, showWhen: () => !team, validate: (v) => (team || v.trim() ? null : "Elige dónde recibe.") },
    {
      name: "address",
      label: team ? "Su usuario de belo o dirección USDT" : "Cuenta, celular o usuario de belo",
      labelFor: (all) =>
        team ? "Su usuario de belo o dirección USDT" : (ADDRESS_LABEL[all.kind as DestinationKind] ?? "Cuenta, celular o usuario de belo"),
      kind: "text",
      validate: required("Escribe dónde recibe."),
    },
    { name: "secret_word", label: "Palabra secreta (díctasela por llamada, no por mensaje)", kind: "text", validate: secretWord },
  ];

  async function save(v: Record<string, string>) {
    if (!contact?.beneficiaryId) return;
    setBusy(true);
    setError(null);
    const kind: DestinationKind = team ? "belo_tag" : (v.kind as DestinationKind);
    try {
      await api.createDestination({
        kind,
        address: v.address.trim(),
        label: `${contact.name} · ${team ? "belo" : (KINDS.find((k) => k.value === kind)?.label ?? "")}`,
        beneficiary_id: contact.beneficiaryId,
        secret_word: v.secret_word.trim(),
        secret_shared_by_call: true,
      });
      toast("Cuenta agregada.");
      onClose();
    } catch (e) {
      setError(
        e instanceof ApiError && e.code === "DESTINATION_EXISTS"
          ? "Ya tienes una cuenta con esa dirección."
          : e instanceof ApiError && (e.code === "DESTINATION_INVALID" || e.code === "VALIDATION_ERROR")
            ? "Revisa los datos: no pude registrar esa cuenta."
            : "No pude registrarla ahora. No se movió nada de tu dinero.",
      );
    } finally {
      setBusy(false);
    }
  }

  return (
    <EditSheet
      key={contact?.key ?? "closed"}
      open={contact !== null}
      title={contact ? `Cuenta de ${contact.name}` : "Cuenta"}
      fields={fields}
      initial={{ kind: hint ?? "bank_account" }}
      onSave={(v) => void save(v)}
      onClose={onClose}
      error={error}
      saving={busy}
    />
  );
}
