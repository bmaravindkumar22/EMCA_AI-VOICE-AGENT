import React, { useEffect, useMemo, useRef, useState } from "react";
import {
  getHospitalWsUrl,
  reassignAmbulance,
  triggerAllocation,
  updatePrepChecklist
} from "./api";
import { FleetMap } from "./components/FleetMap";
import { Ambulance, DispatchAlert, Hospital, Incident, TranscriptEntry } from "./types";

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
  } catch {
    // Ignore autoplay restriction before user interaction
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
  const wsRef = useRef<WebSocket | null>(null);

  useEffect(() => {
    let closed = false;
    let retryTimer: number | undefined;

    function connect() {
      if (closed) return;
      const ws = new WebSocket(getHospitalWsUrl(hospitalId));
      wsRef.current = ws;

      ws.onopen = () => setWsConnected(true);
      ws.onclose = () => {
        setWsConnected(false);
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

  async function handleChecklistToggle(key: string) {
    if (!selectedIncident) return;
    const nextVal = !selectedIncident.prep_checklist?.[key];
    try {
      await updatePrepChecklist(selectedIncident.id, { [key]: nextVal });
      setActionMsg(`Updated readiness: ${key.replace(/_/g, " ")}`);
    } catch (err) {
      setActionMsg(err instanceof Error ? err.message : "Failed to update prep checklist");
    }
  }

  async function handleManualReassign() {
    if (!selectedIncident || !reassignTarget) return;
    try {
      await reassignAmbulance(selectedIncident.id, reassignTarget);
      setActionMsg("Manual ambulance assignment sent to driver.");
    } catch (err) {
      setActionMsg(err instanceof Error ? err.message : "Reassign failed");
    }
  }

  return (
    <div className="shell">
      <header className="topbar">
        <div>
          <h1>Hospital Emergency Command Dashboard</h1>
          <span className="sub">
            {activeHospital ? `${activeHospital.name} · ER Beds: ${activeHospital.er_beds_available} · ICU: ${activeHospital.icu_beds_available}` : "Connecting to Command Hub..."}
          </span>
        </div>
        <div className="topbar-right">
          {actionMsg && <span className="toast">{actionMsg}</span>}
          <span className={`ws-pill ${wsConnected ? "live" : "down"}`}>
            {wsConnected ? "● WS LIVE" : "○ RECONNECTING"}
          </span>
        </div>
      </header>

      {alerts.length > 0 && (
        <div className="alarm-banner" role="alert">
          <strong>CRITICAL MANUAL OVERRIDE REQUIRED:</strong> {alerts[0].reason} (Call {alerts[0].call_sid})
          <button type="button" onClick={() => setAlerts([])}>Dismiss</button>
        </div>
      )}

      <main className="grid3">
        {/* LEFT: Live Emergency Queue */}
        <section className="panel">
          <div className="panel-head">
            <h2>Live Emergency Queue ({sortedIncidents.length})</h2>
          </div>
          <div className="queue-list">
            {sortedIncidents.length === 0 && (
              <div className="empty">Waiting for incoming 108 / Exotel emergency calls...</div>
            )}
            {sortedIncidents.map((inc) => (
              <button
                key={inc.id}
                type="button"
                className={`queue-item ${selectedIncident?.id === inc.id ? "selected" : ""}`}
                onClick={() => setSelectedId(inc.id)}
              >
                <div className="row-between">
                  <span className={`sev sev-${inc.triage_severity}`}>{inc.triage_severity}</span>
                  <span className="lang-tag">{inc.detected_language}</span>
                </div>
                <div className="caller-line">{inc.caller_phone} · {inc.status}</div>
                <div className="row-between muted small">
                  <span className={`emo emo-${inc.emotion_state}`}>{inc.emotion_state}</span>
                  <span>
                    {inc.location_status === "RECEIVED" || inc.location_status === "MANUAL"
                      ? `GPS ±${Math.round(inc.location_accuracy_m || 10)}m`
                      : "Waiting SMS GPS"}
                  </span>
                </div>
              </button>
            ))}
          </div>
        </section>

        {/* CENTER: Live Transcript, Triage Card & ER Readiness */}
        <section className="panel">
          {!selectedIncident ? (
            <div className="empty">Select an active emergency incident to monitor live triage.</div>
          ) : (
            <>
              <div className="panel-head">
                <h2>Triage & Bilingual Live Transcript</h2>
                <span className="muted small">Call SID: {selectedIncident.exotel_call_sid}</span>
              </div>

              <div className="triage-card">
                <div className="triage-stats">
                  <div><span>Patients</span><strong>{selectedIncident.patient_count}</strong></div>
                  <div><span>Conscious</span><strong>{selectedIncident.consciousness_status || "UNKNOWN"}</strong></div>
                  <div><span>Breathing</span><strong>{selectedIncident.breathing_status || "UNKNOWN"}</strong></div>
                  <div><span>Bleeding</span><strong>{selectedIncident.bleeding_status || "UNKNOWN"}</strong></div>
                </div>
                {selectedIncident.injury_summary && (
                  <p className="summary">{selectedIncident.injury_summary}</p>
                )}
                <div className="tags">
                  {selectedIncident.hospital_prep_requirements.map((tag) => (
                    <span key={tag} className="prep-tag">{tag}</span>
                  ))}
                </div>
              </div>

              <div className="checklist-card">
                <h3>Pre-Arrival ER Readiness Checklist</h3>
                <div className="checks">
                  {[
                    ["bed_assigned", "Trauma/ER Bed Assigned"],
                    ["trauma_team_notified", "Trauma Team Notified"],
                    ["equipment_ready", "Airway / Blood / CT Ready"]
                  ].map(([key, label]) => (
                    <label key={key} className="check-item">
                      <input
                        type="checkbox"
                        checked={Boolean(selectedIncident.prep_checklist?.[key])}
                        onChange={() => handleChecklistToggle(key)}
                      />
                      <span>{label}</span>
                    </label>
                  ))}
                </div>
              </div>

              <div className="transcript-box">
                {selectedTranscripts.length === 0 && (
                  <div className="empty">Awaiting caller speech...</div>
                )}
                {selectedTranscripts.map((t, idx) => (
                  <div key={t.id || idx} className={`tr-line spk-${t.speaker}`}>
                    <div className="tr-meta">
                      <strong>{t.speaker}</strong> · {t.emotion_label}
                    </div>
                    <div className="tr-orig">{t.text_original}</div>
                    {t.text_english && t.text_english !== t.text_original && (
                      <div className="tr-en">EN: {t.text_english}</div>
                    )}
                  </div>
                ))}
              </div>
            </>
          )}
        </section>

        {/* RIGHT: Live GIS Fleet Map & Manual Dispatch Override */}
        <section className="panel">
          <div className="panel-head">
            <h2>Live GIS Fleet & Dispatch</h2>
            <span className="muted small">
              {ambulances.filter((a) => a.status === "AVAILABLE").length}/{ambulances.length} Available
            </span>
          </div>

          <FleetMap
            hospital={activeHospital}
            ambulances={ambulances}
            selectedIncident={selectedIncident}
          />

          {selectedIncident && (
            <div className="dispatch-detail">
              <div className="row-between">
                <strong>Assigned Unit:</strong>
                <span>
                  {assignedAmb
                    ? `${assignedAmb.vehicle_number} (${assignedAmb.ambulance_type}) · ${assignedAmb.status}`
                    : "Pending Allocation"}
                </span>
              </div>
              <div className="row-between muted small">
                <span>ETA: {selectedIncident.estimated_eta_seconds ? `${Math.max(1, Math.round(selectedIncident.estimated_eta_seconds / 60))} mins` : "—"}</span>
                <span>{selectedIncident.address_text || "No address locked"}</span>
              </div>

              <div className="override-row">
                <select
                  value={reassignTarget}
                  onChange={(e) => setReassignTarget(e.target.value)}
                  aria-label="Select ambulance for manual override"
                >
                  <option value="">Select unit for manual override...</option>
                  {ambulances.map((a) => (
                    <option key={a.id} value={a.id}>
                      {a.vehicle_number} ({a.ambulance_type}) — {a.status}
                    </option>
                  ))}
                </select>
                <button type="button" className="btn-override" onClick={handleManualReassign}>
                  Assign
                </button>
                {selectedIncident.lat != null && !assignedAmb && (
                  <button
                    type="button"
                    className="btn-auto"
                    onClick={() => triggerAllocation(selectedIncident.id)}
                  >
                    Auto-Allocate
                  </button>
                )}
              </div>
            </div>
          )}

          <div className="fleet-list">
            {ambulances.map((a) => (
              <div key={a.id} className="fleet-row">
                <div>
                  <strong>{a.vehicle_number}</strong> <span className="muted small">({a.ambulance_type})</span>
                  <div className="muted small">{a.driver_name} · {a.driver_phone}</div>
                </div>
                <span className={`amb-pill st-${a.status}`}>{a.status}</span>
              </div>
            ))}
          </div>
        </section>
      </main>
    </div>
  );
}
export default App;
