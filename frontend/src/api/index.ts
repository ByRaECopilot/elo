import { fixtureApi } from "./fixtures";
import { httpApi } from "./http";
import type { Api } from "./api";

/** Por defecto llama a la API real. VITE_USE_FIXTURES=1 activa los datos de Lucía (spec §2) sin backend. */
export const USE_FIXTURES = import.meta.env.VITE_USE_FIXTURES === "1";
export const api: Api = USE_FIXTURES ? fixtureApi : httpApi;
export { ApiError } from "./http";
