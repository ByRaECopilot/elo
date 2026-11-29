import type {
  AppState,
  AssistantView,
  RunNowResult,
  Beneficiary,
  ApprovalDecision,
  CollectionView,
  CutRun,
  DemoPayer,
  Destination,
  DestinationKind,
  ExpenseCategory,
  ExpensesView,
  ExpenseView,
  Intent,
  Mandate,
  MandateDraft,
  MandateRules,
  MandateView,
  MonthInSimple,
  OrderReply,
  NextCut,
  OnboardingSave,
  OnboardingView,
  PeriodView,
  BagNight,
  BagRule,
  BagView,
  BeloContactRead,
  BeloContactsRead,
  BeloDepositsRead,
  BeloAccount,
  BeloSummary,
  BeloWriteStatus,
  BeloTxRead,
  VaultMove,
  VaultMovesOverview,
  VaultOption,
  SessionKind,
  TelegramInvite,
} from "./types";

/** Superficie que consume la UI. La implementan el cliente real (http.ts) y las fixtures. */
export interface Api {
  mode: "real" | "fixtures";
  bootSession(): Promise<void>;
  /** Tipo de la sesión abierta en esta pestaña (null si aún no hay). */
  sessionKind(): SessionKind | null;
  /** Espacio de ejemplo (Lucía) nuevo para este visitante. */
  enterDemo(): Promise<void>;
  /** Canjea el ID token de Firebase por la sesión del espacio de esa cuenta. */
  loginWithFirebase(idToken: string): Promise<void>;
  logout(): Promise<void>;
  resetSession(): Promise<void>;
  getState(): Promise<AppState>;
  getPeriod(): Promise<PeriodView>;
  getFeed(limit?: number): Promise<Intent[]>;
  getCut(id: string): Promise<CutRun>;
  getMandate(): Promise<MandateView>;
  getSummary(month?: string): Promise<MonthInSimple>;
  /** Solo proveedor simulado. No corre ningún corte. */
  demoCollection(req: {
    payer: DemoPayer;
    amount_minor?: number;
    client_request_id: string;
  }): Promise<{ movement_external_id: string; collection: CollectionView; period: PeriodView }>;
  getExpenses(month?: string): Promise<ExpensesView>;
  /** Corrige la categoría y/o el detalle de un pago de belo. Lo que no se manda no se toca; `note: null` lo quita. */
  labelExpense(id: string, body: { category?: ExpenseCategory; note?: string | null }): Promise<ExpenseView>;
  /** Solo proveedor simulado: el cobro esperado pasa a llegar unos días DESPUÉS del próximo pago (409 si no hay pago próximo). */
  demoLateCollection(): Promise<{ expected_collection: { label: string; expected_on: string }; period: PeriodView }>;
  /** Solo proveedor simulado: una compra nueva con la tarjeta en la actividad de la cuenta (necesita saldo). */
  demoCardPurchase(): Promise<{ expenses: ExpenseView[] }>;
  /**
   * Solo proveedor simulado. `in_seconds` 10..3600. En un espacio demo sin cobros por repartir, el servidor
   * simula primero el cobro del cliente y lo devuelve en `collection`.
   */
  demoCut(inSeconds?: number): Promise<{ next_cut: NextCut; collection?: CollectionView }>;
  /** `acceptance`: la frase escrita que exige aprobar una transferencia real a otra cuenta (`Intent.transfer_acceptance`). */
  decide(approvalId: string, decision: ApprovalDecision, acceptance?: string): Promise<Intent>;
  /** «Repartir ahora»: el mismo corte del plan, ya. Solo una cuenta real con plan firmado. Con «Asistente activo» exige `accept_text`. */
  runCutNow(acceptText?: string | null): Promise<RunNowResult>;
  getAssistant(): Promise<AssistantView>;
  /** Encender exige `accept_text` («Acepto transferir XXX USDT a otras cuentas»); apagar no pide nada. */
  setAssistant(active: boolean, acceptText?: string | null): Promise<AssistantView>;
  /** «Pídele algo a Elo»: una orden en tus palabras (escrita o dictada). Arma el pago y pide el OK; nunca envía. */
  placeOrder(text: string): Promise<OrderReply>;
  setPaused(paused: boolean): Promise<AppState>;
  draftMandate(text: string, signal?: AbortSignal): Promise<MandateDraft>;
  /** Registra a alguien a quien apoyas (sin cuenta aún). */
  createBeneficiary(body: { display_name: string; relationship: string }): Promise<Beneficiary>;
  /** Registra un pago propio (`biller`) o la cuenta de un beneficiario (con su palabra secreta, dicha por llamada). */
  createDestination(body: {
    kind: DestinationKind;
    address: string;
    label: string;
    beneficiary_id?: string;
    secret_word?: string;
    secret_shared_by_call?: boolean;
  }): Promise<{ destination: Destination; instructions: string }>;
  /** Link de Telegram para vincular el chat de quien usa la cuenta (409 TELEGRAM_DISABLED si el bot está apagado). */
  ownerInvite(): Promise<TelegramInvite>;
  /** Desvincula el Telegram de la dueña de este espacio (solo cuentas reales; la demo recibe 403). Idempotente. */
  telegramDisconnect(): Promise<void>;
  /** Solo cuentas owner (404 en la demo o con la función apagada). Lectura de belo; nunca devuelve tokens. */
  beloSummary(): Promise<BeloSummary>;
  /** Estado del vínculo con belo y a qué cuenta (belotag si belo lo da). Nunca 404: `unavailable` si el servidor o la cuenta no ofrecen belo. */
  beloAccount(): Promise<BeloAccount>;
  /** URL de autorización de belo. `direct`: se navega y belo vuelve solo. `paste`: se abre en otra pestaña y la persona pega la dirección de vuelta (`beloPaste`). */
  beloConnect(): Promise<{ url: string; mode: "direct" | "paste"; read_only: boolean }>;
  /** Vincula la cuenta con la dirección de vuelta copiada de belo. Errores con códigos `BELO_PASTE_*`. */
  beloPaste(url: string): Promise<void>;
  beloDisconnect(): Promise<void>;
  /** Permiso de ESCRITURA (aparte del de lectura). 404 si la cuenta no lo ve; nunca devuelve tokens. */
  beloWriteStatus(): Promise<BeloWriteStatus>;
  /**
   * URL de autorización con el scope mínimo. `paste`: se abre en otra pestaña y la persona pega la dirección de vuelta
   * (`beloWritePaste`). `direct`: se navega a belo y vuelve solo al dominio de Elo (`?belo=write_ok|write_error`).
   */
  beloWriteConnect(): Promise<{ url: string; mode: "paste" | "direct"; scope: string[] }>;
  /** Guarda el permiso con la dirección de vuelta copiada de belo. Errores `BELO_PASTE_*` y `BELO_WRITE_*`. */
  beloWritePaste(url: string): Promise<{ linked: boolean; scope: string[] }>;
  /** Borra el token de escritura de Elo; `also_in_belo` dice cómo quitarlo también en belo. */
  beloWriteRevoke(): Promise<{ linked: false; had_token: boolean; also_in_belo: string }>;
  /** Libreta de belo (hasta 30; `search` filtra por nombre). Solo owner con vínculo; sin permiso responde `missing_permission`. */
  beloContacts(search?: string): Promise<BeloContactsRead>;
  /** Un contacto con sus cuentas completas, para rellenar «Nueva persona». */
  beloContact(id: string): Promise<BeloContactRead>;
  /** Direcciones para cobrar en belo (USDT y USDC, una por red). */
  beloDepositAddresses(): Promise<BeloDepositsRead>;
  /** Detalle y estado actual de un movimiento real. */
  beloTransaction(id: string): Promise<BeloTxRead>;
  /** Bolsa para Elo: lo fijado, el estado y lo que hizo cada noche. */
  getBag(): Promise<BagView>;
  /** Fija la bolsa (firma una versión nueva del plan). */
  saveBag(rule: Omit<BagRule, "start_vault"> & { start_vault?: string | null }): Promise<BagView>;
  removeBag(): Promise<BagView>;
  setBagPaused(paused: boolean): Promise<BagView>;
  /** Solo proveedor simulado: corre la noche de Elo en el acto y devuelve el reporte de la mañana. */
  demoBagNight(): Promise<BagNight>;
  /** Avance y borrador del onboarding (no llama a belo). */
  getOnboarding(): Promise<OnboardingView>;
  /** Guarda el borrador ENTERO sobre `base_revision` (409 ONBOARDING_REVISION_CONFLICT si otra pestaña guardó antes; 409 ONBOARDING_COMPLETED si ya hay plan firmado). */
  saveOnboarding(body: OnboardingSave): Promise<OnboardingView>;
  saveMandate(body: { base_version: number; rules: MandateRules; acknowledged_warnings: string[] }): Promise<Mandate>;
  /** Mover el ahorro a una alcancía real. Solo la cuenta owner habilitada: 404 en la demo o con la función apagada. */
  vaultMoves(): Promise<VaultMovesOverview>;
  vaultMoveVaults(): Promise<VaultOption[]>;
  vaultMovePin(vaultRef: string): Promise<VaultOption[]>;
  vaultMovePropose(sourceIntentId: string): Promise<VaultMove>;
  /** Firma 1: aprueba EXACTAMENTE la propuesta que se vio (su hash). El monto y la alcancía no viajan desde aquí. */
  vaultMoveDecide(id: string, decision: "approve" | "reject", proposalSha256: string): Promise<VaultMove>;
  /** Firma 2 (variante A): el código del correo. Viaja una vez y no se guarda. */
  vaultMoveCode(id: string, code: string): Promise<VaultMove>;
  vaultMove(id: string): Promise<VaultMove>;
}
