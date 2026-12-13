import { AmbulanceStatus, AmbulanceUnit } from "./types";

export async function fetchFleet(apiBase: string): Promise<AmbulanceUnit[]> {
  const res = await fetch(`${apiBase.replace(/\/$/, "")}/api/v1/ambulances`);
  if (!res.ok) throw new Error(`Failed to fetch fleet (${res.status})`);
  const data = await res.json();
  return data.ambulances || [];
}

export async function setDriverStatus(
  apiBase: string,
  ambulanceId: string,
  status: AmbulanceStatus,
  lat?: number,
  lng?: number
): Promise<AmbulanceUnit> {
  const res = await fetch(`${apiBase.replace(/\/$/, "")}/api/v1/driver/status`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ ambulance_id: ambulanceId, status, lat, lng })
  });
  if (!res.ok) throw new Error(`Status update failed (${res.status})`);
  const data = await res.json();
  return data.ambulance;
}

export async function sendLocationHeartbeat(
  apiBase: string,
  ambulanceId: string,
  lat: number,
  lng: number,
  heading = 0,
  speedKmh = 0
): Promise<void> {
  await fetch(`${apiBase.replace(/\/$/, "")}/api/v1/driver/location`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      ambulance_id: ambulanceId,
      lat,
      lng,
      heading,
      speed_kmh: speedKmh
    })
  });
}

export async function respondToOffer(
  apiBase: string,
  offerId: string,
  ambulanceId: string,
  decision: "ACCEPT" | "REJECT"
): Promise<void> {
  const res = await fetch(
    `${apiBase.replace(/\/$/, "")}/api/v1/driver/dispatch/${encodeURIComponent(offerId)}/respond`,
    {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ ambulance_id: ambulanceId, decision })
    }
  );
  if (!res.ok) throw new Error(`Offer response failed (${res.status})`);
}

export async function postTripStatus(
  apiBase: string,
  ambulanceId: string,
  tripStatus: string,
  notes = ""
): Promise<void> {
  const res = await fetch(`${apiBase.replace(/\/$/, "")}/api/v1/driver/trip-status`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ ambulance_id: ambulanceId, trip_status: tripStatus, notes })
  });
  if (!res.ok) throw new Error(`Trip status failed (${res.status})`);
}
