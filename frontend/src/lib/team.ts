/** «Tu equipo»: un colaborador es un destinatario cuyo «Quién es para ti» dice colaborador (mismo criterio que el servidor). */
const TEAM_ROLES = new Set(["colaborador", "colaboradora", "colaborador/a", "equipo", "mi equipo", "tu equipo"]);

/** Minúsculas, sin tildes y con espacios simples: para comparar lo que escribió la persona con lo registrado. */
export const fold = (text: string) =>
  text
    .toLowerCase()
    .normalize("NFKD")
    .replace(/[̀-ͯ]/g, "")
    .trim()
    .replace(/\s+/g, " ");

export const isTeamRole = (relationship: string | null | undefined): boolean =>
  !!relationship && TEAM_ROLES.has(fold(relationship));

/** Propósito de todo pago al equipo. */
export const TEAM_PURPOSE = "proyecto";
