import { BookUser } from "lucide-react";
import { useEffect, useState } from "react";
import { api } from "../../api";
import type { BeloContact, BeloContactAccount, BeloReadStatus } from "../../api/types";
import { useAuth } from "../../auth/AuthContext";
import { Button } from "../../components/Button";
import { ReconnectBelo } from "../../components/ReconnectBelo";
import { useCapabilities } from "../../lib/useCapabilities";

export const CONTACTS_PERMISSION_MESSAGE = "Reconecta belo para ver tus contactos.";
const SEARCH_DELAY_MS = 350;

type Fill = (patch: Record<string, string>) => void;
type List = { kind: "loading" } | { kind: "done"; status: BeloReadStatus; contacts: BeloContact[] };

const accountLine = (a: BeloContactAccount) => `${a.type_label}${a.masked ? ` · ${a.masked}` : ""}`;

/**
 * «Elegir de mis contactos de belo»: lista la libreta (hasta 30, con búsqueda) y rellena «Dónde recibe» y la cuenta.
 * No toca la palabra secreta ni el parentesco, y no guarda nada: lo registrado sigue pasando por Guardar y su confirmación.
 * Solo cuentas owner con belo conectado.
 */
export function BeloContactPicker({ fill, hasName }: { fill: Fill; hasName: boolean }) {
  const { kind } = useAuth();
  const { canOrOnConnect } = useCapabilities();
  const [open, setOpen] = useState(false);
  const [search, setSearch] = useState("");
  const [list, setList] = useState<List>({ kind: "loading" });
  const [picked, setPicked] = useState<BeloContact | null>(null);
  const [note, setNote] = useState<string | null>(null);

  useEffect(() => {
    if (!open) return;
    let live = true;
    setList({ kind: "loading" });
    const t = window.setTimeout(
      () => {
        api
          .beloContacts(search)
          .then((r) => live && setList({ kind: "done", status: r.status, contacts: r.contacts ?? [] }))
          .catch(() => live && setList({ kind: "done", status: "unavailable", contacts: [] }));
      },
      search ? SEARCH_DELAY_MS : 0,
    );
    return () => {
      live = false;
      window.clearTimeout(t);
    };
  }, [open, search]);

  if (kind !== "owner" || !canOrOnConnect("read_contacts")) return null;

  function apply(c: BeloContact, a: BeloContactAccount) {
    fill({ kind: a.kind, address: a.address ?? "", ...(hasName ? {} : { display_name: c.name }) });
    setNote(`Rellené dónde recibe con ${c.name} (${a.type_label}). Revisa los datos y elige tú la palabra secreta.`);
    setPicked(null);
    setOpen(false);
  }

  async function choose(c: BeloContact) {
    setNote(null);
    try {
      const r = await api.beloContact(c.id);
      if (r.status !== "ok" || !r.contact) {
        setList({ kind: "done", status: r.status === "ok" ? "unavailable" : r.status, contacts: [] });
        return;
      }
      const usable = r.contact.accounts.filter((a) => a.address);
      if (usable.length === 0) setNote("Ese contacto no tiene una cuenta que Elo pueda usar. Escríbela a mano.");
      else if (usable.length === 1) apply(r.contact, usable[0]);
      else setPicked({ ...r.contact, accounts: usable });
    } catch {
      setList({ kind: "done", status: "unavailable", contacts: [] });
    }
  }

  return (
    <div className="rounded-md border border-border bg-surface-2 p-3">
      <Button compact icon={<BookUser size={16} aria-hidden />} aria-expanded={open} onClick={() => setOpen((v) => !v)}>
        Elegir de mis contactos de belo
      </Button>
      {note && (
        <p className="mt-2 t-small" role="status">
          {note}
        </p>
      )}
      {open && (
        <div className="mt-3">
          {picked ? (
            <>
              <p className="t-small font-semibold">¿Qué cuenta de {picked.name}?</p>
              <ul className="mt-1 divide-y divide-border">
                {picked.accounts.map((a, i) => (
                  <li key={i}>
                    <button type="button" className="min-h-11 w-full py-2 text-left t-small" onClick={() => apply(picked, a)}>
                      {accountLine(a)}
                    </button>
                  </li>
                ))}
              </ul>
            </>
          ) : (
            <>
              <label htmlFor="belo-contact-search" className="mb-1 block t-small font-semibold">
                Buscar por nombre
              </label>
              <input
                id="belo-contact-search"
                type="search"
                maxLength={60}
                className="min-h-12 w-full rounded-md border border-border-strong bg-surface px-3 t-body"
                value={search}
                onChange={(e) => setSearch(e.target.value)}
              />
              {list.kind === "loading" && <p className="mt-2 t-small text-muted">Buscando en tus contactos…</p>}
              {list.kind === "done" && list.status === "missing_permission" && (
                <div className="mt-2" role="status">
                  <p className="t-small">{CONTACTS_PERMISSION_MESSAGE}</p>
                  <ReconnectBelo className="mt-2" />
                </div>
              )}
              {list.kind === "done" && (list.status === "not_connected" || list.status === "reauth") && (
                <p className="mt-2 t-small" role="status">
                  Conecta tu belo desde el Panel para ver tus contactos.
                </p>
              )}
              {list.kind === "done" && list.status === "unavailable" && (
                <p className="mt-2 t-small" role="alert">
                  No pude leer tus contactos ahora. No se movió nada de tu dinero.
                </p>
              )}
              {list.kind === "done" && list.status === "ok" &&
                (list.contacts.length === 0 ? (
                  <p className="mt-2 t-small text-muted">{search ? "No encontré a nadie con ese nombre." : "Tu libreta de belo está vacía."}</p>
                ) : (
                  <ul className="mt-2 divide-y divide-border">
                    {list.contacts.map((c) => (
                      <li key={c.id}>
                        <button type="button" className="min-h-11 w-full py-2 text-left" onClick={() => void choose(c)}>
                          <span className="block t-small font-semibold">{c.name}</span>
                          <span className="block t-caption text-muted">
                            {c.accounts.length ? c.accounts.map(accountLine).join(" · ") : "Sin cuentas guardadas"}
                          </span>
                        </button>
                      </li>
                    ))}
                  </ul>
                ))}
            </>
          )}
        </div>
      )}
    </div>
  );
}
