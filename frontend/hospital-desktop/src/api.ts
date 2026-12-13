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
    import.meta.env.VITE_DISPATCH_API_URL ||
    window.hospitalDesktop?.dispatchApiUrl ||
    "http://127.0.0.1:8081"
  ).replace(/\/$/, "");
}

export function getHospitalWsUrl(hospitalId: string): string {
  const base = getApiBase();
  const wsBase = base.replace(/^http/, "ws");
  return `${wsBase}/ws/hospital/${encodeURIComponent(hospitalId)}`;
}

export async function updatePrepChecklist(
  incidentId: string,
  checklist: Record<string, boolean>
): Promise<void> {
  const res = await fetch(`${getApiBase()}/api/v1/incidents/${encodeURIComponent(incidentId)}/prep-status`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ checklist, updated_by: "hospital_desktop" })
  });
  if (!res.ok) throw new Error(`Prep update failed (${res.status})`);
}

export async function reassignAmbulance(
  incidentId: string,
  ambulanceId: string,
  reason = "hospital_manual_override"
): Promise<void> {
  const res = await fetch(`${getApiBase()}/api/v1/incidents/${encodeURIComponent(incidentId)}/reassign`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ ambulance_id: ambulanceId, reason })
  });
  if (!res.ok) throw new Error(`Reassign failed (${res.status})`);
}

export async function triggerAllocation(incidentId: string): Promise<void> {
  const res = await fetch(`${getApiBase()}/api/v1/incidents/${encodeURIComponent(incidentId)}/allocate`, {
    method: "POST"
  });
  if (!res.ok) throw new Error(`Allocate failed (${res.status})`);
}
