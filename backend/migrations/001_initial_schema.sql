-- Emotion-Assisted Emergency Medical Voice Agent & Ambulance Dispatch System
-- Initial PostgreSQL 16 + PostGIS Schema (Section 10 of MEDICAL_VOICE_AGENT_BLUEPRINT.md)

CREATE EXTENSION IF NOT EXISTS postgis;
CREATE EXTENSION IF NOT EXISTS "uuid-ossp";

-- 1. Hospitals
CREATE TABLE IF NOT EXISTS hospitals (
    id UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    name VARCHAR(200) NOT NULL,
    phone_number VARCHAR(20) NOT NULL,
    location GEOGRAPHY(POINT, 4326) NOT NULL,
    er_beds_available INT NOT NULL DEFAULT 0,
    icu_beds_available INT NOT NULL DEFAULT 0,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

-- 2. Ambulances & Drivers
CREATE TABLE IF NOT EXISTS ambulances (
    id UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    hospital_id UUID REFERENCES hospitals(id) ON DELETE SET NULL,
    vehicle_number VARCHAR(30) UNIQUE NOT NULL,
    ambulance_type VARCHAR(10) CHECK (ambulance_type IN ('BLS', 'ALS', 'ICU')) NOT NULL,
    driver_name VARCHAR(120) NOT NULL,
    driver_phone VARCHAR(20) NOT NULL,
    fcm_token TEXT,
    status VARCHAR(30) CHECK (status IN (
        'OFFLINE', 'AVAILABLE', 'OFFERED', 'DISPATCHED',
        'EN_ROUTE_SCENE', 'AT_SCENE', 'TRANSPORTING', 'AT_HOSPITAL'
    )) NOT NULL DEFAULT 'OFFLINE',
    current_location GEOGRAPHY(POINT, 4326),
    heading FLOAT,
    speed_kmh FLOAT,
    last_heartbeat_at TIMESTAMPTZ,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS idx_ambulances_geo ON ambulances USING GIST (current_location);
CREATE INDEX IF NOT EXISTS idx_ambulances_status ON ambulances (status, last_heartbeat_at);

-- 3. Emergency Incidents (1 per SOS call)
CREATE TABLE IF NOT EXISTS incidents (
    id UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    exotel_call_sid VARCHAR(100) UNIQUE NOT NULL,
    hospital_id UUID REFERENCES hospitals(id) ON DELETE SET NULL,
    caller_phone VARCHAR(20) NOT NULL,
    detected_language VARCHAR(20) NOT NULL DEFAULT 'ta-IN',
    emotion_state VARCHAR(30) NOT NULL DEFAULT 'CALM_FOCUSED',
    emotion_score FLOAT NOT NULL DEFAULT 0.0,

    -- Location (populated by SMS link or spoken fallback)
    location_token VARCHAR(32) UNIQUE,
    location_status VARCHAR(20) CHECK (location_status IN ('PENDING', 'RECEIVED', 'MANUAL', 'FAILED')) NOT NULL DEFAULT 'PENDING',
    accident_location GEOGRAPHY(POINT, 4326),
    location_accuracy_m FLOAT,
    address_text TEXT,

    -- Medical Triage Details (updated live by Voice Agent)
    triage_severity VARCHAR(20) CHECK (triage_severity IN ('CRITICAL', 'URGENT', 'MODERATE', 'UNKNOWN')) NOT NULL DEFAULT 'UNKNOWN',
    patient_count INT NOT NULL DEFAULT 1,
    consciousness_status VARCHAR(40),
    breathing_status VARCHAR(40),
    bleeding_status VARCHAR(40),
    injury_summary TEXT,
    suspected_injuries JSONB NOT NULL DEFAULT '[]'::jsonb,
    hospital_prep_requirements JSONB NOT NULL DEFAULT '[]'::jsonb,
    prep_checklist JSONB NOT NULL DEFAULT '{}'::jsonb,

    -- Dispatch Lifecycle
    assigned_ambulance_id UUID REFERENCES ambulances(id) ON DELETE SET NULL,
    status VARCHAR(30) CHECK (status IN (
        'CALL_ACTIVE', 'LOCATING', 'DISPATCHING', 'AMBULANCE_EN_ROUTE',
        'ON_SCENE', 'EN_ROUTE_HOSPITAL', 'HANDED_OVER', 'CANCELLED'
    )) NOT NULL DEFAULT 'CALL_ACTIVE',
    estimated_eta_seconds INT,
    call_recording_s3_url TEXT,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS idx_incidents_geo ON incidents USING GIST (accident_location);
CREATE INDEX IF NOT EXISTS idx_incidents_status ON incidents (status, triage_severity, created_at DESC);

-- 4. Real-Time Conversation Transcripts & Emotion Log
CREATE TABLE IF NOT EXISTS call_transcripts (
    id BIGSERIAL PRIMARY KEY,
    incident_id UUID NOT NULL REFERENCES incidents(id) ON DELETE CASCADE,
    speaker VARCHAR(10) CHECK (speaker IN ('CALLER', 'AGENT', 'SYSTEM')) NOT NULL,
    language VARCHAR(20),
    text_original TEXT NOT NULL,
    text_english TEXT,
    emotion_label VARCHAR(30),
    confidence FLOAT,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS idx_call_transcripts_incident ON call_transcripts (incident_id, created_at ASC);

-- 5. Ambulance Dispatch Audit Trail
CREATE TABLE IF NOT EXISTS dispatch_offers (
    id UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    incident_id UUID NOT NULL REFERENCES incidents(id) ON DELETE CASCADE,
    ambulance_id UUID NOT NULL REFERENCES ambulances(id) ON DELETE CASCADE,
    offer_status VARCHAR(20) CHECK (offer_status IN ('PENDING', 'ACCEPTED', 'REJECTED', 'TIMED_OUT')) NOT NULL DEFAULT 'PENDING',
    distance_meters FLOAT,
    eta_seconds INT,
    offered_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    responded_at TIMESTAMPTZ
);
CREATE INDEX IF NOT EXISTS idx_dispatch_offers_incident ON dispatch_offers (incident_id, offered_at DESC);
