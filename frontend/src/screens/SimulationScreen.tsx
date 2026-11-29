import { DemoGuide } from "../components/Narrator";
import { PageHeader, Screen } from "../components/Shell";

/** Pestaña «Simulación»: la tarjeta de la demo (cobros, corte, compra y orden de prueba) en su propia pantalla. */
export function SimulationScreen() {
  return (
    <Screen>
      <PageHeader title="Simulación" subtitle="Prueba a Elo con cobros y cortes simulados." />
      <DemoGuide />
    </Screen>
  );
}
