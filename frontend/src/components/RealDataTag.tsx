import { Landmark } from "lucide-react";
import type { DataSource } from "../api/types";

/** Etiqueta visible cuando lo que se ve sale de la cuenta real de belo (solo lectura), no del simulador. */
export function RealDataTag({ source, className = "" }: { source: DataSource; className?: string }) {
  if (source !== "belo_real") return null;
  return (
    <span
      className={`inline-flex h-6 items-center gap-1 rounded-full border border-auto-bd bg-auto-bg px-2 t-caption font-semibold text-auto whitespace-nowrap ${className}`}
    >
      <Landmark size={14} aria-hidden />
      Datos reales de belo
    </span>
  );
}

/** El aviso que acompaña a toda cifra repartida con datos reales: el vínculo es de solo lectura. */
export const PROPOSAL_NOTE = "Elo propone; todavía no mueve dinero en tu belo.";
