import { Landmark } from "lucide-react";
import { useState } from "react";
import { api, ApiError } from "../api";
import { Button } from "./Button";
import { useToast } from "./Toast";

/** Vuelve a pedir la conexión de solo lectura: belo mostrará los permisos nuevos (contactos y direcciones de depósito). */
export function ReconnectBelo({ className = "" }: { className?: string }) {
  const toast = useToast();
  const [working, setWorking] = useState(false);

  async function reconnect() {
    if (working) return;
    setWorking(true);
    try {
      const { url } = await api.beloConnect();
      window.location.assign(url);
    } catch (e) {
      toast(
        e instanceof ApiError && e.code === "BELO_SITE_NOT_ENABLED"
          ? "belo todavía no habilita este sitio para la conexión directa."
          : "No pude abrir belo ahora. Intenta de nuevo en un momento.",
      );
      setWorking(false);
    }
  }

  return (
    <Button compact className={className} icon={<Landmark size={16} aria-hidden />} loading={working} loadingText="Abriendo belo…" onClick={() => void reconnect()}>
      Reconectar belo
    </Button>
  );
}
