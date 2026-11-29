import { ClipboardPaste, ExternalLink, Landmark } from "lucide-react";
import { useEffect, useRef, useState, type ReactNode } from "react";
import { api, ApiError } from "../api";
import { checkPasted, nextStep, PASTE_REASON_MESSAGE, readPasted, RESTART_CODES, type Step } from "../lib/beloPaste";
import { describeScope, writePromise, writeWhat, WRITE_RESTART_CODES } from "../lib/beloWrite";
import { Button, ButtonLink } from "./Button";
import { Sheet } from "./Sheet";
import { useToast } from "./Toast";

const SITE_BLOCKED = "belo no aceptó conectar este sitio por ahora. Prueba todo con la demo de Lucía.";
const OPEN_FAILED = "No pude abrir belo ahora. Intenta de nuevo en un momento.";
const PASTE_FAILED = "No pude conectar tu belo ahora. No se movió nada de tu dinero. Intenta de nuevo.";
const CLIPBOARD_DENIED = "No pude leer el portapapeles. Pega la dirección en el campo de abajo.";
const EMPTY = "Pega la dirección que copiaste de belo.";

/**
 * Conectar belo. Si el servidor responde `direct`, se navega a belo y vuelve solo. Si responde `paste` (belo no
 * aprobó este sitio), se abre la ventana guía: belo en otra pestaña y la dirección de vuelta pegada aquí.
 */
export function useBeloConnect(onSiteBlocked?: () => void): { connect: () => Promise<void>; working: boolean; sheet: ReactNode } {
  const toast = useToast();
  const [working, setWorking] = useState(false);
  const [auth, setAuth] = useState<{ url: string; readOnly: boolean } | null>(null);

  async function connect() {
    if (working) return;
    setWorking(true);
    try {
      const { url, mode, read_only } = await api.beloConnect();
      if (mode === "paste") {
        setAuth({ url, readOnly: read_only });
        setWorking(false);
        return;
      }
      window.location.assign(url);
    } catch (e) {
      if (e instanceof ApiError && e.code === "BELO_SITE_NOT_ENABLED") {
        if (onSiteBlocked) onSiteBlocked();
        else toast(SITE_BLOCKED);
      } else toast(OPEN_FAILED);
      setWorking(false);
    }
  }

  const sheet = (
    <BeloPasteSheet
      mode="read"
      auth={auth}
      onClose={() => setAuth(null)}
      onRestart={() => {
        setAuth(null);
        void connect();
      }}
    />
  );
  return { connect, working, sheet };
}

type Auth = { url: string; readOnly: boolean; scope?: string[] };
type Mode = "read" | "write";

/**
 * «Permitir que Elo opere»: el permiso de ESCRITURA, aparte del de lectura. Si el servidor responde `direct`, se navega a belo y
 * vuelve solo; si responde `paste`, misma ventana guía (belo en otra pestaña, la dirección de vuelta pegada aquí), con otro texto
 * y otros endpoints. Al guardarse, `onLinked` refresca la tarjeta.
 */
export function useBeloWrite(onLinked: () => void): { connect: () => Promise<void>; working: boolean; sheet: ReactNode } {
  const toast = useToast();
  const [working, setWorking] = useState(false);
  const [auth, setAuth] = useState<Auth | null>(null);
  const lastScope = useRef<string[]>([]);

  async function connect() {
    if (working) return;
    setWorking(true);
    try {
      const { url, mode, scope } = await api.beloWriteConnect();
      if (mode === "direct") {
        window.location.assign(url);       // belo vuelve solo al dominio de Elo: el permiso se guarda en el servidor
        return;
      }
      setAuth({ url, readOnly: false, scope });
      lastScope.current = scope;
    } catch {
      toast(OPEN_FAILED);
    } finally {
      setWorking(false);
    }
  }

  const sheet = (
    <BeloPasteSheet
      mode="write"
      auth={auth}
      onClose={() => setAuth(null)}
      onRestart={() => {
        setAuth(null);
        void connect();
      }}
      onLinked={() => {
        setAuth(null);
        toast(`Listo: Elo puede preparar ${writeWhat(lastScope.current)}. Cada uno lo apruebas tú en la app de belo.`);
        onLinked();
      }}
    />
  );
  return { connect, working, sheet };
}

function BeloPasteSheet({
  mode,
  auth,
  onClose,
  onRestart,
  onLinked,
}: {
  mode: Mode;
  auth: Auth | null;
  onClose: () => void;
  onRestart: () => void;
  onLinked?: () => void;
}) {
  return (
    <Sheet
      open={auth !== null}
      onClose={onClose}
      title={mode === "write" ? "Permitir que Elo opere" : "Conectar belo"}
      footer={
        <Button className="flex-1" onClick={onClose}>
          Cancelar
        </Button>
      }
    >
      {auth !== null && <PasteBody mode={mode} auth={auth} onRestart={onRestart} onLinked={onLinked} />}
    </Sheet>
  );
}

function PasteBody({
  mode,
  auth,
  onRestart,
  onLinked,
}: {
  mode: Mode;
  auth: Auth;
  onRestart: () => void;
  onLinked?: () => void;
}) {
  const write = mode === "write";
  const host = window.location.host;
  const [step, setStep] = useState<Step>("intro");
  const [text, setText] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [restart, setRestart] = useState(false);
  const [sending, setSending] = useState(false);
  const field = useRef<HTMLTextAreaElement>(null);

  // Volver a la pestaña de Elo (visibilitychange o focus) es lo que habilita el pegado.
  useEffect(() => {
    const back = () => {
      if (document.visibilityState === "visible") setStep((s) => nextStep(s, "returned"));
    };
    document.addEventListener("visibilitychange", back);
    window.addEventListener("focus", back);
    return () => {
      document.removeEventListener("visibilitychange", back);
      window.removeEventListener("focus", back);
    };
  }, []);

  async function submit(pasted: string) {
    const check = checkPasted(pasted);
    if (!check.ok) {
      setError(check.reason === "empty" ? EMPTY : PASTE_REASON_MESSAGE[check.reason]);
      return;
    }
    setSending(true);
    setError(null);
    try {
      if (write) {
        await api.beloWritePaste(check.url);
        onLinked?.();
        return;
      }
      await api.beloPaste(check.url);
      // La misma ruta de vuelta del flujo directo: recarga el panel y avisa con el toast de «belo conectado».
      window.location.assign("/?belo=ok#/panel");
    } catch (e) {
      if (
        e instanceof ApiError &&
        (e.code.startsWith("BELO_PASTE_") || e.code.startsWith("BELO_WRITE_") || e.code === "RATE_LIMITED")
      ) {
        setError(e.message);
        if (RESTART_CODES.has(e.code) || WRITE_RESTART_CODES.has(e.code)) setRestart(true);
      } else setError(PASTE_FAILED);
      setSending(false);
    }
  }

  async function pasteFromBelo() {
    setError(null);
    const read = navigator.clipboard?.readText?.bind(navigator.clipboard);
    const out = await readPasted(read);
    if (out.kind === "ok") return submit(out.url);
    // sin permiso o con algo que no es la dirección de belo: se cae al campo de texto, con su mensaje
    setError(out.kind === "unreadable" ? CLIPBOARD_DENIED : out.reason === "empty" ? EMPTY : PASTE_REASON_MESSAGE[out.reason]);
    field.current?.focus();
  }

  return (
    <div className="space-y-4">
      <p className="t-small">
        belo aún no aprueba el dominio <span className="font-semibold text-bloq">elo.raulvergara.com</span> para conectarse
        directo, así que la conexión se hace pegando la dirección de vuelta.
      </p>
      <p className="t-small text-muted">
        belo dirá que el acceso va a «127.0.0.1:8765»: es normal, termina en Elo ({host}).{" "}
        {auth.readOnly
          ? "Este acceso es para leer tu saldo y movimientos; mover dinero se activa aparte, con «Permitir que Elo opere»."
          : write
            ? "Revisa en belo los permisos antes de aprobar: deben ser solo los de abajo."
            : "Revisa en belo los permisos que pide Elo antes de aprobar."}
      </p>
      {write && (
        <div className="rounded-md border border-border p-3 t-small">
          <p className="font-semibold">{writePromise(auth.scope ?? [])}</p>
          {auth.scope && auth.scope.length > 0 && (
            <>
              <p className="mt-2 text-muted">Elo va a pedir solo esto:</p>
              <ul className="mt-1 list-disc pl-5">
                {describeScope(auth.scope).map((w) => (
                  <li key={w}>{w}</li>
                ))}
              </ul>
              <p className="mt-2 text-muted">No pide Pix y no se renueva sola: cuando venza, lo vuelves a pedir.</p>
            </>
          )}
        </div>
      )}

      <ol className="space-y-3">
        <Item n={1} title="Aprueba en belo">
          Se abre en una pestaña nueva; Elo te espera en esta.
        </Item>
        <Item n={2} title="La página no va a cargar">
          Es normal.
        </Item>
        <Item n={3} title="Copia la dirección y vuelve">
          En la app de Elo: Compartir → Copiar. En el navegador: toca la barra de direcciones y copia.
        </Item>
      </ol>

      <ButtonLink
        href={auth.url}
        variant={step === "intro" ? "primary" : "secondary"}
        className="w-full"
        icon={<ExternalLink size={16} aria-hidden />}
        onClick={() => setStep((s) => nextStep(s, "open"))}
      >
        Abrir belo
      </ButtonLink>

      {step !== "intro" && !restart && (
        <Button
          variant="primary"
          className="min-h-14 w-full"
          icon={<ClipboardPaste size={18} aria-hidden />}
          loading={sending}
          loadingText={write ? "Guardando…" : "Conectando…"}
          onClick={() => void pasteFromBelo()}
        >
          Pegar
        </Button>
      )}

      {!restart && (
        <div>
          <label htmlFor="belo-paste" className="t-small font-semibold">
            Dirección de vuelta
          </label>
          <p className="mt-1 t-caption font-semibold">
            Esta dirección abre tu belo: pégala solo aquí, en {host}. Nadie de Elo ni de belo te la va a pedir.
          </p>
          <textarea
            id="belo-paste"
            ref={field}
            rows={3}
            value={text}
            onChange={(e) => setText(e.target.value)}
            spellCheck={false}
            autoComplete="off"
            autoCapitalize="off"
            aria-invalid={error ? true : undefined}
            aria-describedby={error ? "belo-paste-error" : undefined}
            placeholder="http://127.0.0.1…"
            className="mt-1 w-full rounded-md border border-border-strong bg-surface p-3 t-small"
          />
          <Button
            className="mt-2 w-full"
            loading={sending}
            loadingText={write ? "Guardando…" : "Conectando…"}
            onClick={() => void submit(text)}
          >
            {write ? "Guardar el permiso" : "Conectar con esta dirección"}
          </Button>
        </div>
      )}

      {error && (
        <p id="belo-paste-error" role="alert" className="t-small font-medium text-bloq">
          {error}
        </p>
      )}

      {restart && (
        <Button variant="primary" className="w-full" icon={<Landmark size={16} aria-hidden />} onClick={onRestart}>
          {write ? "Permitir que Elo opere" : "Conectar belo"}
        </Button>
      )}
    </div>
  );
}

function Item({ n, title, children }: { n: number; title: string; children: ReactNode }) {
  return (
    <li className="flex gap-3">
      <span
        aria-hidden
        className="flex size-6 shrink-0 items-center justify-center rounded-full bg-primary-soft t-caption font-semibold text-primary"
      >
        {n}
      </span>
      <span className="min-w-0 t-small">
        <span className="block font-semibold">{title}</span>
        <span className="block text-muted">{children}</span>
      </span>
    </li>
  );
}
