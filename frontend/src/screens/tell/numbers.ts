// Lectura de los números que se teclean en «Cuéntame tu plan» (coma o punto decimal). Sin dependencias: se prueba con node:test.

export const num = (s: string): number => Number(s.trim().replace(",", "."));
export const isPositive = (s: string): boolean => s.trim() !== "" && Number.isFinite(num(s)) && num(s) > 0;
export const isPct = (s: string): boolean => isPositive(s) && num(s) <= 100;
/** Un porcentaje de 0 a 100 (el 0 vale: «no apartar nada del sobrante»). */
export const isShare = (s: string): boolean => s.trim() !== "" && Number.isFinite(num(s)) && num(s) >= 0 && num(s) <= 100;
export const isDay = (s: string): boolean => Number.isInteger(num(s)) && num(s) >= 1 && num(s) <= 28 && s.trim() !== "";
