import { Session } from "./session";
import { AmbulanceStatus, AmbulanceUnit } from "./types";

export class SignedOut extends Error {}

async function call<T>(session: Session, path: string, body?: unknown): Promise<T> {
  const res = await fetch(`${session.apiBase}${path}`, {
    method: body === undefined ? "GET" : "POST",
    headers: { "Content-Type": "application/json", Authorization: `Bearer ${session.token}` },
    body: body === undefined ? undefined : JSON.stringify(body)
  });
  if (res.status === 401) throw new SignedOut("Sign in again");
  const data = await res.json().catch(() => ({}));
  if (!res.ok) throw new Error(data.detail || `Request failed (${res.status})`);
  return data as T;
}

export async function login(apiBase: string, username: string, password: string): Promise<Session> {
  const base = apiBase.trim().replace(/\/$/, "");
  const data = await call<{ token: string; role: string }>(
    { apiBase: base, token: "" },
    "/api/v1/auth/login",
    { username, password }
  ).catch((err) => {
    throw err instanceof SignedOut ? new Error("Wrong name or password") : err;
  });
  if (data.role !== "driver") throw new Error("This account is for the hospital desk");
  return { apiBase: base, token: data.token };
}

export const fetchMe = (s: Session) => call<{ ambulance: AmbulanceUnit }>(s, "/api/v1/auth/me");

export const savePushToken = (s: Session, push_token: string) =>
  call(s, "/api/v1/auth/push-token", { push_token });

export async function setDriverStatus(
  s: Session,
  ambulanceId: string,
  status: AmbulanceStatus,
  lat?: number,
  lng?: number
): Promise<AmbulanceUnit> {
  const body = { ambulance_id: ambulanceId, status, lat, lng };
  return (await call<{ ambulance: AmbulanceUnit }>(s, "/api/v1/driver/status", body)).ambulance;
}

export const sendLocation = (
  s: Session,
  ambulance_id: string,
  lat: number,
  lng: number,
  heading: number,
  speed_kmh: number
) => call(s, "/api/v1/driver/location", { ambulance_id, lat, lng, heading, speed_kmh });

export const respondToOffer = (s: Session, offerId: string, ambulance_id: string, decision: "ACCEPT" | "REJECT") =>
  call(s, `/api/v1/driver/dispatch/${encodeURIComponent(offerId)}/respond`, { ambulance_id, decision });

export const postTripStatus = (s: Session, ambulance_id: string, trip_status: string) =>
  call(s, "/api/v1/driver/trip-status", { ambulance_id, trip_status });
