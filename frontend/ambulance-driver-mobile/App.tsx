import React, { useEffect, useRef, useState } from "react";
import {
  Linking,
  Modal,
  SafeAreaView,
  ScrollView,
  StyleSheet,
  Text,
  TextInput,
  TouchableOpacity,
  View
} from "react-native";
import { StatusBar } from "expo-status-bar";
import * as Location from "expo-location";
import {
  fetchFleet,
  postTripStatus,
  respondToOffer,
  sendLocationHeartbeat,
  setDriverStatus
} from "./src/api";
import { DEFAULT_DISPATCH_API_URL, toWsUrl } from "./src/config";
import { ActiveMission, AmbulanceStatus, AmbulanceUnit, DispatchOfferPayload } from "./src/types";

const TRIP_STEPS: Array<{
  key: ActiveMission["trip_step"];
  label: string;
}> = [
  { key: "EN_ROUTE_SCENE", label: "1. En Route to Scene" },
  { key: "ARRIVED_AT_SCENE", label: "2. Arrived at Scene" },
  { key: "PATIENT_ONBOARD", label: "3. Patient Onboard" },
  { key: "EN_ROUTE_HOSPITAL", label: "4. En Route to Hospital" },
  { key: "HANDED_OVER", label: "5. Handed Over (Complete)" }
];

export default function App() {
  const [apiBase, setApiBase] = useState(DEFAULT_DISPATCH_API_URL);
  const [fleet, setFleet] = useState<AmbulanceUnit[]>([]);
  const [selectedAmbId, setSelectedAmbId] = useState("22222222-2222-2222-2222-222222222101");
  const [status, setStatus] = useState<AmbulanceStatus>("AVAILABLE");
  const [wsConnected, setWsConnected] = useState(false);
  const [coords, setCoords] = useState({ lat: 13.0827, lng: 80.2707 });
  const [pendingOffer, setPendingOffer] = useState<DispatchOfferPayload | null>(null);
  const [countdown, setCountdown] = useState(15);
  const [mission, setMission] = useState<ActiveMission | null>(null);
  const [logMsg, setLogMsg] = useState("Ready");
  const wsRef = useRef<WebSocket | null>(null);

  useEffect(() => {
    fetchFleet(apiBase)
      .then((units) => {
        setFleet(units);
        const match = units.find((u) => u.id === selectedAmbId) || units[0];
        if (match) {
          setSelectedAmbId(match.id);
          setStatus(match.status);
          if (match.lat != null && match.lng != null) {
            setCoords({ lat: match.lat, lng: match.lng });
          }
        }
      })
      .catch((err) => setLogMsg(err.message));
  }, [apiBase]);

  // Connect driver WebSocket channel
  useEffect(() => {
    if (!selectedAmbId) return;
    let closed = false;
    let retryId: ReturnType<typeof setTimeout> | undefined;

    function connect() {
      if (closed) return;
      const ws = new WebSocket(toWsUrl(apiBase, selectedAmbId));
      wsRef.current = ws;

      ws.onopen = () => {
        setWsConnected(true);
        setLogMsg("Driver WS live");
      };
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
          setLogMsg("Offer timed out / cancelled");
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
    return () => {
      closed = true;
      if (retryId) clearTimeout(retryId);
      wsRef.current?.close();
    };
  }, [apiBase, selectedAmbId]);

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

  // Live 4-second GPS heartbeat while ON DUTY / DISPATCHED
  useEffect(() => {
    if (status === "OFFLINE") return;
    let active = true;

    async function tickLocation() {
      let nextLat = coords.lat;
      let nextLng = coords.lng;
      let speedKmh = 0;
      let heading = 0;

      try {
        const perm = await Location.getForegroundPermissionsAsync();
        if (perm.status === "granted") {
          const pos = await Location.getCurrentPositionAsync({
            accuracy: Location.Accuracy.Balanced
          });
          nextLat = pos.coords.latitude;
          nextLng = pos.coords.longitude;
          speedKmh = pos.coords.speed ? Math.max(0, pos.coords.speed * 3.6) : 0;
          heading = pos.coords.heading || 0;
          if (active) setCoords({ lat: nextLat, lng: nextLng });
        }
      } catch {
        // Fallback to simulated/last coordinates when running without GPS hardware
      }

      if (wsRef.current && wsRef.current.readyState === WebSocket.OPEN) {
        wsRef.current.send(
          JSON.stringify({
            type: "location",
            lat: nextLat,
            lng: nextLng,
            heading,
            speed_kmh: speedKmh
          })
        );
      } else {
        sendLocationHeartbeat(apiBase, selectedAmbId, nextLat, nextLng, heading, speedKmh).catch(() => {});
      }
    }

    const timer = setInterval(tickLocation, 4000);
    return () => {
      active = false;
      clearInterval(timer);
    };
  }, [apiBase, selectedAmbId, status, coords.lat, coords.lng]);

  async function toggleDuty() {
    const next: AmbulanceStatus = status === "OFFLINE" ? "AVAILABLE" : "OFFLINE";
    try {
      await Location.requestForegroundPermissionsAsync().catch(() => {});
      const updated = await setDriverStatus(apiBase, selectedAmbId, next, coords.lat, coords.lng);
      setStatus(updated.status);
      setLogMsg(`Duty set to ${updated.status}`);
    } catch (err) {
      setLogMsg(err instanceof Error ? err.message : "Failed to toggle duty");
    }
  }

  async function handleOfferDecision(decision: "ACCEPT" | "REJECT") {
    if (!pendingOffer) return;
    const offer = pendingOffer;
    setPendingOffer(null);
    try {
      await respondToOffer(apiBase, offer.offer_id, selectedAmbId, decision);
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
        setLogMsg("SOS Accepted! Navigating to scene.");
      } else {
        setLogMsg("Offer rejected; returned to AVAILABLE");
      }
    } catch (err) {
      setLogMsg(err instanceof Error ? err.message : "Offer decision failed");
    }
  }

  async function advanceTrip(step: ActiveMission["trip_step"]) {
    if (!mission) return;
    try {
      await postTripStatus(apiBase, selectedAmbId, step);
      if (step === "HANDED_OVER") {
        setMission(null);
        setStatus("AVAILABLE");
        setLogMsg("Handover complete. Unit AVAILABLE.");
      } else {
        setMission({ ...mission, trip_step: step });
        setLogMsg(`Trip updated: ${step}`);
      }
    } catch (err) {
      setLogMsg(err instanceof Error ? err.message : "Trip update failed");
    }
  }

  function openMapsNavigation() {
    if (!mission || mission.lat == null || mission.lng == null) return;
    const url = `https://www.google.com/maps/dir/?api=1&destination=${mission.lat},${mission.lng}&travelmode=driving`;
    Linking.openURL(url).catch(() => {});
  }

  const activeUnit = fleet.find((u) => u.id === selectedAmbId);

  return (
    <SafeAreaView style={styles.safe}>
      <StatusBar style="light" />
      <ScrollView contentContainerStyle={styles.container}>
        <View style={styles.header}>
          <Text style={styles.title}>108 Ambulance Driver</Text>
          <Text style={[styles.wsBadge, wsConnected ? styles.wsLive : styles.wsDown]}>
            {wsConnected ? "WS LIVE" : "OFFLINE"}
          </Text>
        </View>

        <View style={styles.card}>
          <Text style={styles.label}>Dispatch API URL</Text>
          <TextInput
            style={styles.input}
            value={apiBase}
            onChangeText={setApiBase}
            autoCapitalize="none"
          />

          <Text style={styles.label}>Vehicle Unit</Text>
          <View style={styles.unitRow}>
            {(fleet.length ? fleet : [{ id: selectedAmbId, vehicle_number: "TN-01-EM-1081", ambulance_type: "ALS" as const }]).map((u) => (
              <TouchableOpacity
                key={u.id}
                style={[styles.unitChip, selectedAmbId === u.id && styles.unitChipActive]}
                onPress={() => setSelectedAmbId(u.id)}
              >
                <Text style={styles.unitText}>{u.vehicle_number}</Text>
              </TouchableOpacity>
            ))}
          </View>

          <View style={styles.statusRow}>
            <View>
              <Text style={styles.label}>Duty Status</Text>
              <Text style={styles.statusValue}>{status}</Text>
              {activeUnit && <Text style={styles.muted}>{activeUnit.driver_name} · {activeUnit.ambulance_type}</Text>}
            </View>
            <TouchableOpacity
              style={[styles.dutyBtn, status === "OFFLINE" ? styles.dutyOn : styles.dutyOff]}
              onPress={toggleDuty}
            >
              <Text style={styles.btnText}>{status === "OFFLINE" ? "GO AVAILABLE" : "GO OFFLINE"}</Text>
            </TouchableOpacity>
          </View>
          <Text style={styles.muted}>GPS Heartbeat: {coords.lat.toFixed(4)}, {coords.lng.toFixed(4)} · {logMsg}</Text>
        </View>

        {mission ? (
          <View style={styles.missionCard}>
            <Text style={styles.sevBadge}>{mission.triage_severity} MISSION</Text>
            <Text style={styles.missionAddr}>{mission.address_text}</Text>
            <Text style={styles.missionSummary}>
              {mission.injury_summary || "Emergency trauma dispatch — check scene immediately."}
            </Text>
            {mission.emotion_state && (
              <Text style={styles.muted}>Caller Emotion: {mission.emotion_state}</Text>
            )}

            <View style={styles.actionRow}>
              <TouchableOpacity style={styles.navBtn} onPress={openMapsNavigation}>
                <Text style={styles.btnText}>Navigate (Maps)</Text>
              </TouchableOpacity>
              {!!mission.caller_phone && (
                <TouchableOpacity
                  style={styles.callBtn}
                  onPress={() => Linking.openURL(`tel:${mission.caller_phone}`).catch(() => {})}
                >
                  <Text style={styles.btnText}>Call Bystander</Text>
                </TouchableOpacity>
              )}
            </View>

            <Text style={styles.label}>Trip Lifecycle</Text>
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
            <Text style={styles.muted}>Standby — listening for 15-second SOS dispatch offers...</Text>
          </View>
        )}
      </ScrollView>

      <Modal visible={Boolean(pendingOffer)} transparent animationType="slide">
        <View style={styles.modalBackdrop}>
          <View style={styles.modalCard}>
            <Text style={styles.modalTimer}>SOS DISPATCH OFFER · {countdown}s</Text>
            <Text style={styles.modalSev}>{pendingOffer?.triage_severity} EMERGENCY</Text>
            <Text style={styles.modalText}>
              {((pendingOffer?.distance_meters || 0) / 1000).toFixed(1)} km ·{" "}
              {Math.max(1, Math.round((pendingOffer?.eta_seconds || 300) / 60))} mins ETA
            </Text>
            <Text style={styles.modalAddr}>{pendingOffer?.address_text || "GPS Coordinates Locked"}</Text>
            <Text style={styles.modalSummary}>
              {pendingOffer?.injury_summary || "Immediate trauma response requested"}
            </Text>

            <View style={styles.modalButtons}>
              <TouchableOpacity
                style={styles.rejectBtn}
                onPress={() => handleOfferDecision("REJECT")}
              >
                <Text style={styles.btnText}>REJECT</Text>
              </TouchableOpacity>
              <TouchableOpacity
                style={styles.acceptBtn}
                onPress={() => handleOfferDecision("ACCEPT")}
              >
                <Text style={styles.btnText}>ACCEPT</Text>
              </TouchableOpacity>
            </View>
          </View>
        </View>
      </Modal>
    </SafeAreaView>
  );
}

const styles = StyleSheet.create({
  safe: { flex: 1, backgroundColor: "#060b16" },
  container: { padding: 16, gap: 14 },
  header: { flexDirection: "row", justifyContent: "space-between", alignItems: "center" },
  title: { color: "#f8fafc", fontSize: 20, fontWeight: "700" },
  wsBadge: { paddingHorizontal: 10, paddingVertical: 4, borderRadius: 999, fontSize: 12, fontWeight: "700" },
  wsLive: { backgroundColor: "#14532d", color: "#86efac" },
  wsDown: { backgroundColor: "#78350f", color: "#fde68a" },
  card: { backgroundColor: "#0f172a", borderWidth: 1, borderColor: "#24324d", borderRadius: 14, padding: 14, gap: 10 },
  label: { color: "#94a3b8", fontSize: 12, fontWeight: "600" },
  input: { backgroundColor: "#060b16", color: "#f8fafc", borderWidth: 1, borderColor: "#24324d", borderRadius: 10, padding: 10 },
  unitRow: { flexDirection: "row", flexWrap: "wrap", gap: 8 },
  unitChip: { backgroundColor: "#1e293b", paddingHorizontal: 10, paddingVertical: 6, borderRadius: 8 },
  unitChipActive: { backgroundColor: "#1d4ed8" },
  unitText: { color: "#fff", fontSize: 12, fontWeight: "600" },
  statusRow: { flexDirection: "row", justifyContent: "space-between", alignItems: "center", marginTop: 4 },
  statusValue: { color: "#38bdf8", fontSize: 18, fontWeight: "700" },
  muted: { color: "#94a3b8", fontSize: 12 },
  dutyBtn: { paddingHorizontal: 16, paddingVertical: 12, borderRadius: 10 },
  dutyOn: { backgroundColor: "#16a34a" },
  dutyOff: { backgroundColor: "#dc2626" },
  btnText: { color: "#fff", fontWeight: "700", textAlign: "center" },
  missionCard: { backgroundColor: "#111c33", borderWidth: 1, borderColor: "#ef4444", borderRadius: 14, padding: 14, gap: 10 },
  sevBadge: { color: "#fca5a5", fontWeight: "800", fontSize: 13 },
  missionAddr: { color: "#fff", fontSize: 17, fontWeight: "700" },
  missionSummary: { color: "#e2e8f0", fontSize: 14 },
  actionRow: { flexDirection: "row", gap: 10 },
  navBtn: { flex: 1, backgroundColor: "#2563eb", padding: 12, borderRadius: 10 },
  callBtn: { flex: 1, backgroundColor: "#0d9488", padding: 12, borderRadius: 10 },
  stepBtn: { backgroundColor: "#1e293b", padding: 12, borderRadius: 10 },
  stepBtnActive: { backgroundColor: "#16a34a" },
  modalBackdrop: { flex: 1, backgroundColor: "rgba(0,0,0,0.78)", justifyContent: "center", padding: 18 },
  modalCard: { backgroundColor: "#131c2e", borderWidth: 2, borderColor: "#ef4444", borderRadius: 18, padding: 20, gap: 10 },
  modalTimer: { color: "#fca5a5", fontSize: 15, fontWeight: "800", textAlign: "center" },
  modalSev: { color: "#fff", fontSize: 22, fontWeight: "800", textAlign: "center" },
  modalText: { color: "#86efac", fontSize: 16, fontWeight: "700", textAlign: "center" },
  modalAddr: { color: "#f8fafc", fontSize: 15, textAlign: "center" },
  modalSummary: { color: "#cbd5e1", fontSize: 13, textAlign: "center" },
  modalButtons: { flexDirection: "row", gap: 12, marginTop: 10 },
  rejectBtn: { flex: 1, backgroundColor: "#475569", padding: 16, borderRadius: 12 },
  acceptBtn: { flex: 1, backgroundColor: "#16a34a", padding: 16, borderRadius: 12 }
});
