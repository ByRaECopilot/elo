import { Copy, TriangleAlert } from "lucide-react";
import type { ShortfallNotice } from "../api/types";
import { Button } from "./Button";
import { useToast } from "./Toast";

/**
 * Aviso de faltante en el Panel: un pago vence antes del próximo cobro esperado y lo libre no alcanza.
 * Las opciones son solo texto: ninguna mueve dinero ni se ejecuta sin tu OK. El mensaje al cliente se copia; Elo no lo envía.
 */
export function ShortfallCard({ notices }: { notices: ShortfallNotice[] }) {
  const toast = useToast();
  if (notices.length === 0) return null;

  async function copy(text: string) {
    try {
      await navigator.clipboard.writeText(text);
      toast("Mensaje copiado.");
    } catch {
      toast("No pude copiar. Selecciona el mensaje y cópialo a mano.");
    }
  }

  return (
    <div className="mb-4 space-y-3">
      {notices.map((n) => (
        <section
          key={n.key}
          aria-label="Aviso de faltante"
          role="status"
          className="rounded-lg border border-visto-bd bg-visto-bg p-4 shadow-card md:p-5 anim-rise"
        >
          <h2 className="t-h3 flex items-start gap-2 text-visto">
            <TriangleAlert size={20} className="mt-0.5 shrink-0" aria-hidden /> {n.headline}
          </h2>
          <p className="mt-1 t-small text-text">{n.detail}</p>
          <p className="mt-3 t-small font-semibold text-text">Qué puedes hacer · nada se mueve sin tu OK</p>
          <ul className="mt-1 divide-y divide-visto-bd">
            {n.options.map((o) => (
              <li key={o.key} className="py-2 t-small text-text">
                <span className="block font-medium">{o.title}</span>
                <span className="block text-muted">{o.detail}</span>
                {o.draft && (
                  <Button compact className="mt-2" icon={<Copy size={16} aria-hidden />} onClick={() => void copy(o.draft!)}>
                    Copiar mensaje
                  </Button>
                )}
              </li>
            ))}
          </ul>
        </section>
      ))}
    </div>
  );
}
