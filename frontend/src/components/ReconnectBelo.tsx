import { Landmark } from "lucide-react";
import { useBeloConnect } from "./BeloConnect";
import { Button } from "./Button";

/** Vuelve a pedir la conexión de solo lectura: belo mostrará los permisos nuevos (contactos y direcciones de depósito). */
export function ReconnectBelo({ className = "" }: { className?: string }) {
  const { connect, working, sheet } = useBeloConnect();

  return (
    <>
      <Button compact className={className} icon={<Landmark size={16} aria-hidden />} loading={working} loadingText="Abriendo belo…" onClick={() => void connect()}>
        Reconectar belo
      </Button>
      {sheet}
    </>
  );
}
