declare global {
  interface Window {
    hospitalDesktop?: {
      platform: string;
      dispatchApiUrl?: string;
    };
  }
}

export function getApiBase(): string {
  return (
    localStorage.getItem("server_address") ||
    import.meta.env.VITE_DISPATCH_API_URL ||
    window.hospitalDesktop?.dispatchApiUrl ||
    "http://127.0.0.1:8081"
  ).replace(/\/$/, "");
}

export const setApiBase = (address: string) =>
  localStorage.setItem("server_address", address.trim().replace(/\/$/, ""));

const TOKEN_KEY = "dispatch_token";

export const getToken = () => localStorage.getItem(TOKEN_KEY) || "";
export const signOut = () => {
  localStorage.removeItem(TOKEN_KEY);
  window.dispatchEvent(new Event("signed-out"));
};

export async function login(username: string, password: string): Promise<void> {
  const res = await fetch(`${getApiBase()}/api/v1/auth/login`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ username, password })
  }).catch(() => {
    throw new Error("Cannot reach the dispatch server");
  });
  const data = await res.json();
  if (!res.ok) throw new Error(data.detail || `Sign in failed (${res.status})`);
  if (data.role !== "staff") throw new Error("This account is for the driver app");
  localStorage.setItem(TOKEN_KEY, data.token);
}

/** Sends the login token; an expired or removed account goes back to the sign-in screen. */
export async function request(path: string, body?: unknown): Promise<Response> {
  const res = await fetch(`${getApiBase()}${path}`, {
    method: body === undefined ? "GET" : "POST",
    headers: { "Content-Type": "application/json", Authorization: `Bearer ${getToken()}` },
    body: body === undefined ? undefined : JSON.stringify(body)
  });
  if (res.status === 401) signOut();
  return res;
}

export function getHospitalWsUrl(hospitalId: string): string {
  const base = getApiBase();
  const wsBase = base.replace(/^http/, "ws");
  return `${wsBase}/ws/hospital/${encodeURIComponent(hospitalId)}`;
}

const incidentPath = (id: string, action: string) =>
  `/api/v1/incidents/${encodeURIComponent(id)}/${action}`;

export async function updatePrepChecklist(incidentId: string, checklist: Record<string, boolean>): Promise<void> {
  const res = await request(incidentPath(incidentId, "prep-status"), { checklist, updated_by: "hospital_desktop" });
  if (!res.ok) throw new Error(`Readiness was not saved (${res.status})`);
}

export async function reassignAmbulance(incidentId: string, ambulanceId: string): Promise<void> {
  const res = await request(incidentPath(incidentId, "reassign"), {
    ambulance_id: ambulanceId,
    reason: "hospital_manual_override"
  });
  if (!res.ok) throw new Error(`Ambulance was not assigned (${res.status})`);
}

export async function triggerAllocation(incidentId: string): Promise<void> {
  const res = await request(incidentPath(incidentId, "allocate"), {});
  if (!res.ok) throw new Error(`Could not start dispatch (${res.status})`);
}
