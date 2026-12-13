import React from "react";
import { Ambulance, Hospital, Incident } from "../types";

interface FleetMapProps {
  hospital: Hospital | null;
  ambulances: Ambulance[];
  selectedIncident: Incident | null;
}

export const FleetMap: React.FC<FleetMapProps> = ({ hospital, ambulances, selectedIncident }) => {
  const points: Array<{ lat: number; lng: number }> = [];
  if (hospital) points.push({ lat: hospital.lat, lng: hospital.lng });
  if (selectedIncident?.lat != null && selectedIncident?.lng != null) {
    points.push({ lat: selectedIncident.lat, lng: selectedIncident.lng });
  }
  for (const amb of ambulances) {
    if (amb.lat != null && amb.lng != null) points.push({ lat: amb.lat, lng: amb.lng });
  }

  const centerLat = points.length
    ? points.reduce((s, p) => s + p.lat, 0) / points.length
    : 13.0827;
  const centerLng = points.length
    ? points.reduce((s, p) => s + p.lng, 0) / points.length
    : 80.2707;

  const span = Math.max(
    0.04,
    ...points.map((p) => Math.max(Math.abs(p.lat - centerLat) * 2.4, Math.abs(p.lng - centerLng) * 2.4))
  );

  const project = (lat: number, lng: number) => {
    const x = 220 + ((lng - centerLng) / span) * 360;
    const y = 150 - ((lat - centerLat) / span) * 240;
    return {
      x: Math.max(24, Math.min(416, x)),
      y: Math.max(24, Math.min(276, y))
    };
  };

  const assignedAmb = selectedIncident?.assigned_ambulance_id
    ? ambulances.find((a) => a.id === selectedIncident.assigned_ambulance_id)
    : null;

  const incPos =
    selectedIncident?.lat != null && selectedIncident?.lng != null
      ? project(selectedIncident.lat, selectedIncident.lng)
      : null;

  const assignedPos =
    assignedAmb?.lat != null && assignedAmb?.lng != null
      ? project(assignedAmb.lat, assignedAmb.lng)
      : null;

  return (
    <div className="map-card">
      <svg viewBox="0 0 440 300" className="fleet-svg" role="img" aria-label="Live GIS Fleet Map">
        <defs>
          <pattern id="grid" width="32" height="32" patternUnits="userSpaceOnUse">
            <path d="M 32 0 L 0 0 0 32" fill="none" stroke="#1b2942" strokeWidth="1" />
          </pattern>
        </defs>
        <rect width="440" height="300" fill="#070d1a" rx="12" />
        <rect width="440" height="300" fill="url(#grid)" rx="12" />

        {incPos && assignedPos && (
          <line
            x1={assignedPos.x}
            y1={assignedPos.y}
            x2={incPos.x}
            y2={incPos.y}
            stroke="#38bdf8"
            strokeWidth="2.5"
            strokeDasharray="6 4"
          />
        )}

        {hospital && (() => {
          const hp = project(hospital.lat, hospital.lng);
          return (
            <g transform={`translate(${hp.x}, ${hp.y})`}>
              <rect x="-9" y="-9" width="18" height="18" rx="4" fill="#1d4ed8" stroke="#93c5fd" strokeWidth="1.5" />
              <text y="4" textAnchor="middle" fill="#fff" fontSize="11" fontWeight="700">H</text>
            </g>
          );
        })()}

        {incPos && (
          <g transform={`translate(${incPos.x}, ${incPos.y})`}>
            <circle r="15" fill="rgba(239,68,68,0.22)" />
            <circle r="7" fill="#ef4444" stroke="#fecaca" strokeWidth="2" />
            <text y="-14" textAnchor="middle" fill="#fca5a5" fontSize="10" fontWeight="700">
              SOS SCENE
            </text>
          </g>
        )}

        {ambulances.map((amb) => {
          if (amb.lat == null || amb.lng == null) return null;
          const pos = project(amb.lat, amb.lng);
          const color =
            amb.status === "AVAILABLE"
              ? "#22c55e"
              : amb.status === "OFFERED"
                ? "#f59e0b"
                : amb.status === "OFFLINE"
                  ? "#64748b"
                  : "#38bdf8";
          return (
            <g key={amb.id} transform={`translate(${pos.x}, ${pos.y})`}>
              <circle r="7" fill={color} stroke="#0f172a" strokeWidth="2" />
              <text y="18" textAnchor="middle" fill="#cbd5e1" fontSize="9.5" fontWeight="600">
                {amb.vehicle_number.replace("TN-01-", "")} ({amb.ambulance_type})
              </text>
            </g>
          );
        })}
      </svg>
    </div>
  );
};
