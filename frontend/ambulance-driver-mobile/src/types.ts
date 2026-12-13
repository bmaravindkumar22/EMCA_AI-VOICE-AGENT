export type AmbulanceStatus =
  | "OFFLINE"
  | "AVAILABLE"
  | "OFFERED"
  | "DISPATCHED"
  | "EN_ROUTE_SCENE"
  | "AT_SCENE"
  | "TRANSPORTING"
  | "AT_HOSPITAL";

export interface AmbulanceUnit {
  id: string;
  vehicle_number: string;
  ambulance_type: "BLS" | "ALS" | "ICU";
  driver_name: string;
  driver_phone: string;
  status: AmbulanceStatus;
  lat: number | null;
  lng: number | null;
}

export interface DispatchOfferPayload {
  offer_id: string;
  incident_id: string;
  call_sid: string;
  ambulance_id: string;
  vehicle_number: string;
  timeout_seconds: number;
  distance_meters: number;
  eta_seconds: number;
  triage_severity: string;
  injury_summary: string;
  suspected_injuries: string[];
  caller_phone: string;
  emotion_state: string;
  lat: number;
  lng: number;
  address_text: string;
}

export interface ActiveMission {
  incident_id: string;
  lat: number | null;
  lng: number | null;
  address_text: string;
  triage_severity: string;
  injury_summary: string;
  caller_phone: string;
  emotion_state?: string;
  distance_meters?: number;
  eta_seconds?: number;
  trip_step:
    | "EN_ROUTE_SCENE"
    | "ARRIVED_AT_SCENE"
    | "PATIENT_ONBOARD"
    | "EN_ROUTE_HOSPITAL"
    | "HANDED_OVER";
}
