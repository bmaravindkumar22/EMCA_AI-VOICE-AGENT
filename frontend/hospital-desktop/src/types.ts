export type TriageSeverity = "CRITICAL" | "URGENT" | "MODERATE" | "UNKNOWN";
export type EmotionState = "CALM_FOCUSED" | "ANXIOUS_URGENT" | "HIGH_PANIC" | "SHOCK_SILENT";

export interface Hospital {
  id: string;
  name: string;
  phone_number: string;
  lat: number;
  lng: number;
  er_beds_available: number;
  icu_beds_available: number;
}

export interface Ambulance {
  id: string;
  hospital_id: string | null;
  vehicle_number: string;
  ambulance_type: "BLS" | "ALS" | "ICU";
  driver_name: string;
  driver_phone: string;
  status:
    | "OFFLINE"
    | "AVAILABLE"
    | "OFFERED"
    | "DISPATCHED"
    | "EN_ROUTE_SCENE"
    | "AT_SCENE"
    | "TRANSPORTING"
    | "AT_HOSPITAL";
  lat: number | null;
  lng: number | null;
  heading: number;
  speed_kmh: number;
  last_heartbeat_at: string | null;
}

export interface TranscriptEntry {
  id?: number | null;
  incident_id: string;
  speaker: "CALLER" | "AGENT" | "SYSTEM";
  language: string;
  text_original: string;
  text_english: string;
  emotion_label: string;
  confidence: number;
  created_at: string;
}

export interface Incident {
  id: string;
  exotel_call_sid: string;
  hospital_id: string | null;
  caller_phone: string;
  detected_language: string;
  emotion_state: EmotionState | string;
  emotion_score: number;
  location_token: string | null;
  location_status: "PENDING" | "RECEIVED" | "MANUAL" | "FAILED";
  lat: number | null;
  lng: number | null;
  location_accuracy_m: number | null;
  address_text: string | null;
  triage_severity: TriageSeverity;
  patient_count: number;
  consciousness_status: string | null;
  breathing_status: string | null;
  bleeding_status: string | null;
  injury_summary: string | null;
  suspected_injuries: string[];
  hospital_prep_requirements: string[];
  prep_checklist: Record<string, boolean>;
  assigned_ambulance_id: string | null;
  status: string;
  estimated_eta_seconds: number | null;
  created_at: string;
  updated_at: string;
}

export interface DispatchAlert {
  incident_id: string;
  call_sid: string;
  reason: string;
  timestamp: string;
}

export interface Tracking {
  stage: "waiting_location" | "finding" | "on_the_way" | "arrived" | "to_hospital" | "done" | "cancelled";
  destination: { lat: number; lng: number; name?: string } | null;
  eta_seconds: number | null;
  distance_meters: number | null;
}
