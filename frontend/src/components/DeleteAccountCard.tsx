import { Trash2 } from "lucide-react";
import { useState } from "react";
import { ApiError } from "../api/http";
import { deleteAccount } from "../api/account";
import { useAuth } from "../auth/AuthContext";
import { deleteFirebaseUser, reauthForDelete } from "../auth/deleteFirebaseUser";
import { Button } from "./Button";
import { Sheet } from "./Sheet";

const WORD = "BORRAR";

/**
 * «Borrar mi cuenta»: irreversible, así que va en rojo y detrás de una ventana propia donde hay que escribir BORRAR. El
 * foco inicial está en la opción segura. Solo para cuentas reales: la demo no tiene nada que borrar y no la muestra.
 */
export function DeleteAccountCard() {
  const auth = useAuth();
  const [open, setOpen] = useState(false);
  const [typed, setTyped] = useState("");
  const [working, setWorking] = useState(false);
  const [error, setError] = useState<string | null>(null);

  if (auth.kind !== "owner") return null;

  const close = () => {
    setOpen(false);
    setTyped("");
    setError(null);
  };

  const confirm = async () => {
    setWorking(true);
    setError(null);
    if (!(await reauthForDelete())) {
      setError("Para borrar tu cuenta, confirma que eres tú en la ventana de Google. No se borró nada.");
      setWorking(false);
      return;
    }
    try {
      await deleteAccount();
    } catch (e) {
      setError(
        e instanceof ApiError && e.code !== "NETWORK" && e.status !== 0
          ? e.message
          : "No pude borrar tu cuenta. No se borró nada. Revisa tu conexión e intenta de nuevo.",
      );
      setWorking(false);
      return;
    }
    // Ya no hay datos en el servidor: se quita el usuario de Firebase y se deja a la persona en la página de inicio.
    await deleteFirebaseUser();
    await auth.signOut().catch(() => {});
  };

  return (
    <section aria-label="Borrar mi cuenta" className="rounded-lg border border-border bg-surface p-4 shadow-card md:p-5">
      <h2 className="t-h3 flex items-center gap-2">
        <Trash2 size={20} aria-hidden className="text-muted" /> Borrar mi cuenta
      </h2>
      <p className="mt-2 t-small text-muted">
        Borramos tu plan, tus contactos, tus montos y tus conexiones con belo y Telegram. No se puede deshacer.
      </p>
      <Button variant="danger" className="mt-3" icon={<Trash2 size={16} aria-hidden />} onClick={() => setOpen(true)}>
        Borrar mi cuenta
      </Button>

      <Sheet
        open={open}
        onClose={close}
        title="¿Borrar tu cuenta para siempre?"
        footer={
          <>
            <Button data-autofocus className="flex-1" disabled={working} onClick={close}>
              Mejor no
            </Button>
            <Button
              variant="danger"
              className="flex-1"
              disabled={typed.trim() !== WORD}
              loading={working}
              loadingText="Borrando…"
              onClick={() => void confirm()}
            >
              Borrar todo
            </Button>
          </>
        }
      >
        <p className="t-body">
          Se borra todo lo tuyo en Elo: tu plan, tus contactos, tus pagos y gastos, y tu conexión con belo y con Telegram.
          Tu dinero en belo no se toca. Esto no se puede deshacer.
        </p>
        <label htmlFor="delete-account-word" className="mt-4 block t-small font-semibold">
          Para confirmar, escribe {WORD}
        </label>
        <input
          id="delete-account-word"
          value={typed}
          onChange={(e) => setTyped(e.target.value.slice(0, 20))}
          autoComplete="off"
          autoCapitalize="characters"
          spellCheck={false}
          disabled={working}
          className="mt-1 min-h-12 w-full rounded-md border border-border-strong bg-surface px-3 t-body"
        />
        {error && (
          <p role="alert" className="mt-2 t-small font-medium text-bloq">
            {error}
          </p>
        )}
      </Sheet>
    </section>
  );
}
