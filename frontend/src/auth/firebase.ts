// Firebase Auth en el navegador: solo identidad. El backend verifica el ID token y emite su propia cookie de sesión.
import { initializeApp } from "firebase/app";
import {
  createUserWithEmailAndPassword,
  getAuth,
  GoogleAuthProvider,
  OAuthProvider,
  onAuthStateChanged,
  sendPasswordResetEmail,
  signInWithEmailAndPassword,
  signInWithPopup,
  signOut,
  type Auth,
  type User,
} from "firebase/auth";
import { USE_FIXTURES } from "../api";

const env = import.meta.env;
const config = {
  apiKey: env.VITE_FIREBASE_API_KEY as string | undefined,
  authDomain: env.VITE_FIREBASE_AUTH_DOMAIN as string | undefined,
  projectId: env.VITE_FIREBASE_PROJECT_ID as string | undefined,
  appId: env.VITE_FIREBASE_APP_ID as string | undefined,
};

/** Sin la config pública de Firebase (o en modo fixtures) no hay inicio de sesión: la app entra directo a la demo. */
export const authEnabled = !USE_FIXTURES && Object.values(config).every(Boolean);
/** Sign in with Apple: el código está, el botón solo aparece con VITE_APPLE_ENABLED=1 (tras el deploy con dominio fijo). */
export const appleEnabled = authEnabled && env.VITE_APPLE_ENABLED === "1";

let auth: Auth | null = null;
function getFirebaseAuth(): Auth {
  if (!auth) {
    auth = getAuth(initializeApp(config as Record<string, string>));
    auth.languageCode = "es";
  }
  return auth;
}

/** Error de una acción de la persona, ya en español y listo para mostrar. */
export class AuthFlowError extends Error {}

const MESSAGES: Record<string, string> = {
  "auth/invalid-credential": "Correo o contraseña incorrectos.",
  "auth/wrong-password": "Correo o contraseña incorrectos.",
  "auth/user-not-found": "Correo o contraseña incorrectos.",
  "auth/invalid-email": "Escribe un correo válido.",
  "auth/missing-password": "Escribe tu contraseña.",
  "auth/email-already-in-use": "Ya existe una cuenta con ese correo. Entra con ella o recupera tu contraseña.",
  "auth/weak-password": "La contraseña debe tener al menos 6 caracteres.",
  "auth/too-many-requests": "Demasiados intentos. Espera unos minutos y vuelve a probar.",
  "auth/network-request-failed": "Sin conexión. Revisa tu internet y vuelve a intentar.",
  "auth/popup-blocked": "Tu navegador bloqueó la ventana de acceso. Permítela y vuelve a intentar.",
  "auth/unauthorized-domain": "Este sitio aún no está autorizado para iniciar sesión.",
  "auth/operation-not-allowed": "Este método de acceso todavía no está disponible.",
  "auth/user-disabled": "Esta cuenta está desactivada.",
  "auth/account-exists-with-different-credential": "Ya existe una cuenta con ese correo. Entra con el método que usaste antes.",
};
const SILENT = new Set(["auth/popup-closed-by-user", "auth/cancelled-popup-request", "auth/user-cancelled"]);

function wrap(e: unknown): void {
  const code = (e as { code?: string })?.code ?? "";
  if (SILENT.has(code)) return;
  throw new AuthFlowError(MESSAGES[code] ?? "No pude completar el acceso. Intenta de nuevo.");
}

async function run(fn: () => Promise<unknown>): Promise<boolean> {
  try {
    await fn();
    return true;
  } catch (e) {
    wrap(e);
    return false;
  }
}

/** Cada método devuelve false si la persona cerró la ventana sin elegir; lanza `AuthFlowError` si falla. */
/** `select_account` hace que Google muestre siempre la lista de cuentas: sin él entra solo con la última usada y no
 *  hay forma de cambiar de cuenta. */
export const signInWithGoogle = () =>
  run(() => {
    const p = new GoogleAuthProvider();
    p.setCustomParameters({ prompt: "select_account" });
    return signInWithPopup(getFirebaseAuth(), p);
  });
export const signInWithApple = () =>
  run(() => {
    const p = new OAuthProvider("apple.com");
    p.addScope("email");
    p.addScope("name");
    return signInWithPopup(getFirebaseAuth(), p);
  });
export const signInWithEmail = (email: string, password: string) =>
  run(() => signInWithEmailAndPassword(getFirebaseAuth(), email.trim(), password));
export const signUpWithEmail = (email: string, password: string) =>
  run(() => createUserWithEmailAndPassword(getFirebaseAuth(), email.trim(), password));
/** Firebase responde igual exista o no la cuenta (no revela quién tiene cuenta). */
export const sendReset = (email: string) => run(() => sendPasswordResetEmail(getFirebaseAuth(), email.trim()));
export const firebaseSignOut = () => (auth ? signOut(auth) : Promise.resolve());

/** El usuario que Firebase restaura del almacenamiento del navegador (null si no hay ninguno). */
export function restoredUser(): Promise<User | null> {
  const a = getFirebaseAuth();
  return new Promise((resolve) => {
    const off = onAuthStateChanged(a, (u) => {
      off();
      resolve(u);
    });
  });
}

export async function idToken(): Promise<string | null> {
  const u = auth?.currentUser ?? (await restoredUser());
  return u ? u.getIdToken() : null;
}

export const currentEmail = () => auth?.currentUser?.email ?? null;
