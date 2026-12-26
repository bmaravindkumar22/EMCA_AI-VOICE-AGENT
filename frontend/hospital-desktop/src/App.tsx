import React, { useEffect, useMemo, useRef, useState } from "react";
import {
  getHospitalWsUrl,
  getToken,
  request,
  signOut,
  reassignAmbulance,
  triggerAllocation,
  updatePrepChecklist
} from "./api";
import ambulanceArt from "./assets/ambulance.svg";
import { FleetMap } from "./components/FleetMap";
import { Ambulance, DispatchAlert, Hospital, Incident, Tracking, TranscriptEntry } from "./types";

const SEVERITY_LABEL: Record<string, string> = {
  CRITICAL: "Critical",
  URGENT: "Urgent",
  MODERATE: "Moderate",
  UNKNOWN: "Not assessed"
};

const CALLER_STATE: Record<string, string> = {
  HIGH_PANIC: "Caller is panicking",
  URGENT_STRESSED: "Caller is stressed",
  CALM_FOCUSED: "Caller is calm",
  SHOCK_SILENT: "Caller has gone quiet"
};

const CHECKLIST: Array<[string, string]> = [
  ["bed_assigned", "Bed assigned"],
  ["trauma_team_notified", "Trauma team told"],
  ["equipment_ready", "Airway, blood and CT ready"]
];

const TRIP: Array<[Tracking["stage"], string]> = [
  ["on_the_way", "On the way"],
  ["arrived", "At patient"],
  ["to_hospital", "To hospital"],
  ["done", "Handed over"]
];

/** "EN_ROUTE_SCENE" -> "En route scene" */
function words(value: string | null | undefined): string {
  if (!value || value === "UNKNOWN") return "Unknown";
  const text = value.replace(/_/g, " ").toLowerCase();
  return text.charAt(0).toUpperCase() + text.slice(1);
}

function minutes(seconds: number): number {
  return Math.max(1, Math.round(seconds / 60));
}

/** "+919840099108" -> "+91 98400 99108" */
function phone(value: string): string {
  return value.replace(/^\+91(\d{5})(\d{5})$/, "+91 $1 $2");
}

function ago(iso: string, now: number): string {
  const mins = Math.max(0, Math.floor((now - Date.parse(iso)) / 60000));
  if (mins < 1) return "just now";
  return mins < 60 ? `${mins} min ago` : `${Math.floor(mins / 60)} h ${mins % 60} min ago`;
}

const SEVERITY_RANK: Record<string, number> = {
  CRITICAL: 0,
  URGENT: 1,
  MODERATE: 2,
  UNKNOWN: 3
};

function playChime(kind: "critical" | "alarm") {
  try {
    const ctx = new AudioContext();
    const osc = ctx.createOscillator();
    const gain = ctx.createGain();
    osc.type = kind === "alarm" ? "sawtooth" : "sine";
    osc.frequency.value = kind === "alarm" ? 880 : 660;
    gain.gain.setValueAtTime(0.08, ctx.currentTime);
    gain.gain.exponentialRampToValueAtTime(0.001, ctx.currentTime + 0.35);
    osc.connect(gain);
    gain.connect(ctx.destination);
    osc.start();
    osc.stop(ctx.currentTime + 0.36);
  } catch (err) {
    console.error("Alert sound failed", err);
  }
}

export function App() {
  const [hospitalId] = useState("all");
  const [wsConnected, setWsConnected] = useState(false);
  const [hospitals, setHospitals] = useState<Hospital[]>([]);
  const [ambulances, setAmbulances] = useState<Ambulance[]>([]);
  const [incidents, setIncidents] = useState<Incident[]>([]);
  const [transcripts, setTranscripts] = useState<Record<string, TranscriptEntry[]>>({});
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [alerts, setAlerts] = useState<DispatchAlert[]>([]);
  const [reassignTarget, setReassignTarget] = useState("");
  const [actionMsg, setActionMsg] = useState("");
  const [now, setNow] = useState(Date.now());

  useEffect(() => {
    const timer = window.setInterval(() => setNow(Date.now()), 1000);
    return () => window.clearInterval(timer);
  }, []);
  const wsRef = useRef<WebSocket | null>(null);

  useEffect(() => {
    let closed = false;
    let retryTimer: number | undefined;

    function connect() {
      if (closed) return;
      const ws = new WebSocket(getHospitalWsUrl(hospitalId), ["bearer", getToken()]);
      wsRef.current = ws;

      ws.onopen = () => setWsConnected(true);
      ws.onerror = () => console.error("Dispatch connection error", ws.url);
      ws.onclose = () => {
        setWsConnected(false);
        // A refused login looks like any other close to the browser, so ask.
        if (!closed) request("/api/v1/auth/me").catch((err) => console.error(err));
        if (!closed) retryTimer = window.setTimeout(connect, 2000);
      };

      ws.onmessage = (ev) => {
        const msg = JSON.parse(ev.data);
        const type = msg.event_type as string;
        const p = msg.payload || {};

        if (type === "hospital.snapshot") {
          setHospitals(p.hospitals || []);
          setAmbulances(p.ambulances || []);
          const list: Incident[] = p.incidents || [];
          setIncidents(list);
          setTranscripts(p.transcripts || {});
          if (list.length > 0) setSelectedId((prev) => prev || list[0].id);
        } else if (type === "incident.created") {
          const inc = p as Incident;
          setIncidents((prev) => [inc, ...prev.filter((i) => i.id !== inc.id)]);
          setSelectedId((prev) => prev || inc.id);
        } else if (type === "incident.triage_updated") {
          const inc = p as Incident;
          if (inc.triage_severity === "CRITICAL") playChime("critical");
          setIncidents((prev) => prev.map((i) => (i.id === inc.id ? inc : i)));
        } else if (type === "incident.emotion_updated") {
          setIncidents((prev) =>
            prev.map((i) =>
              i.id === p.incident_id
                ? { ...i, emotion_state: p.emotion_state, emotion_score: p.emotion_score }
                : i
            )
          );
        } else if (type === "incident.location_locked") {
          setIncidents((prev) =>
            prev.map((i) =>
              i.id === p.incident_id
                ? {
                    ...i,
                    lat: p.lat,
                    lng: p.lng,
                    location_accuracy_m: p.accuracy_m,
                    address_text: p.address_text,
                    location_status: p.location_status,
                    status: "DISPATCHING"
                  }
                : i
            )
          );
        } else if (type === "incident.prep_updated") {
          setIncidents((prev) =>
            prev.map((i) =>
              i.id === p.incident_id ? { ...i, prep_checklist: p.prep_checklist } : i
            )
          );
        } else if (type === "transcript.delta") {
          const entry = p as TranscriptEntry;
          setTranscripts((prev) => ({
            ...prev,
            [entry.incident_id]: [...(prev[entry.incident_id] || []), entry]
          }));
        } else if (type === "ambulance.assigned") {
          setIncidents((prev) =>
            prev.map((i) =>
              i.id === p.incident_id
                ? {
                    ...i,
                    assigned_ambulance_id: p.ambulance_id,
                    estimated_eta_seconds: p.eta_seconds,
                    status: "AMBULANCE_EN_ROUTE"
                  }
                : i
            )
          );
          setAmbulances((prev) =>
            prev.map((a) => (a.id === p.ambulance_id ? { ...a, status: "DISPATCHED" } : a))
          );
        } else if (type === "ambulance.location_tick") {
          setAmbulances((prev) =>
            prev.map((a) =>
              a.id === p.ambulance_id
                ? { ...a, lat: p.lat, lng: p.lng, heading: p.heading, speed_kmh: p.speed_kmh, status: p.status }
                : a
            )
          );
        } else if (type === "ambulance.status_updated") {
          const updated = p as Ambulance;
          setAmbulances((prev) => prev.map((a) => (a.id === updated.id ? updated : a)));
        } else if (type === "trip.status_updated") {
          if (p.incident_id && p.incident_status) {
            setIncidents((prev) =>
              prev.map((i) => (i.id === p.incident_id ? { ...i, status: p.incident_status } : i))
            );
          }
          if (p.ambulance_id && p.ambulance_status) {
            setAmbulances((prev) =>
              prev.map((a) => (a.id === p.ambulance_id ? { ...a, status: p.ambulance_status } : a))
            );
          }
        } else if (type === "dispatch.manual_intervention_required") {
          playChime("alarm");
          setAlerts((prev) => [
            {
              incident_id: p.incident_id,
              call_sid: p.call_sid,
              reason: p.reason,
              timestamp: msg.timestamp || new Date().toISOString()
            },
            ...prev.slice(0, 4)
          ]);
        }
      };
    }

    connect();
    return () => {
      closed = true;
      if (retryTimer) window.clearTimeout(retryTimer);
      wsRef.current?.close();
    };
  }, [hospitalId]);

  const sortedIncidents = useMemo(() => {
    return [...incidents].sort((a, b) => {
      const sa = SEVERITY_RANK[a.triage_severity] ?? 9;
      const sb = SEVERITY_RANK[b.triage_severity] ?? 9;
      if (sa !== sb) return sa - sb;
      return b.created_at.localeCompare(a.created_at);
    });
  }, [incidents]);

  const selectedIncident = useMemo(
    () => sortedIncidents.find((i) => i.id === selectedId) || sortedIncidents[0] || null,
    [sortedIncidents, selectedId]
  );

  const selectedTranscripts = selectedIncident ? transcripts[selectedIncident.id] || [] : [];
  const activeHospital = hospitals[0] || null;
  const assignedAmb = selectedIncident?.assigned_ambulance_id
    ? ambulances.find((a) => a.id === selectedIncident.assigned_ambulance_id) || null
    : null;

  const [tracking, setTracking] = useState<Tracking | null>(null);
  const trackedId = selectedIncident?.assigned_ambulance_id ? selectedIncident.id : null;
  const trackedStatus = selectedIncident?.status;

  useEffect(() => {
    setTracking(null);
    if (!trackedId) return;
    let stale = false;
    const load = () =>
      request(`/api/v1/incidents/${trackedId}/tracking`)
        .then(async (res) => {
          if (!res.ok) throw new Error(`Tracking failed (${res.status})`);
          const data = (await res.json()) as Tracking;
          if (!stale) setTracking(data);
        })
        .catch((err) => {
          console.error(err);
          if (!stale) setTracking(null); // no numbers rather than old ones
        });
    load();
    const timer = window.setInterval(load, 8000);
    return () => {
      stale = true;
      window.clearInterval(timer);
    };
  }, [trackedId, trackedStatus]);

  async function handleChecklistToggle(key: string) {
    if (!selectedIncident) return;
    const nextVal = !selectedIncident.prep_checklist?.[key];
    try {
      await updatePrepChecklist(selectedIncident.id, { [key]: nextVal });
      setActionMsg("Readiness saved");
    } catch (err) {
      console.error(err);
      setActionMsg(err instanceof Error ? err.message : "Readiness was not saved");
    }
  }

  async function handleAutoAllocate(id: string) {
    try {
      await triggerAllocation(id);
      setActionMsg("Looking for the nearest ambulance");
    } catch (err) {
      console.error(err);
      setActionMsg(err instanceof Error ? err.message : "Could not start dispatch");
    }
  }

  async function handleManualReassign() {
    if (!selectedIncident || !reassignTarget) return;
    try {
      await reassignAmbulance(selectedIncident.id, reassignTarget);
      setActionMsg("Ambulance assigned");
    } catch (err) {
      console.error(err);
      setActionMsg(err instanceof Error ? err.message : "Ambulance was not assigned");
    }
  }

  const i = selectedIncident;
  const vitals: Array<[string, string]> = i
    ? [
        ["Conscious", words(i.consciousness_status)],
        ["Breathing", words(i.breathing_status)],
        ["Bleeding", words(i.bleeding_status)],
        ["Patients", String(i.patient_count)]
      ]
    : [];

  return (
    <div className="shell">
      <header className="topbar">
        <h1>
          {activeHospital ? activeHospital.name : "Emergency dispatch"}
          <small>Emergency desk</small>
        </h1>
        <dl className="stats">
          <div><dt>Open calls</dt><dd>{incidents.filter((c) => !["HANDED_OVER", "CANCELLED"].includes(c.status)).length}</dd></div>
          <div><dt>Ambulances free</dt><dd>{ambulances.filter((a) => a.status === "AVAILABLE").length}</dd></div>
          <div><dt>ER beds</dt><dd>{activeHospital?.er_beds_available ?? "-"}</dd></div>
          <div><dt>ICU beds</dt><dd>{activeHospital?.icu_beds_available ?? "-"}</dd></div>
        </dl>
        <p className="note" role="status">{actionMsg}</p>
        {!wsConnected && <p className="offline">Not connected. This screen is out of date.</p>}
        <time>{new Date(now).toLocaleTimeString("en-IN", { hour: "2-digit", minute: "2-digit", hour12: false })}</time>
        <button type="button" className="signout" onClick={signOut}>Sign out</button>
      </header>

      {alerts.length > 0 && (
        <div className="alarm" role="alert">
          <span>
            <b>Assign an ambulance by hand.</b> {alerts[0].reason}
          </span>
          <button type="button" onClick={() => setAlerts([])}>Dismiss</button>
        </div>
      )}

      <main>
        <nav className="queue" aria-label="Emergency calls">
          <h2>Calls <span>{sortedIncidents.length}</span></h2>
          {sortedIncidents.length === 0 && <p className="empty">No calls yet. New calls appear here.</p>}
          {sortedIncidents.map((inc) => (
            <button
              key={inc.id}
              type="button"
              className={`call sev-${inc.triage_severity}`}
              aria-current={i?.id === inc.id}
              onClick={() => setSelectedId(inc.id)}
            >
              <b>{SEVERITY_LABEL[inc.triage_severity]}<i>{ago(inc.created_at, now)}</i></b>
              <span>{phone(inc.caller_phone)}</span>
              <small>
                {words(inc.status)}. {inc.lat != null ? "Location received" : "Waiting for location"}
              </small>
            </button>
          ))}
        </nav>

        <article className="case">
          {!i ? (
            <div className="standby">
              <img src={ambulanceArt} alt="" />
              <h2>No open calls</h2>
              <p>A new emergency call appears here as soon as it is answered.</p>
              <ul>
                {["ALS", "BLS", "ICU"].map((kind) => (
                  <li key={kind}>
                    <b>{ambulances.filter((a) => a.ambulance_type === kind && a.status === "AVAILABLE").length}</b>
                    {kind} ready
                  </li>
                ))}
              </ul>
            </div>
          ) : (
            <>
              <header className={`case-head sev-${i.triage_severity}`}>
                <h2>{i.suspected_injuries.length ? i.suspected_injuries.map(words).join(", ") : SEVERITY_LABEL[i.triage_severity]}</h2>
                <p>
                  {phone(i.caller_phone)}. {CALLER_STATE[i.emotion_state] ?? "Caller state unknown"}.
                </p>
              </header>

              <dl className="vitals">
                {vitals.map(([label, value]) => (
                  <div key={label}>
                    <dt>{label}</dt>
                    <dd className={["Heavy", "Unconscious", "Not breathing", "Labored"].includes(value) ? "bad" : ""}>{value}</dd>
                  </div>
                ))}
              </dl>

              <section>
                <h3>Prepare before arrival</h3>
                {i.hospital_prep_requirements.length > 0 && (
                  <p className="prep">{i.hospital_prep_requirements.join(", ")}</p>
                )}
                <div className="checks">
                  {CHECKLIST.map(([key, label]) => (
                    <label key={key}>
                      <input
                        type="checkbox"
                        checked={Boolean(i.prep_checklist?.[key])}
                        onChange={() => handleChecklistToggle(key)}
                      />
                      {label}
                    </label>
                  ))}
                </div>
              </section>

              <section className="talk">
                <h3>Conversation</h3>
                {selectedTranscripts.length === 0 && <p className="empty">Nothing said yet.</p>}
                {selectedTranscripts.map((t, idx) => (
                  <div key={t.id || idx} className={`line ${t.speaker.toLowerCase()}`}>
                    <b>{words(t.speaker)}</b>
                    <div>
                      <p>{t.text_original}</p>
                      {t.text_english && t.text_english !== t.text_original && <p className="en">{t.text_english}</p>}
                    </div>
                  </div>
                ))}
              </section>
            </>
          )}
        </article>

        <aside>
          <FleetMap hospital={activeHospital} ambulances={ambulances} selectedIncident={i} tracking={tracking} />

          {i && (
            <section className="assigned">
              <h3>
                {assignedAmb ? assignedAmb.vehicle_number : "No ambulance assigned"}
                {tracking?.eta_seconds ? <span>{minutes(tracking.eta_seconds)} min</span> : null}
              </h3>
              <p>{i.address_text || "Waiting for the caller's location"}</p>
              {assignedAmb && tracking && (
                <>
                  <ol className="trip">
                    {TRIP.map(([stage, label], index) => (
                      <li
                        key={stage}
                        className={index < TRIP.findIndex(([s]) => s === tracking.stage) ? "done" : stage === tracking.stage ? "now" : ""}
                      >
                        {label}
                      </li>
                    ))}
                  </ol>
                  {tracking.distance_meters != null && (
                    <p>
                      {(tracking.distance_meters / 1000).toFixed(1)} km to {tracking.stage === "to_hospital" ? "hospital" : "the patient"}.
                      {` ${assignedAmb.driver_name}, ${phone(assignedAmb.driver_phone)}`}
                    </p>
                  )}
                </>
              )}
              <div className="actions">
                {i.lat != null && !assignedAmb && (
                  <button type="button" className="primary" onClick={() => handleAutoAllocate(i.id)}>
                    Send nearest
                  </button>
                )}
                <select value={reassignTarget} onChange={(e) => setReassignTarget(e.target.value)} aria-label="Ambulance">
                  <option value="">Choose an ambulance</option>
                  {ambulances.map((a) => (
                    <option key={a.id} value={a.id}>
                      {a.vehicle_number} {a.ambulance_type}, {words(a.status).toLowerCase()}
                    </option>
                  ))}
                </select>
                <button type="button" onClick={handleManualReassign} disabled={!reassignTarget}>Assign</button>
              </div>
            </section>
          )}

          <section>
            <h3>Fleet <span>{ambulances.filter((a) => a.status === "AVAILABLE").length} available</span></h3>
            <table>
              <tbody>
                {ambulances.map((a) => (
                  <tr key={a.id}>
                    <th scope="row">{a.vehicle_number}</th>
                    <td>{a.ambulance_type}</td>
                    <td>{a.driver_name}</td>
                    <td><span className={`pill st-${a.status}`}>{words(a.status)}</span></td>
                  </tr>
                ))}
              </tbody>
            </table>
          </section>
        </aside>
      </main>
    </div>
  );
}
export default App;
