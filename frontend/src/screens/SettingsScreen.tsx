import { LogOut, ShieldCheck, User } from "lucide-react";
import { useState } from "react";
import { useAuth } from "../auth/AuthContext";
import { BeloSettingsCard } from "../components/BeloSettingsCard";
import { Button } from "../components/Button";
import { DeleteAccountCard } from "../components/DeleteAccountCard";
import { PageHeader, Screen } from "../components/Shell";
import { TelegramCard } from "../components/TelegramCard";

/** Pestaña «Configuración» (cuentas reales): belo y su permiso para operar, Telegram y la cuenta, en tarjetas. */
export function SettingsScreen() {
  const { email, signOut } = useAuth();
  const [leaving, setLeaving] = useState(false);
  return (
    <Screen>
      <PageHeader title="Configuración" />
      <div className="space-y-4">
        <BeloSettingsCard />
        <TelegramCard />
        <section aria-label="Tu cuenta" className="rounded-lg border border-border bg-surface p-4 shadow-card md:p-5">
          <h2 className="t-h3 flex items-center gap-2">
            <User size={20} aria-hidden className="text-muted" /> Tu cuenta
          </h2>
          {email && <p className="mt-2 break-all t-small">{email}</p>}
          <Button
            className="mt-3"
            icon={<LogOut size={16} aria-hidden />}
            loading={leaving}
            loadingText="Saliendo…"
            onClick={() => {
              setLeaving(true);
              void signOut();
            }}
          >
            Cerrar sesión
          </Button>
          <Button
            className="mt-3 sm:ml-3"
            icon={<ShieldCheck size={16} aria-hidden />}
            onClick={() => {
              location.hash = "#/privacidad";
            }}
          >
            Privacidad y términos
          </Button>
        </section>
        <DeleteAccountCard />
      </div>
    </Screen>
  );
}
