import * as SecureStore from "expo-secure-store";

export interface Session {
  apiBase: string;
  token: string;
}

// Readable after the first unlock, so location updates keep working with the screen locked.
const OPTIONS = { keychainAccessible: SecureStore.AFTER_FIRST_UNLOCK };

export async function loadSession(): Promise<Session | null> {
  const raw = await SecureStore.getItemAsync("session", OPTIONS);
  return raw ? (JSON.parse(raw) as Session) : null;
}

export async function saveSession(session: Session | null): Promise<void> {
  if (session) await SecureStore.setItemAsync("session", JSON.stringify(session), OPTIONS);
  else await SecureStore.deleteItemAsync("session", OPTIONS);
}
