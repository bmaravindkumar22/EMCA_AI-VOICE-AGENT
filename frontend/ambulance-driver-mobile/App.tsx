import React, { useEffect, useRef, useState } from "react";
import {
  AppState,
  Linking,
  Modal,
  SafeAreaView,
  ScrollView,
  Text,
  TouchableOpacity,
  View
} from "react-native";
import { StatusBar } from "expo-status-bar";
import * as Location from "expo-location";
import {
  fetchMe,
  postTripStatus,
  respondToOffer,
  savePushToken,
  SignedOut,
  setDriverStatus
} from "./src/api";
import { toWsUrl } from "./src/config";
import { Login } from "./src/Login";
import { getPushToken } from "./src/push";
import { loadSession, saveSession, Session } from "./src/session";
import { styles } from "./src/styles";
import { startTracking, stopTracking } from "./src/tracking";
import { ActiveMission, AmbulanceStatus, AmbulanceUnit, DispatchOfferPayload } from "./src/types";

const CALLER_STATE: Record<string, string> = {
  HIGH_PANIC: "The caller is panicking",
  URGENT_STRESSED: "The caller is stressed",
  CALM_FOCUSED: "The caller is calm",
  SHOCK_SILENT: "The caller has gone quiet"
};

const TRIP_STEPS: Array<{
  key: ActiveMission["trip_step"];
  label: string;
}> = [
  { key: "EN_ROUTE_SCENE", label: "On the way" },
  { key: "ARRIVED_AT_SCENE", label: "Reached the patient" },
  { key: "PATIENT_ONBOARD", label: "Patient on board" },
  { key: "EN_ROUTE_HOSPITAL", label: "Driving to hospital" },
  { key: "HANDED_OVER", label: "Handed over" }
];

export default function App() {
  const [session, setSession] = useState<Session | null | undefined>(undefined);

  useEffect(() => {
    loadSession().then(setSession, (err) => {
      console.error(err);
      setSession(null);
    });
  }, []);

  async function change(next: Session | null) {
    if (!next) await stopTracking();
    await saveSession(next);
    setSession(next);
  }

  if (session === undefined) return null;
  return session ? <Duty session={session} onSignOut={() => change(null)} /> : <Login onSignedIn={change} />;
}

function Duty({ session, onSignOut }: { session: Session; onSignOut: () => void }) {
  const [unit, setUnit] = useState<AmbulanceUnit | null>(null);
  const [status, setStatus] = useState<AmbulanceStatus>("OFFLINE");
  const [wsConnected, setWsConnected] = useState(false);
  const [coords, setCoords] = useState<{ lat: number; lng: number } | null>(null);
  const [pendingOffer, setPendingOffer] = useState<DispatchOfferPayload | null>(null);
  const [countdown, setCountdown] = useState(15);
  const [mission, setMission] = useState<ActiveMission | null>(null);
  const [logMsg, setLogMsg] = useState("");
  const [pushProblem, setPushProblem] = useState("");
  const wsRef = useRef<WebSocket | null>(null);
  const ambulanceId = unit?.id ?? "";

  function fail(err: unknown, fallback: string) {
    if (err instanceof SignedOut) return onSignOut();
    console.error(err);
    setLogMsg(err instanceof Error ? err.message : fallback);
  }

  useEffect(() => {
    fetchMe(session)
      .then(({ ambulance }) => {
        setUnit(ambulance);
        setStatus(ambulance.status);
      })
      .catch((err) => fail(err, "Cannot reach dispatch"));
    getPushToken()
      .then((token) => savePushToken(session, token))
      .catch((err) => {
        console.error(err);
        setPushProblem(`Job alerts only arrive while this app is open: ${err.message}.`);
      });
  }, [session]);

  // Connect driver WebSocket channel
  useEffect(() => {
    if (!ambulanceId) return;
    let closed = false;
    let retryId: ReturnType<typeof setTimeout> | undefined;

    function connect() {
      if (closed) return;
      const ws = new WebSocket(toWsUrl(session.apiBase, ambulanceId), ["bearer", session.token]);
      wsRef.current = ws;

      ws.onopen = () => {
        setWsConnected(true);
        setLogMsg("");
      };
      ws.onerror = () => console.error("Dispatch connection error", ws.url);
      ws.onclose = () => {
        setWsConnected(false);
        if (!closed) retryId = setTimeout(connect, 2500);
      };
      ws.onmessage = (ev) => {
        const msg = JSON.parse(ev.data);
        const type = msg.event_type as string;
        const p = msg.payload || {};

        if (type === "driver.connected") {
          if (p.ambulance?.status) setStatus(p.ambulance.status);
          if (p.active_incident) {
            const inc = p.active_incident;
            setMission({
              incident_id: inc.id,
              lat: inc.lat,
              lng: inc.lng,
              address_text: inc.address_text || "Accident Scene",
              triage_severity: inc.triage_severity || "URGENT",
              injury_summary: inc.injury_summary || "",
              caller_phone: inc.caller_phone || "",
              emotion_state: inc.emotion_state,
              trip_step: "EN_ROUTE_SCENE"
            });
          }
        } else if (type === "dispatch.offer") {
          const offer = p as DispatchOfferPayload;
          setPendingOffer(offer);
          setCountdown(Math.max(1, Math.round(offer.timeout_seconds || 15)));
        } else if (type === "dispatch.offer_cancelled") {
          setPendingOffer(null);
          setLogMsg("The job went to another ambulance");
        } else if (type === "dispatch.assigned_manual") {
          setPendingOffer(null);
          setStatus("DISPATCHED");
          setMission({
            incident_id: p.incident_id,
            lat: p.lat,
            lng: p.lng,
            address_text: p.address_text || "Assigned Scene",
            triage_severity: p.triage_severity || "URGENT",
            injury_summary: p.injury_summary || "",
            caller_phone: p.caller_phone || "",
            trip_step: "EN_ROUTE_SCENE"
          });
        }
      };
    }

    connect();
    // A socket can die silently while the phone sleeps; reconnecting also re-sends an open job.
    const wake = AppState.addEventListener("change", (state) => {
      if (state === "active") wsRef.current?.close();
    });
    return () => {
      closed = true;
      wake.remove();
      if (retryId) clearTimeout(retryId);
      wsRef.current?.close();
    };
  }, [session, ambulanceId]);

  // 15-second SOS countdown timer
  useEffect(() => {
    if (!pendingOffer) return;
    const id = setInterval(() => {
      setCountdown((c) => {
        if (c <= 1) {
          clearInterval(id);
          return 0;
        }
        return c - 1;
      });
    }, 1000);
    return () => clearInterval(id);
  }, [pendingOffer]);

  // Report position while on duty, including with the screen locked.
  useEffect(() => {
    if (!ambulanceId) return;
    if (status === "OFFLINE") {
      stopTracking().catch((err) => fail(err, "Could not stop location sharing"));
      return;
    }
    startTracking(ambulanceId).catch((err) => fail(err, "Location is not being shared"));
    const timer = setInterval(async () => {
      const pos = await Location.getLastKnownPositionAsync();
      if (pos) setCoords({ lat: pos.coords.latitude, lng: pos.coords.longitude });
    }, 4000);
    return () => clearInterval(timer);
  }, [ambulanceId, status === "OFFLINE"]);

  async function toggleDuty() {
    const next: AmbulanceStatus = status === "OFFLINE" ? "AVAILABLE" : "OFFLINE";
    try {
      if (next === "AVAILABLE") await startTracking(ambulanceId);
      const updated = await setDriverStatus(session, ambulanceId, next, coords?.lat, coords?.lng);
      setStatus(updated.status);
      setLogMsg("");
    } catch (err) {
      fail(err, "Duty was not changed");
    }
  }

  async function handleOfferDecision(decision: "ACCEPT" | "REJECT") {
    if (!pendingOffer) return;
    const offer = pendingOffer;
    setPendingOffer(null);
    try {
      await respondToOffer(session, offer.offer_id, ambulanceId, decision);
      if (decision === "ACCEPT") {
        setStatus("DISPATCHED");
        setMission({
          incident_id: offer.incident_id,
          lat: offer.lat,
          lng: offer.lng,
          address_text: offer.address_text,
          triage_severity: offer.triage_severity,
          injury_summary: offer.injury_summary,
          caller_phone: offer.caller_phone,
          emotion_state: offer.emotion_state,
          distance_meters: offer.distance_meters,
          eta_seconds: offer.eta_seconds,
          trip_step: "EN_ROUTE_SCENE"
        });
        setLogMsg("Job accepted");
      } else {
        setLogMsg("Job declined");
      }
    } catch (err) {
      fail(err, "Your answer was not sent");
    }
  }

  async function advanceTrip(step: ActiveMission["trip_step"]) {
    if (!mission) return;
    try {
      await postTripStatus(session, ambulanceId, step);
      if (step === "HANDED_OVER") {
        setMission(null);
        setStatus("AVAILABLE");
        setLogMsg("Handover complete");
      } else {
        setMission({ ...mission, trip_step: step });
        setLogMsg("");
      }
    } catch (err) {
      fail(err, "Trip update failed");
    }
  }

  function openMapsNavigation() {
    if (!mission || mission.lat == null || mission.lng == null) return;
    const url = `https://www.google.com/maps/dir/?api=1&destination=${mission.lat},${mission.lng}&travelmode=driving`;
    Linking.openURL(url).catch((err) => setLogMsg(`Cannot open maps: ${err.message}`));
  }

  return (
    <SafeAreaView style={styles.safe}>
      <StatusBar style="dark" />
      <ScrollView contentContainerStyle={styles.container}>
        <View style={styles.header}>
          <Text style={styles.title}>Ambulance driver</Text>
          <Text style={[styles.wsBadge, wsConnected ? styles.wsLive : styles.wsDown]}>
            {wsConnected ? "Connected" : "Not connected"}
          </Text>
        </View>

        <View style={styles.card}>
          <Text style={styles.statusValue}>{unit?.vehicle_number ?? "Loading your ambulance"}</Text>
          {unit && <Text style={styles.muted}>{unit.driver_name}, {unit.ambulance_type}</Text>}

          <View style={styles.statusRow}>
            <View>
              <Text style={styles.label}>Duty</Text>
              <Text style={styles.statusValue}>{status === "OFFLINE" ? "Off duty" : status.replace(/_/g, " ").toLowerCase()}</Text>
            </View>
            <TouchableOpacity
              style={[styles.dutyBtn, status === "OFFLINE" ? styles.dutyOn : styles.dutyOff]}
              onPress={toggleDuty}
            >
              <Text style={styles.btnText}>{status === "OFFLINE" ? "Go on duty" : "Go off duty"}</Text>
            </TouchableOpacity>
          </View>
          <Text style={styles.muted}>{coords ? `GPS ${coords.lat.toFixed(4)}, ${coords.lng.toFixed(4)}` : "No GPS position yet"}</Text>
          {!!logMsg && <Text style={styles.notice}>{logMsg}</Text>}
          {!!pushProblem && <Text style={styles.notice}>{pushProblem}</Text>}
          <TouchableOpacity onPress={onSignOut}>
            <Text style={styles.link}>Sign out</Text>
          </TouchableOpacity>
        </View>

        {mission ? (
          <View style={styles.missionCard}>
            <Text style={styles.sevBadge}>{mission.triage_severity.toLowerCase()} case</Text>
            <Text style={styles.missionAddr}>{mission.address_text}</Text>
            <Text style={styles.missionSummary}>
              {mission.injury_summary || "No injury details yet. Check on arrival."}
            </Text>
            {mission.emotion_state && (
              <Text style={styles.muted}>{CALLER_STATE[mission.emotion_state] ?? ""}</Text>
            )}

            <View style={styles.actionRow}>
              <TouchableOpacity style={styles.navBtn} onPress={openMapsNavigation}>
                <Text style={styles.btnText}>Directions</Text>
              </TouchableOpacity>
              {!!mission.caller_phone && (
                <TouchableOpacity
                  style={styles.callBtn}
                  onPress={() => Linking.openURL(`tel:${mission.caller_phone}`).catch((err) => setLogMsg(`Cannot call: ${err.message}`))}
                >
                  <Text style={styles.btnText}>Call the caller</Text>
                </TouchableOpacity>
              )}
            </View>

            <Text style={styles.label}>Update the trip</Text>
            {TRIP_STEPS.map((s) => (
              <TouchableOpacity
                key={s.key}
                style={[styles.stepBtn, mission.trip_step === s.key && styles.stepBtnActive]}
                onPress={() => advanceTrip(s.key)}
              >
                <Text style={styles.btnText}>{s.label}</Text>
              </TouchableOpacity>
            ))}
          </View>
        ) : (
          <View style={styles.card}>
            <Text style={styles.muted}>Waiting for a job.</Text>
          </View>
        )}
      </ScrollView>

      <Modal visible={Boolean(pendingOffer)} transparent animationType="slide">
        <View style={styles.modalBackdrop}>
          <View style={styles.modalCard}>
            <Text style={styles.modalTimer}>New job, {countdown} s to answer</Text>
            <Text style={styles.modalSev}>{pendingOffer?.triage_severity.toLowerCase()} case</Text>
            <Text style={styles.modalText}>
              {((pendingOffer?.distance_meters ?? 0) / 1000).toFixed(1)} km,{" "}
              {Math.max(1, Math.round((pendingOffer?.eta_seconds ?? 0) / 60))} min away
            </Text>
            <Text style={styles.modalAddr}>{pendingOffer?.address_text || "Location on map"}</Text>
            <Text style={styles.modalSummary}>
              {pendingOffer?.injury_summary || "No injury details yet"}
            </Text>

            <View style={styles.modalButtons}>
              <TouchableOpacity
                style={styles.rejectBtn}
                onPress={() => handleOfferDecision("REJECT")}
              >
                <Text style={styles.btnText}>Decline</Text>
              </TouchableOpacity>
              <TouchableOpacity
                style={styles.acceptBtn}
                onPress={() => handleOfferDecision("ACCEPT")}
              >
                <Text style={styles.btnText}>Accept</Text>
              </TouchableOpacity>
            </View>
          </View>
        </View>
      </Modal>
    </SafeAreaView>
  );
}
