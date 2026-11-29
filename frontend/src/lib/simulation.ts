// Visibilidad de las pestañas que dependen del tipo de sesión: «Simulación» (solo la demo) y «Configuración» (solo cuentas reales).
import type { SessionKind } from "../api/types";

/**
 * Interruptor único de la pestaña. En `false` desaparece de la barra y la ruta #/simulacion redirige al Panel, sin tocar
 * nada más. Es una constante de compilación (el frontend no recibe flags en runtime): apagarla exige reconstruir.
 */
export const SIMULATION_TAB_ENABLED = true;

/** ¿Es la demo de Lucía? Es la única sesión con datos de ejemplo y controles de simulación. */
export function isDemoSession(kind: SessionKind | null | undefined): boolean {
  return kind === "demo";
}

/** ¿Se ofrece la pestaña «Simulación»? Solo con el interruptor encendido y en la demo; ninguna cuenta real la ve. */
export function showsSimulationTab(kind: SessionKind | null | undefined, enabled: boolean = SIMULATION_TAB_ENABLED): boolean {
  return enabled && isDemoSession(kind);
}

/** ¿Se ofrece la pestaña «Configuración»? Solo a cuentas reales (Google, Apple, correo); la demo conserva «Simulación». */
export function showsSettingsTab(kind: SessionKind | null | undefined): boolean {
  return kind === "owner";
}
