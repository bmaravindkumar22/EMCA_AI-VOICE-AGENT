# Emotion-Assisted Emergency Medical Voice Agent & Ambulance Dispatch System — Full Build Blueprint

> **Rollout Priority:** **Phase 1 (Base MVP)** is built and tested in **Tamil (`ta-IN` / Tanglish)** first using **Sarvam AI**, followed by **Phase 2** expansion to **Hindi, English, and additional languages** using **AWS Bedrock Amazon Nova 2 Sonic**, **Amazon Transcribe**, **Amazon Polly**, and **Amazon Nova LLMs**, all connected via **Exotel** telephony & SMS.

---

## 1. System Overview & Problem Statement

When a road accident or medical emergency occurs, a bystander or victim calls the hospital's emergency ambulance number. In high-panic moments, callers often struggle to explain exact landmarks, speak in regional languages/code-mixed speech (e.g., Tamil + English), and get overwhelmed by slow IVR menus.

This system solves that end-to-end with **five tightly integrated components**:

1. **Emotion-Assisted AI Voice Agent (Telephony Orchestrator):** Answers the Exotel call immediately (`< 1s`), detects caller panic/distress, speaks calmly and empathetically, gathers patient injury/condition details, and triggers an instant location SMS mid-call.
2. **SMS Geolocation Micro-Webpage:** A lightweight, zero-install mobile web link sent via Exotel SMS while the caller is still on the line. One tap grants browser GPS permission, pins the exact accident coordinates, and streams them live to the Voice Agent, Ambulance App, and Hospital Dashboard.
3. **Nearest Ambulance Allocation Engine:** Uses real-time GPS heartbeats from active ambulances (PostGIS geospatial queries + road-distance ETA) to lock and dispatch the nearest available unit—with automatic failover to the next unit if a driver doesn't accept within 15 seconds.
4. **Ambulance Driver Mobile App (Android/iOS):** Receives high-priority SOS dispatch alerts, displays exact accident coordinates with turn-by-turn navigation, shares collected injury details & caller phone number, and updates live trip status.
5. **Hospital Command Dashboard (Desktop Application):** A native desktop app (Electron/Tauri) for hospital emergency/trauma teams showing live incoming calls, caller emotion/distress level, live audio transcript, injury triage summary, assigned ambulance live map/ETA, and pre-arrival emergency preparation checklists (ICU/ER bed, blood bank, trauma team).

---

## 2. Tech Stack & Multi-Model Language Routing Strategy

### 2.1 Core Technology Matrix

| Layer | Phase 1: Tamil Base (MVP Test First) | Phase 2: Hindi, English & Multi-Language |
| :--- | :--- | :--- |
| **Telephony & SIP/WebSocket** | **Exotel** (Voicebot Applet / Bidirectional Media Streaming `wss://`) | **Exotel** (Bidirectional Media Streaming `wss://`) |
| **Transactional SMS** | **Exotel SMS API** (DLT-registered templates) | **Exotel SMS API** (DLT-registered templates) |
| **Speech-to-Text (STT)** | **Sarvam AI (`saaras` / `saarika`)** — optimized for 8kHz telephony Tamil & Tanglish code-mixing | **Amazon Transcribe Streaming** (multi-language ASR, live audit transcripts, speaker labels) + **Amazon Nova 2 Sonic** native audio input |
| **LLM / Reasoning & Tool Calling** | **Sarvam-M** (native colloquial Tamil) + **Amazon Bedrock Nova (`amazon.nova-pro-v1:0` / `nova-lite-v1:0`)** for clinical JSON extraction & tool orchestration | **Amazon Bedrock Nova 2 Sonic** (`amazon.nova-2-sonic-v1:0`) native speech-to-speech + **Amazon Bedrock Nova LLM** for structured clinical triage |
| **Text-to-Speech (TTS)** | **Sarvam AI (`bulbul`)** — natural expressive Tamil voice with emotion/pace control | **Amazon Bedrock Nova 2 Sonic** (polyglot expressive voices for English & Hindi) + **Amazon Polly** (Neural/Generative fallback & additional languages) |
| **Emotion & Distress Detection** | Acoustic energy/pitch/speech-rate analyzer + LLM lexical sentiment/panic classifier | Acoustic analyzer + Nova 2 Sonic native prosody understanding + lexical panic classifier |
| **Backend Orchestrator** | Python (**FastAPI** + `asyncio` + WebSockets) or Node.js (**Fastify/NestJS**) | Same unified orchestrator with Language Router plugin |
| **Database & Geospatial** | **PostgreSQL 16 + PostGIS** (spatial queries) + **Redis** (live ambulance locks, call state, pub/sub) | Same |
| **SMS Location Webpage** | Lightweight **React / Vite** or static **HTML5 + Vanilla JS** (sub-50KB bundle for 2G/3G accident zones) | Same (localized UI: Tamil, Hindi, English) |
| **Hospital Desktop App** | **Tauri** (or **Electron**) + **React + TypeScript + TailwindCSS + Mapbox/Google Maps** | Same |
| **Ambulance Driver Mobile App** | **React Native (Expo)** or **Flutter** + Firebase Cloud Messaging (FCM) high-priority alerts + Background Location | Same |

### 2.2 Clarification on AWS Models ("Nova 2 Sonic", "Polly", "Nova LLM")
* **AWS Bedrock Amazon Nova 2 Sonic (`amazon.nova-2-sonic-v1:0`):** Accessed via Bedrock's `InvokeModelWithBidirectionalStream` (HTTP/2 EventStream). Supports native real-time speech-to-speech, barge-in interruption, polyglot voices, asynchronous tool calling, and languages including **English (Indian/US/UK/AU)**, **Hindi**, Spanish, French, German, Italian, and Portuguese.
* **Amazon Polly:** AWS's dedicated Neural/Generative TTS engine—used alongside Nova 2 Sonic whenever deterministic SSML prosody control (`<prosody rate="slow">`, `<amazon:emotion>`) or additional languages outside Nova 2 Sonic's native set are required.
* **Amazon Bedrock Nova LLMs (`amazon.nova-lite-v1:0` / `amazon.nova-pro-v1:0`):** Amazon's reasoning LLMs used for structured medical triage extraction, severity scoring, hospital pre-arrival summary generation, and multi-step tool orchestration.
* **Why Sarvam AI for Phase 1 Tamil:** Current Nova 2 Sonic native speech-to-speech does not natively cover Tamil (`ta-IN`) with colloquial Tanglish code-switching. **Sarvam Saaras (STT) + Sarvam-M / Bedrock Nova (LLM) + Sarvam Bulbul (TTS)** delivers human-grade conversational Tamil over 8kHz Indian mobile networks.

---

## 3. End-to-End Architecture Diagram

```mermaid
flowchart TD
    Caller["Bystander / Victim Mobile Phone"] -->|"1. Calls Emergency Number (Voice)"| ExotelVoice["Exotel Telephony Cloud"]
    ExotelVoice <-->|"2. Bidirectional Audio Stream (wss:// 8kHz/16kHz PCM)"| Orch["Voice Agent Orchestrator (FastAPI + WebSocket Gateway)"]

    Orch -->|"Language = Tamil (Phase 1)"| SarvamPipeline["Sarvam Pipeline: Saaras STT -> LLM -> Bulbul TTS"]
    Orch -->|"Language = Hindi / English (Phase 2)"| BedrockPipeline["AWS Pipeline: Transcribe / Nova 2 Sonic / Polly / Nova LLM"]

    Orch -->|"Emotion Check"| EmoEngine["Emotion & Panic Assist Engine"]
    EmoEngine -->|"Adjusts Pace, Tone & De-escalation Prompt"| Orch

    Orch -->|"3. Trigger Location SMS Tool"| ExotelSMS["Exotel SMS API (DLT)"]
    ExotelSMS -->|"4. SMS with One-Time Link"| Caller
    Caller -->|"5. Opens Link & Grants GPS Permission"| GeoWeb["SMS Geolocation Micro-Webpage"]
    GeoWeb -->|"6. Submits Lat/Lng + Accuracy"| BackendAPI["Core Dispatch & Medical API"]

    Orch -->|"7. Updates Triage, Injury & Patient Info"| BackendAPI
    BackendAPI -->|"8. PostGIS Nearest Ambulance Search + Redis Lock"| DispatchEngine["Ambulance Allocation Engine"]

    DispatchEngine -->|"9. High-Priority Push + WebSocket Dispatch"| DriverApp["Ambulance Driver Mobile App (Android/iOS)"]
    DriverApp -->|"10. Live GPS Heartbeat + Status Updates"| BackendAPI

    BackendAPI <-->|"11. Real-Time WebSocket Events (Call, Transcript, Emotion, GPS, Injury)"| HospitalApp["Hospital Command Dashboard (Desktop App)"]
```

---

## 4. End-to-End Emergency Call Workflow (Step-by-Step)

1. **Incoming Call (T = 0s):** Caller dials the hospital's Exotel virtual number. Exotel triggers the **Voicebot Applet** and opens a persistent bidirectional WebSocket (`wss://api.yourdomain.in/ws/exotel`) to the Voice Orchestrator.
2. **Instant Emotion-Aware Greeting (T = 0.8s):**
   * Phase 1 defaults to **Tamil** (with instant auto-detection if caller replies in English/Tanglish).
   * Agent greets calmly: *"வணக்கம், இது அவசர ஆம்புலன்ஸ் உதவி மையம். பதற்றப்படாதீங்க, நான் உங்க கூட இருக்கேன். விபத்து எங்கே நடந்தது, எத்தனை பேருக்கு அடிபட்டுருக்கு?"*
3. **Mid-Call SMS Geolocation Trigger (T = 3–5s):**
   * Immediately upon detecting an active emergency (or right after the greeting), the LLM invokes the `send_location_sms(call_id, caller_phone)` tool.
   * Backend generates a cryptographically signed short token (`https://sos.yourdomain.in/l/a8F9k2`) valid for 30 minutes and sends it via **Exotel SMS API**.
   * Agent instructs caller gently: *"உங்க மொபைலுக்கு இப்போ ஒரு SMS லிங்க் அனுப்பிருக்கேன். தயவுசெய்து அந்த லிங்கை கிளிக் பண்ணி 'Allow Location' கொடுங்க. அதுக்குள்ள எனக்கு காயம் பத்தி சொல்லுங்க."*
4. **Parallel Triage Collection (T = 5–35s):**
   * While the caller clicks the SMS link, the agent collects **5 critical triage slots** (without sounding robotic):
     1. **Consciousness & Breathing:** Are they awake/talking/breathing?
     2. **Bleeding / Trauma Type:** Heavy bleeding, head injury, fracture, burns, chest pain?
     3. **Victim Count & Age/Gender:** How many injured? Adult/child?
     4. **Entrapment / Hazard:** Trapped in vehicle, fire, highway traffic?
     5. **Landmark Fallback:** Spoken area/landmark in case GPS permission fails.
5. **GPS Location Received Event (Live Webhook -> Agent):**
   * The moment the caller taps **Allow Location** on the webpage, the backend receives `(lat, lng, accuracy_meters)`, reverse-geocodes the street address, and pushes a system event directly into the live Voice Agent session.
   * Agent confirms immediately: *"நன்றி, உங்க லொகேஷன் கிடைச்சிடுச்சு — [Street/Area Name]. இப்பவே பக்கத்துல இருக்க ஆம்புலன்ஸை அனுப்புறேன்."*
6. **Nearest Ambulance Allocation (T = <2s after GPS):**
   * Dispatch engine queries PostGIS for `AVAILABLE` ambulances within 15 km ordered by distance/ETA, acquires a Redis distributed lock on the closest unit, and pushes a dispatch request to the **Ambulance Driver Mobile App**.
   * Driver taps **Accept** -> Agent tells caller: *"ஆம்புலன்ஸ் [Vehicle No.] கிளம்பிடுச்சு, சுமார் [X] நிமிஷத்துல அங்க வந்துடும். ஓட்டுநர் போன் எண் உங்களுக்கு SMS-ல வரும். நீங்க லைன்ல இருக்கலாம் அல்லது நோயாளியைப் பார்த்துக்கோங்க."*
7. **Hospital Pre-Arrival Sync:**
   * Simultaneously, the **Hospital Desktop Dashboard** receives a live incident card with: caller audio transcript, emotion/panic score, exact GPS map pin, structured injury summary (e.g., *"Suspected head trauma + active bleeding, 1 male ~30 yrs, conscious"*), recommended ER prep (e.g., *Trauma Bay 1, CT standby, O-negative readiness*), and live ambulance tracking ETA.

---

## 5. Emotion-Assisted Voice Intelligence Design

Emergency callers are often screaming, crying, out of breath, or frozen in shock. A flat robotic voice increases panic; an emotion-assisted agent adapts in real time.

### 5.1 Dual-Signal Emotion & Distress Classifier

Every 1.5–2 seconds of caller audio is analyzed across two signals:

1. **Acoustic Signal (Audio Frame Feature Extraction):**
   * **RMS Energy / Volume spikes** (shouting, crying).
   * **Zero-Crossing Rate & Pitch Variance (F0)** (trembling/high-pitched panic).
   * **Speech Rate (WPM) & Pauses** (hyperventilating / breathless / silence from shock).
2. **Lexical & Semantic Signal (LLM Context):**
   * Distress phrases (Tamil: *"ஐயோ ரத்தம் கொட்டுது"*, *"மூச்சு விடல"*, *"சீக்கிரம் வாங்க"*; English: *"please hurry"*, *"not breathing"*, *"so much blood"*).

### 5.2 Dynamic Emotion State Machine & Agent Behavior

| Detected State | Triggers | Agent Voice Adaptation (TTS / Nova 2 Sonic) | Conversational Strategy |
| :--- | :--- | :--- | :--- |
| **`CALM_FOCUSED`** | Normal pitch, steady speech | Standard natural pace (`1.0x`), warm & efficient | Collect all 5 triage fields + confirm SMS link quickly. |
| **`ANXIOUS_URGENT`** | Fast speech, raised pitch | Slightly slower (`0.92x`), reassuring pitch, concise sentences | Acknowledge urgency first (*"உதவி உடனே வருது"*), ask one question at a time. |
| **`HIGH_PANIC`** | Screaming, crying, erratic breath | Slow, grounded, steady (`0.85x`), calm lower-register tone | **De-escalate in 1 sentence**, ask yes/no questions only, prioritize SMS location + dispatch **before** detailed questions. |
| **`SHOCK_SILENT`** | >3.5s silence or whispering | Soft, gentle prompt (`0.88x`), patient turn-taking (`pause_sensitivity=low`) | Gentle check-in: *"நான் இங்க தான் இருக்கேன், உங்களால பேச முடியலைன்னா பரவால்ல, SMS லிங்கை மட்டும் அழுத்துங்க."* |

### 5.3 Emotion-Assisted System Prompt Template (Triage Agent)

```text
You are an emergency medical dispatch voice assistant speaking on a live phone call.
Current Caller Language: {{language}} (Phase 1: Tamil/Tanglish; Phase 2: Hindi/English)
Current Detected Caller Emotion: {{emotion_state}} (CALM_FOCUSED | ANXIOUS_URGENT | HIGH_PANIC | SHOCK_SILENT)

CRITICAL RULES:
1. NEVER sound robotic or recite long menus. Keep every spoken turn under 2 short sentences (max 15-25 words).
2. If emotion_state is HIGH_PANIC, begin with a grounding reassurance ("பதற்றப்படாதீங்க, ஆம்புலன்ஸ் உடனே ஏற்பாடு பண்றேன்") and ask only simple Yes/No questions.
3. Priority Order:
   (a) Trigger `send_location_sms` immediately on call start if not already sent.
   (b) Ask caller to tap the SMS link and allow location.
   (c) Collect: Consciousness/Breathing, Major Bleeding/Injury Type, Number of Patients.
   (d) Do NOT give dangerous medical advice; only safe first-aid guidance if asked (e.g., apply clean cloth pressure on bleeding, do not move neck/spine if head/back trauma suspected).
4. Once `location_received` event arrives, immediately call `allocate_nearest_ambulance` and inform the caller of ambulance ETA.
5. Continuously update `upsert_triage_record` as new injury facts are spoken.
```

---

## 6. Telephony (Exotel) & Audio Pipeline Details

### 6.1 Exotel Bidirectional Voice Streaming (`wss://`)
* **Inbound Flow:** Exotel Number -> App Bazaar Flow -> **Voicebot Applet** -> `wss://voice.yourdomain.in/ws/exotel?sample-rate=16000` (if supported on your Exotel account; otherwise default 8000Hz PCM).
* **Audio Format:**
  * Incoming from Exotel: JSON messages (`event: "start"`, `"media"`, `"dtmf"`, `"stop"`). The `media.payload` is Base64-encoded 16-bit signed linear PCM little-endian mono (`8kHz` or `16kHz`).
  * Outgoing to Exotel: JSON `media` events with Base64 PCM chunks sized in multiples of **320 bytes** (e.g., 3,200 bytes = 100ms at 16kHz or 200ms at 8kHz) for jitter-free playback.
* **Resampling Layer (`audioop` / `soxr` / `numpy`):**
  * **Sarvam Saaras / Bulbul:** Supports 8kHz/16kHz PCM/WAV. Matching Exotel at `8kHz` or `16kHz` minimizes transcoding latency.
  * **AWS Nova 2 Sonic:** Expects `16kHz` (or `24kHz` output) PCM. Upsample `8kHz -> 16kHz` on ingress and downsample `24kHz/16kHz -> 8kHz` on egress if Exotel stream is 8kHz.
* **Barge-In (Interruption Handling):**
  * Run a lightweight **Silero VAD** (Voice Activity Detection) on incoming Exotel frames.
  * If caller speaks while the bot is playing audio -> send Exotel `clear` event to flush buffered outbound audio immediately and interrupt TTS / Nova 2 Sonic generation.

### 6.2 Exotel SMS API (DLT-Compliant India Setup)
* Register **DLT Entity ID** and **DLT Template ID** (e.g., `"Emergency Ambulance Help: Tap this secure link to share your exact accident location with our ambulance team: {#var#} - {#var#} Hospital"`).
* Keep SMS text under **160 characters** (single SMS segment) for fastest carrier delivery in low-signal highway areas.

```http
POST https://api.in.exotel.com/v1/Accounts/{AccountSid}/Sms/send.json
Authorization: Basic <base64(api_key:api_token)>
Content-Type: application/x-www-form-urlencoded

From=HOSPEM
To=+919876543210
Body=Emergency Ambulance: Share your exact accident spot here: https://sos.yourdomain.in/l/a8F9k2
DltEntityId=1234567890123456789
DltTemplateId=9876543210987654321
```

---

## 7. Language Pipeline Implementations

### 7.1 Phase 1 Pipeline: Tamil Base (Sarvam AI)

Designed for ultra-low latency (`~600–900ms` turn latency) and native Tanglish understanding:

```
Exotel 8/16kHz PCM
   ├──► Silero VAD + Acoustic Emotion Analyzer
   ├──► Sarvam Saaras Streaming STT (language_code="ta-IN", mode="transcribe" / code-mixed)
   │        └──► Final / Partial Transcript
   ├──► Orchestrator LLM (Sarvam-M OR Bedrock Nova Lite/Pro with tool calling)
   │        ├──► Tool Calls: send_location_sms, upsert_triage_record, allocate_ambulance
   │        └──► Spoken Tamil Reply Text
   └──► Sarvam Bulbul TTS (target_language_code="ta-IN", speaker, pace adjusted by emotion)
            └──► PCM Audio Stream ──► Exotel WebSocket
```

* **Why hybrid Sarvam + Bedrock Nova option works well:** You can use **Sarvam-M** for natural Tamil conversational replies, OR use **Amazon Bedrock Nova (`amazon.nova-pro-v1:0`)** for reliable JSON tool-calling/triage extraction and Sarvam Translate/Sarvam-M for idiomatic Tamil phrasing. Test both during Tamil MVP benchmarking and measure latency + clinical accuracy.

### 7.2 Phase 2 Pipeline: Hindi, English & Multi-Language (AWS Bedrock + Transcribe + Polly)

Once Tamil MVP passes field testing, enable automatic language routing on the same Exotel gateway:

1. **Primary Mode (Hindi & English — Speech-to-Speech):**
   * **AWS Bedrock `amazon.nova-2-sonic-v1:0`** via `InvokeModelWithBidirectionalStream`.
   * Handles native Hindi (`hi-IN`), Indian English (`en-IN`), and Hinglish code-switching in a single audio-in / audio-out stream with built-in barge-in and tool invocation.
   * **Amazon Transcribe Streaming** runs in parallel (passive fork of caller audio) to generate immutable medical audit transcripts and trigger keyword emergency flags.
2. **Fallback / Other Regional Languages Mode (e.g., Telugu, Malayalam, Kannada):**
   * **Amazon Transcribe Streaming** (or Sarvam Saaras for Indian regional languages) -> **Amazon Bedrock Nova LLM** -> **Amazon Polly** (Neural/Generative SSML with `<prosody>` emotion pacing) or Sarvam Bulbul.

---

## 8. SMS Geolocation Micro-Webpage (`sos.yourdomain.in/l/:token`)

The SMS webpage **must work on budget Android phones over patchy 3G/4G connections in < 2 seconds**.

### 8.1 Requirements & UX Flow
1. **Zero Login, Zero App Install, < 50 KB Page Size.**
2. **Clean Bilingual UI** (Tamil + English toggle, auto-detected or based on call language).
3. **One Prominent Primary Button:** *"இடத்தைப் பகிரவும் / Share Accident Location"*.
4. **HTML5 High-Accuracy Geolocation:**
   ```javascript
   navigator.geolocation.getCurrentPosition(
     (pos) => submitLocation(token, {
       lat: pos.coords.latitude,
       lng: pos.coords.longitude,
       accuracy: pos.coords.accuracy,
       source: "gps"
     }),
     (err) => showManualPinDropFallback(),
     { enableHighAccuracy: true, timeout: 8000, maximumAge: 0 }
   );
   ```
5. **Fallback if Permission Denied or Timeout:**
   * Immediately shows an interactive lightweight Leaflet/OpenStreetMap pin-dropper centered on approximate IP/tower location + a text box for nearby shop/milestone + *"Confirm Spot"* button.
6. **Live Confirmation Screen:**
   * Once submitted, shows real-time status pushed via WebSocket/SSE:
     * *"Location Received"*
     * *"Ambulance Dispatched (TN-01-AB-1234) — ETA 6 mins"*
     * *"Driver Contact + Live Distance"*
7. **Security:**
   * Unguessable short token (`nanoid(8)` backed by signed expiry in Redis, TTL = 30 mins).
   * HTTPS mandatory (`navigator.geolocation` is blocked by browsers on plain HTTP!).

---

## 9. Intelligent Ambulance Allocation & Concurrency Logic

### 9.1 Allocation Algorithm
1. **Trigger:** Fires as soon as `location_received` arrives (or manual landmark geocoding succeeds if caller denies GPS).
2. **Candidate Filtering (PostGIS):**
   * `status = 'AVAILABLE'`
   * `last_heartbeat_at >= NOW() - INTERVAL '30 seconds'`
   * Equipment match (if triage indicates cardiac/severe trauma -> prefer `ALS` Advanced Life Support over `BLS` Basic Life Support; fallback to nearest `BLS` if no `ALS` within threshold).
   * `ST_DWithin(current_location, accident_point, 20000)` (20 km radius).
3. **Ranking:**
   * Top 5 nearest straight-line candidates from PostGIS -> calculate actual driving ETA via **Google Distance Matrix / OSRM / Mapbox Matrix API**.
4. **Distributed Locking (Prevent Double-Booking):**
   * Acquire Redis lock `lock:ambulance:{ambulance_id}` (`NX`, `EX=20`) before sending dispatch offer.
5. **Driver Acceptance & Failover:**
   * Push dispatch alert to Driver #1 with a **15-second countdown**.
   * If accepted -> mark `DISPATCHED`, update Hospital Dashboard + Voice Agent + SMS Webpage.
   * If rejected or 15s timeout expires -> release lock, mark offer `TIMED_OUT`, immediately offer to Driver #2.
   * If no ambulance responds after 3 attempts -> raise **CRITICAL MANUAL OVERRIDE ALARM** on Hospital Desktop Dashboard.

---

## 10. Database Schema (PostgreSQL + PostGIS)

```sql
CREATE EXTENSION IF NOT EXISTS postgis;
CREATE EXTENSION IF NOT EXISTS "uuid-ossp";

-- 1. Hospitals
CREATE TABLE hospitals (
    id UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    name VARCHAR(200) NOT NULL,
    phone_number VARCHAR(20) NOT NULL,
    location GEOGRAPHY(POINT, 4326) NOT NULL,
    er_beds_available INT DEFAULT 0,
    icu_beds_available INT DEFAULT 0,
    created_at TIMESTAMPTZ DEFAULT NOW()
);

-- 2. Ambulances & Drivers
CREATE TABLE ambulances (
    id UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    hospital_id UUID REFERENCES hospitals(id),
    vehicle_number VARCHAR(30) UNIQUE NOT NULL,
    ambulance_type VARCHAR(10) CHECK (ambulance_type IN ('BLS', 'ALS', 'ICU')) NOT NULL,
    driver_name VARCHAR(120) NOT NULL,
    driver_phone VARCHAR(20) NOT NULL,
    fcm_token TEXT,
    status VARCHAR(30) CHECK (status IN (
        'OFFLINE', 'AVAILABLE', 'OFFERED', 'DISPATCHED',
        'EN_ROUTE_SCENE', 'AT_SCENE', 'TRANSPORTING', 'AT_HOSPITAL'
    )) DEFAULT 'OFFLINE',
    current_location GEOGRAPHY(POINT, 4326),
    heading FLOAT,
    speed_kmh FLOAT,
    last_heartbeat_at TIMESTAMPTZ,
    updated_at TIMESTAMPTZ DEFAULT NOW()
);
CREATE INDEX idx_ambulances_geo ON ambulances USING GIST (current_location);

-- 3. Emergency Incidents (1 per SOS call)
CREATE TABLE incidents (
    id UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    exotel_call_sid VARCHAR(100) UNIQUE NOT NULL,
    hospital_id UUID REFERENCES hospitals(id),
    caller_phone VARCHAR(20) NOT NULL,
    detected_language VARCHAR(20) DEFAULT 'ta-IN',
    emotion_state VARCHAR(30) DEFAULT 'CALM_FOCUSED',
    emotion_score FLOAT DEFAULT 0.0,

    -- Location (populated by SMS link or spoken fallback)
    location_token VARCHAR(32) UNIQUE,
    location_status VARCHAR(20) CHECK (location_status IN ('PENDING', 'RECEIVED', 'MANUAL', 'FAILED')) DEFAULT 'PENDING',
    accident_location GEOGRAPHY(POINT, 4326),
    location_accuracy_m FLOAT,
    address_text TEXT,

    -- Medical Triage Details (updated live by Voice Agent)
    triage_severity VARCHAR(20) CHECK (triage_severity IN ('CRITICAL', 'URGENT', 'MODERATE', 'UNKNOWN')) DEFAULT 'UNKNOWN',
    patient_count INT DEFAULT 1,
    consciousness_status VARCHAR(40),
    breathing_status VARCHAR(40),
    injury_summary TEXT,
    suspected_injuries JSONB DEFAULT '[]'::jsonb,
    hospital_prep_requirements JSONB DEFAULT '[]'::jsonb, -- e.g. ["Trauma Bay", "Blood O-", "Neuro Consult"]

    -- Dispatch Lifecycle
    assigned_ambulance_id UUID REFERENCES ambulances(id),
    status VARCHAR(30) CHECK (status IN (
        'CALL_ACTIVE', 'LOCATING', 'DISPATCHING', 'AMBULANCE_EN_ROUTE',
        'ON_SCENE', 'EN_ROUTE_HOSPITAL', 'HANDED_OVER', 'CANCELLED'
    )) DEFAULT 'CALL_ACTIVE',
    estimated_eta_seconds INT,
    call_recording_s3_url TEXT,
    created_at TIMESTAMPTZ DEFAULT NOW(),
    updated_at TIMESTAMPTZ DEFAULT NOW()
);
CREATE INDEX idx_incidents_geo ON incidents USING GIST (accident_location);

-- 4. Real-Time Conversation Transcripts & Emotion Log
CREATE TABLE call_transcripts (
    id BIGSERIAL PRIMARY KEY,
    incident_id UUID REFERENCES incidents(id) ON DELETE CASCADE,
    speaker VARCHAR(10) CHECK (speaker IN ('CALLER', 'AGENT', 'SYSTEM')) NOT NULL,
    language VARCHAR(20),
    text_original TEXT NOT NULL,
    text_english TEXT, -- Translated summary for hospital staff regardless of call language
    emotion_label VARCHAR(30),
    confidence FLOAT,
    created_at TIMESTAMPTZ DEFAULT NOW()
);

-- 5. Ambulance Dispatch Audit Trail
CREATE TABLE dispatch_offers (
    id UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    incident_id UUID REFERENCES incidents(id) ON DELETE CASCADE,
    ambulance_id UUID REFERENCES ambulances(id),
    offer_status VARCHAR(20) CHECK (offer_status IN ('PENDING', 'ACCEPTED', 'REJECTED', 'TIMED_OUT')) DEFAULT 'PENDING',
    distance_meters FLOAT,
    eta_seconds INT,
    offered_at TIMESTAMPTZ DEFAULT NOW(),
    responded_at TIMESTAMPTZ
);
```

---

## 11. Application 1: Hospital Command Dashboard (Desktop Application)

Built as a cross-platform **Desktop Application** using **Tauri (Rust + React/TS)** or **Electron (React/TS)** so hospitals can run it permanently on dedicated ER/Dispatch workstations with native OS audio alerts, multi-monitor support, and auto-launch on boot.

### 11.1 Key Screens & Features
1. **Live Emergency Queue (Left Panel):**
   * Active SOS calls sorted by `triage_severity` (`CRITICAL` pulsing red).
   * Shows caller phone, language badge (`TA` / `HI` / `EN`), **Live Emotion Meter** (`HIGH PANIC` / `ANXIOUS` / `CALM`), and GPS link status (`Waiting SMS` -> `GPS Locked +-8m`).
2. **Live Call & Medical Triage Panel (Center):**
   * **Real-time streaming transcript** in original script (e.g., Tamil) + instant English clinical translation side-by-side.
   * **Structured Injury Card** auto-populated by the AI agent as the caller speaks:
     * Patient count, consciousness, breathing, bleeding/fractures/head trauma.
     * **AI Recommended Hospital Prep Tags:** e.g., `[Trauma Bay 1]`, `[CT Scan Standby]`, `[Orthopedic On-Call]`, `[O-Negative Blood]`.
   * **Audio Controls:** Listen-in live audio monitor + post-call S3 recording playback + human dispatcher "Take Over Call" button (Exotel call bridge) if needed.
3. **Live GIS Dispatch & Ambulance Fleet Map (Right Panel):**
   * Plots accident GPS pin (from SMS webpage), all hospital ambulances (`Available` green, `Dispatched` blue, `Offline` gray), and live moving route + countdown ETA.
   * Manual override button to reassign ambulance or dispatch a backup unit.
4. **Pre-Arrival Hospital Readiness Checklist:**
   * ER nurse/doctor checks off: *Bed Assigned*, *Trauma Team Notified*, *Equipment Ready*.
   * Logs full patient & incident record permanently into the hospital's medical records database.

### 11.2 Desktop App Real-Time WebSocket Events (Backend -> Hospital Desktop)
* `incident.created` — new call answered by AI agent
* `incident.emotion_updated` — caller panic score changed
* `transcript.delta` — live Tamil/Hindi/English + English-translated line
* `incident.location_locked` — caller clicked SMS link & GPS arrived
* `incident.triage_updated` — injury/severity/prep requirements updated
* `ambulance.assigned` & `ambulance.location_tick` — moving vehicle pin + ETA
* `dispatch.manual_intervention_required` — alert if no ambulance auto-accepted

---

## 12. Application 2: Ambulance Driver Mobile App (Android / iOS)

Built with **React Native (TypeScript)** or **Flutter** with native background geolocation and high-priority push notifications (Firebase Cloud Messaging `priority: "high"` + Android full-screen intent / custom siren ringtone bypassing silent mode for active-duty drivers).

### 12.1 Key Screens & Features
1. **Duty Toggle & Live Heartbeat:**
   * Driver logs in, selects vehicle (`TN-01-EM-108`), toggles **ON DUTY / AVAILABLE**.
   * Background service sends `{ ambulance_id, lat, lng, speed, heading }` every **3–5 seconds** via WebSocket (or HTTPS fallback) to Redis/PostGIS.
2. **SOS Dispatch Offer Modal (15-Second Countdown):**
   * Full-screen alert with loud chime, distance to accident (`2.4 km · 6 mins`), trauma severity (`CRITICAL`), and **ACCEPT** / **REJECT** buttons.
3. **Active Mission Screen:**
   * **One-tap Navigation:** Launches Google Maps / Mapbox turn-by-turn directly to `(accident_lat, accident_lng)`.
   * **Injury & Scene Briefing:** Displays AI-collected injury summary (e.g., *"Head injury, heavy bleeding, 1 adult male conscious"*) + caller emotion context + **Tap-to-Call Bystander** button (masked or direct via Exotel).
   * **One-Tap Status Progression Buttons:**
     1. `EN_ROUTE_SCENE` (auto on accept)
     2. `ARRIVED_AT_SCENE`
     3. `PATIENT_ONBOARD` (optional quick vitals note / photo upload of scene or injury to hospital ER)
     4. `EN_ROUTE_HOSPITAL` (turns navigation to destination hospital)
     5. `HANDED_OVER` -> returns ambulance to `AVAILABLE`.

---

## 13. API & WebSocket Event Contracts (Quick Reference)

### Core REST Endpoints (`Backend API`)
* `POST /api/v1/webhooks/exotel/sms-status` — Delivery receipt for location SMS
* `GET  /api/v1/location-link/{token}` — Serves/validates SMS geolocation session metadata
* `POST /api/v1/location-link/{token}` — Receives `{ lat, lng, accuracy, source, landmark_note }` from caller's browser
* `GET  /api/v1/incidents` / `GET /api/v1/incidents/{id}` — Hospital dashboard history & detail
* `POST /api/v1/incidents/{id}/prep-status` — Hospital marks ER bed/team readiness
* `POST /api/v1/incidents/{id}/reassign` — Manual ambulance override from Hospital Desktop
* `POST /api/v1/driver/status` — Driver goes `AVAILABLE` / `OFFLINE`
* `POST /api/v1/driver/location` — GPS heartbeat fallback
* `POST /api/v1/driver/dispatch/{offer_id}/respond` — Driver `ACCEPT` or `REJECT`

### WebSocket Channels
* `wss://.../ws/exotel` — Exotel bidirectional PCM audio stream
* `wss://.../ws/hospital/{hospital_id}` — Real-time dashboard sync (auth via JWT)
* `wss://.../ws/driver/{ambulance_id}` — Driver GPS upstream + instant dispatch offers downstream

---

## 14. Recommended Monorepo Structure

```text
medical-system/
├── MEDICAL_VOICE_AGENT_BLUEPRINT.md
├── backend/
│   ├── voice-orchestrator/        # FastAPI WS server: Exotel audio <-> Sarvam (Phase 1) & AWS Bedrock Nova 2 Sonic / Transcribe / Polly (Phase 2)
│   │   ├── app/
│   │   │   ├── adapters/
│   │   │   │   ├── exotel_ws.py
│   │   │   │   ├── exotel_sms.py
│   │   │   │   ├── sarvam_stt_tts.py      # Phase 1: Saaras STT + Bulbul TTS + Sarvam-M
│   │   │   │   ├── aws_nova_sonic.py      # Phase 2: Bedrock InvokeModelWithBidirectionalStream
│   │   │   │   ├── aws_transcribe_polly.py# Phase 2: Transcribe + Polly + Nova LLM
│   │   │   ├── emotion/
│   │   │   │   └── distress_detector.py   # Acoustic + lexical panic scoring
│   │   │   ├── triage/
│   │   │   │   ├── tools.py               # send_location_sms, upsert_triage, allocate_ambulance
│   │   │   │   └── prompts/
│   │   │   │       ├── tamil_emergency.txt
│   │   │   │       └── multilingual_emergency.txt
│   │   │   └── main.py
│   ├── dispatch-api/              # Core REST + WebSockets + PostGIS allocation + Redis locks
│   │   ├── app/
│   │   │   ├── models/
│   │   │   ├── routes/
│   │   │   ├── services/
│   │   │   │   ├── allocator.py           # PostGIS + OSRM/Google ETA + 15s failover loop
│   │   │   │   └── geo_token.py           # SMS short-link generator & validator
│   │   │   └── main.py
│   └── migrations/                # SQL / Alembic migrations for PostgreSQL + PostGIS
├── frontend/
│   ├── sms-location-web/          # Ultra-light Vite/HTML5 GPS permission & pin-drop page
│   ├── hospital-desktop/          # Tauri / Electron + React + TypeScript Desktop Dashboard
│   └── ambulance-driver-mobile/   # React Native / Flutter Driver Mobile App
└── infra/
    ├── docker-compose.yml         # Local Postgres+PostGIS, Redis, backend services
    └── terraform/                 # AWS ECS/EKS, Bedrock IAM, S3, RDS PostGIS
```

---

## 15. Phased Implementation Roadmap (Tamil-First Approach)

### Phase 1: Tamil Base MVP & Live Field Testing (Weeks 1–4)
1. **Infrastructure & Database (Week 1):**
   * Spin up PostgreSQL + PostGIS, Redis, and core `dispatch-api`.
   * Seed test hospitals and 3–5 simulated/test ambulances.
2. **Exotel + Sarvam Tamil Voice Agent (Week 1–2):**
   * Register Exotel virtual number, Voicebot Applet (`wss://`), and DLT SMS template.
   * Integrate **Sarvam Saaras (STT) + Sarvam-M / Bedrock Nova (LLM) + Sarvam Bulbul (TTS)** with Silero VAD barge-in.
   * Implement `distress_detector.py` to tune Tamil speaking speed/empathy when panic is detected.
3. **SMS Geolocation Webpage + Allocation Loop (Week 2–3):**
   * Deploy HTTPS `sms-location-web` with HTML5 Geolocation + map pin fallback.
   * Connect `send_location_sms` tool -> webpage submit -> Redis/PostGIS nearest ambulance lock.
4. **Hospital Desktop App & Driver Mobile App MVP (Week 3–4):**
   * Build **Hospital Desktop App** (live transcript in Tamil + English translation, emotion gauge, GPS map, injury card, prep checklist).
   * Build **Driver Mobile App** (background GPS pings, 15s SOS accept screen, Google Maps deep-link, status buttons).
5. **Tamil End-to-End Testing (Week 4):**
   * Simulate noisy roadside calls in colloquial Tamil & Tanglish, panic shouting, denied GPS fallback, and 15s driver timeout failover. Measure end-to-end latency (`call start -> SMS received -> GPS locked -> driver alerted`).

### Phase 2: Multi-Language Expansion (Hindi, English & Other Languages) (Weeks 5–7)
1. **AWS Bedrock Nova 2 Sonic Integration:**
   * Add `aws_nova_sonic.py` using `InvokeModelWithBidirectionalStream` (`amazon.nova-2-sonic-v1:0`) for low-latency native Hindi (`hi-IN`) and English (`en-IN`) speech-to-speech with polyglot code-switching.
2. **Amazon Transcribe + Amazon Polly + Nova LLM:**
   * Wire **Amazon Transcribe Streaming** for parallel medical audit transcription across all languages.
   * Wire **Amazon Polly** (Neural/Generative) + **Amazon Nova Pro/Lite** for fallback languages and deterministic clinical triage summarization.
3. **Language Auto-Detection & Mid-Call Switching:**
   * Route caller seamlessly based on first 2 seconds of speech (`ta-IN` -> Sarvam Pipeline; `hi-IN`/`en-IN` -> AWS Nova 2 Sonic Pipeline) or explicit caller preference.

### Phase 3: Production Hardening & Medical Compliance (Week 8+)
* Add automated post-call S3 encrypted audio archival, human dispatcher call-barge/takeover via Exotel, offline-resilient driver location caching, and load testing for concurrent accident spikes.

---

## 16. Security, Privacy & Medical Compliance Checklist

* **Transport & Storage Encryption:** Mandatory TLS 1.3 (`https://` & `wss://`) for all audio, GPS, and dashboard traffic; AES-256 encryption at rest on RDS and S3 call recordings.
* **Single-Use Ephemeral Location Links:** Location tokens expire after **30 minutes** or immediately after trip handover; no patient PII is exposed in the SMS URL or webpage DOM.
* **Indian Telecom & Data Compliance:**
  * **TRAI DLT compliance** on all Exotel transactional SMS templates.
  * **DPDP Act (India):** Explicit verbal/on-screen purpose notice for GPS capture, role-based access control (RBAC) on Hospital Desktop App, and audit logging of every record view.
* **Fail-Safe Guardrails:**
  * If **Sarvam API** or **AWS Bedrock** experiences transient latency/errors, automatically fall back to bridging the live Exotel call directly to the hospital's human ER desk phone number so **no emergency call is ever dropped**.

---

## 17. Required Environment Variables & Credentials Checklist

```env
# Exotel Telephony & SMS
EXOTEL_ACCOUNT_SID=
EXOTEL_API_KEY=
EXOTEL_API_TOKEN=
EXOTEL_SUBDOMAIN=api.in.exotel.com
EXOTEL_CALLER_ID=
EXOTEL_SMS_SENDER_ID=
EXOTEL_DLT_ENTITY_ID=
EXOTEL_DLT_TEMPLATE_ID=

# Phase 1: Sarvam AI (Tamil Base)
SARVAM_API_KEY=
SARVAM_STT_MODEL=saaras:v2
SARVAM_TTS_MODEL=bulbul:v2
SARVAM_LLM_MODEL=sarvam-m

# Phase 2: AWS (Bedrock Nova 2 Sonic, Nova LLM, Transcribe, Polly)
AWS_REGION=us-east-1                # Region supporting amazon.nova-2-sonic-v1:0
AWS_ACCESS_KEY_ID=
AWS_SECRET_ACCESS_KEY=
BEDROCK_SONIC_MODEL_ID=amazon.nova-2-sonic-v1:0
BEDROCK_LLM_MODEL_ID=amazon.nova-pro-v1:0
S3_RECORDINGS_BUCKET=

# Core Infrastructure & Maps
DATABASE_URL=postgresql+asyncpg://user:pass@localhost:5432/medical_dispatch
REDIS_URL=redis://localhost:6379/0
PUBLIC_BASE_URL=https://sos.yourdomain.in
MAPS_API_KEY=                       # Google Maps / Mapbox for ETA & Desktop Map
FCM_SERVICE_ACCOUNT_JSON=           # Firebase push alerts for Ambulance Driver App
```
