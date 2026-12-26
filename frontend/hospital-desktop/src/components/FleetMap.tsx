import { useEffect, useRef } from "react";
import L from "leaflet";
import "leaflet/dist/leaflet.css";
import { Ambulance, Hospital, Incident, Tracking } from "../types";

interface FleetMapProps {
  hospital: Hospital | null;
  ambulances: Ambulance[];
  selectedIncident: Incident | null;
  tracking: Tracking | null;
}

export function FleetMap({ hospital, ambulances, selectedIncident, tracking }: FleetMapProps) {
  const box = useRef<HTMLDivElement>(null);
  const map = useRef<L.Map | null>(null);
  const layer = useRef<L.LayerGroup | null>(null);
  const framed = useRef("");

  useEffect(() => {
    map.current = L.map(box.current!).setView([11.1, 78.6], 7);
    L.tileLayer("https://tile.openstreetmap.org/{z}/{x}/{y}.png", {
      maxZoom: 19,
      attribution: "&copy; OpenStreetMap"
    }).addTo(map.current);
    layer.current = L.layerGroup().addTo(map.current);
    return () => {
      map.current?.remove();
      map.current = null;
      framed.current = "";
    };
  }, []);

  useEffect(() => {
    if (!map.current || !layer.current) return;
    layer.current.clearLayers();
    const points: L.LatLngTuple[] = [];

    const pin = (lat: number, lng: number, kind: string, label: string) => {
      points.push([lat, lng]);
      const icon = L.divIcon({ className: `pin pin-${kind}`, iconSize: [16, 16] });
      const text = document.createElement("span");
      text.textContent = label;
      L.marker([lat, lng], { icon, title: label }).bindTooltip(text).addTo(layer.current!);
    };

    if (hospital) pin(hospital.lat, hospital.lng, "hospital", hospital.name);
    for (const a of ambulances) {
      if (a.lat == null || a.lng == null || a.status === "OFFLINE") continue;
      pin(a.lat, a.lng, a.status === "AVAILABLE" ? "free" : "busy", `${a.vehicle_number} ${a.ambulance_type}`);
    }
    const i = selectedIncident;
    if (i && i.lat != null && i.lng != null) pin(i.lat, i.lng, "scene", i.address_text || "Accident");

    // Straight line from the assigned ambulance to where it is heading (not the road route).
    const unit = ambulances.find((a) => a.id === i?.assigned_ambulance_id);
    const to = tracking?.destination;
    if (unit && unit.lat != null && unit.lng != null && to) {
      L.polyline([[unit.lat, unit.lng], [to.lat, to.lng]], { color: "#d7261e", weight: 3, dashArray: "2 8" }).addTo(layer.current);
    }

    // Reframe only when the case or its location changes, so staff can pan while ambulances move.
    const key = `${i?.id}:${i?.lat}:${hospital?.id}`;
    if (points.length && framed.current !== key) {
      framed.current = key;
      map.current.fitBounds(L.latLngBounds(points), { padding: [32, 32], maxZoom: 15 });
    }
  }, [hospital, ambulances, selectedIncident, tracking]);

  return <div ref={box} className="map" role="region" aria-label="Ambulance and accident map" />;
}
