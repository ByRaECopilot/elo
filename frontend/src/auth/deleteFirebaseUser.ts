import { GoogleAuthProvider, OAuthProvider, deleteUser, getAuth, reauthenticateWithPopup, signOut } from "firebase/auth";
import { getApps } from "firebase/app";

/** Firebase exige un inicio de sesión reciente (unos 5 min) para borrar el usuario; se pide antes, con margen. */
const RECENT_MS = 4 * 60 * 1000;

/**
 * Antes de borrar: si el inicio de sesión no es reciente y la cuenta es de Google o Apple, vuelve a pedirlo en una
 * ventana. Va al principio del clic porque el navegador solo deja abrir ventanas en respuesta directa a un gesto.
 * Devuelve false si la persona cerró la ventana: entonces no se borra nada.
 */
export async function reauthForDelete(): Promise<boolean> {
  if (getApps().length === 0) return true;
  const user = getAuth().currentUser;
  if (!user) return true;
  const last = Date.parse(user.metadata.lastSignInTime ?? "");
  if (Number.isFinite(last) && Date.now() - last < RECENT_MS) return true;
  const providerId = user.providerData[0]?.providerId;
  const provider =
    providerId === "google.com" ? new GoogleAuthProvider() : providerId === "apple.com" ? new OAuthProvider("apple.com") : null;
  if (!provider) return true; // correo y contraseña: se intenta igual; si Firebase lo rechaza, solo se cierra la sesión
  if (provider instanceof GoogleAuthProvider && user.email) provider.setCustomParameters({ login_hint: user.email });
  try {
    await reauthenticateWithPopup(user, provider);
    return true;
  } catch {
    return false;
  }
}

/**
 * Borra también el usuario de Firebase de esta persona. Si aun así Firebase lo rechaza, el usuario queda con la sesión
 * cerrada, sin datos nuestros detrás. Nunca lanza.
 */
export async function deleteFirebaseUser(): Promise<void> {
  if (getApps().length === 0) return;
  const auth = getAuth();
  try {
    if (auth.currentUser) await deleteUser(auth.currentUser);
  } catch {
    await signOut(auth).catch(() => {});
  }
}
