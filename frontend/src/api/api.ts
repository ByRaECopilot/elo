import type {
  AppState,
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
  NextCut,
  PeriodView,
  BeloContactRead,
  BeloContactsRead,
  BeloDepositsRead,
  BeloSummary,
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
  decide(approvalId: string, decision: ApprovalDecision): Promise<Intent>;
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
  /** Solo cuentas owner (404 en la demo o con la función apagada). Lectura de belo; nunca devuelve tokens. */
  beloSummary(): Promise<BeloSummary>;
  /** URL de autorización de belo a la que hay que navegar. */
  beloConnect(): Promise<{ url: string }>;
  beloDisconnect(): Promise<void>;
  /** Libreta de belo (hasta 30; `search` filtra por nombre). Solo owner con vínculo; sin permiso responde `missing_permission`. */
  beloContacts(search?: string): Promise<BeloContactsRead>;
  /** Un contacto con sus cuentas completas, para rellenar «Nueva persona». */
  beloContact(id: string): Promise<BeloContactRead>;
  /** Direcciones para cobrar en belo (USDT y USDC, una por red). */
  beloDepositAddresses(): Promise<BeloDepositsRead>;
  /** Detalle y estado actual de un movimiento real. */
  beloTransaction(id: string): Promise<BeloTxRead>;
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
