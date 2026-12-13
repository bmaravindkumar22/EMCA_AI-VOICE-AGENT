"""Interactive Browser Microphone & Live Telemetry Console for the Emergency Voice Agent."""

from __future__ import annotations


def render_voice_console() -> str:
    """Render the live Browser Mic Voice Agent Console & Real-Time Event Monitor."""
    return """<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0" />
  <title>Emergency Medical Voice Agent — Live Console</title>
  <style>
    :root {
      --bg: #090e1a; --panel: #111827; --panel2: #0f172a; --border: #1e293b;
      --text: #f8fafc; --muted: #94a3b8;
      --red: #ef4444; --amber: #f59e0b; --green: #22c55e; --cyan: #06b6d4; --blue: #3b82f6;
    }
    * { box-sizing: border-box; font-family: system-ui, -apple-system, Segoe UI, sans-serif; }
    body { margin: 0; background: var(--bg); color: var(--text); }
    header {
      padding: 14px 20px; border-bottom: 1px solid var(--border); background: #0c1322;
      display: flex; flex-wrap: wrap; justify-content: space-between; align-items: center; gap: 10px;
    }
    header h1 { margin: 0; font-size: 18px; display: flex; align-items: center; gap: 10px; }
    .pill { font-size: 12px; padding: 3px 10px; border-radius: 999px; border: 1px solid var(--border); background: var(--panel2); color: var(--muted); }
    .pill.live { border-color: rgba(34,197,94,.45); color: #86efac; background: rgba(34,197,94,.12); }
    .layout { display: grid; grid-template-columns: 1.05fr 0.95fr; gap: 16px; padding: 16px; max-width: 1400px; margin: 0 auto; }
    @media (max-width: 960px) { .layout { grid-template-columns: 1fr; } }
    .card { background: var(--panel); border: 1px solid var(--border); border-radius: 14px; padding: 16px; margin-bottom: 14px; }
    .card h2 { margin: 0 0 12px; font-size: 14px; text-transform: uppercase; letter-spacing: .06em; color: var(--muted); }
    .row { display: flex; flex-wrap: wrap; gap: 8px; align-items: center; }
    select, input[type="text"] {
      background: var(--panel2); color: var(--text); border: 1px solid var(--border);
      border-radius: 9px; padding: 9px 11px; font-size: 13px;
    }
    button {
      border: 1px solid var(--border); border-radius: 9px; padding: 9px 13px; font-size: 13px; font-weight: 600;
      background: #1e293b; color: var(--text); cursor: pointer;
    }
    button:disabled { opacity: .45; cursor: not-allowed; }
    button.primary { background: var(--red); border-color: var(--red); color: #fff; }
    button.mic-on { background: var(--green); border-color: var(--green); color: #052e16; }
    button.cyan { background: rgba(6,182,212,.15); border-color: rgba(6,182,212,.5); color: #67e8f9; }
    .meter-wrap { margin-top: 10px; background: var(--panel2); border: 1px solid var(--border); border-radius: 8px; height: 12px; overflow: hidden; }
    .meter-bar { height: 100%; width: 0%; background: linear-gradient(90deg, #22c55e, #f59e0b, #ef4444); transition: width 70ms linear; }
    .transcript { height: 320px; overflow-y: auto; background: var(--panel2); border: 1px solid var(--border); border-radius: 10px; padding: 10px; display: flex; flex-direction: column; gap: 8px; }
    .msg { padding: 9px 11px; border-radius: 10px; font-size: 13px; line-height: 1.45; max-width: 92%; }
    .msg.CALLER { align-self: flex-end; background: #1e293b; border: 1px solid #334155; }
    .msg.AGENT { align-self: flex-start; background: rgba(34,197,94,.11); border: 1px solid rgba(34,197,94,.35); }
    .msg.SYSTEM { align-self: center; background: rgba(59,130,246,.12); border: 1px solid rgba(59,130,246,.35); font-size: 12px; text-align: center; }
    .msg .who { font-size: 11px; font-weight: 700; color: var(--muted); margin-bottom: 3px; }
    .msg .en { font-size: 12px; color: var(--muted); margin-top: 4px; }
    .emo-badge { display: inline-block; padding: 5px 12px; border-radius: 999px; font-size: 13px; font-weight: 700; }
    .emo-CALM_FOCUSED { background: rgba(34,197,94,.16); color: #86efac; border: 1px solid rgba(34,197,94,.4); }
    .emo-ANXIOUS_URGENT { background: rgba(245,158,11,.16); color: #fcd34d; border: 1px solid rgba(245,158,11,.45); }
    .emo-HIGH_PANIC { background: rgba(239,68,68,.2); color: #fca5a5; border: 1px solid rgba(239,68,68,.55); }
    .emo-SHOCK_SILENT { background: rgba(6,182,212,.16); color: #67e8f9; border: 1px solid rgba(6,182,212,.45); }
    .kv { display: grid; grid-template-columns: 1fr 1fr; gap: 8px; font-size: 13px; }
    .kv div { background: var(--panel2); border: 1px solid var(--border); border-radius: 8px; padding: 8px 10px; }
    .kv span { display: block; font-size: 11px; color: var(--muted); }
    .tags { display: flex; flex-wrap: wrap; gap: 6px; margin-top: 10px; }
    .tag { font-size: 12px; padding: 4px 9px; border-radius: 8px; background: rgba(239,68,68,.14); border: 1px solid rgba(239,68,68,.4); color: #fecaca; }
    .sms-link { display: inline-block; margin-top: 6px; color: #67e8f9; font-weight: 600; word-break: break-all; }
    .small { font-size: 12px; color: var(--muted); }
  </style>
</head>
<body>
  <header>
    <h1>
      <span>Emotion-Assisted Emergency Voice Agent</span>
      <span class="pill" id="wsPill">DISCONNECTED</span>
    </h1>
    <div class="row">
      <span class="pill" id="providerPill">Checking providers...</span>
      <button class="small" id="diagBtn" onclick="runDiagnostics()">Check Live APIs</button>
      <label class="small"><input type="checkbox" id="browserTtsChk" checked /> Browser voice fallback if stub audio</label>
    </div>
  </header>

  <main class="layout">
    <section>
      <div class="card">
        <h2>1. Call Controls &amp; Live Microphone</h2>
        <div class="row" style="margin-bottom: 10px;">
          <select id="langSelect">
            <option value="ta-IN" selected>Tamil / Tanglish (ta-IN)</option>
            <option value="en-IN">Indian English (en-IN)</option>
            <option value="hi-IN">Hindi (hi-IN)</option>
          </select>
          <label class="small"><input type="checkbox" id="lockLangChk" checked /> Keep Tamil/selected language</label>
          <input id="phoneInput" type="text" value="+919840099108" style="width: 145px;" />
          <button class="primary" id="startCallBtn" onclick="startCall()">Start Emergency Call</button>
          <button id="endCallBtn" onclick="endCall()" disabled>End Call</button>
        </div>

        <div class="row">
          <button id="micBtn" onclick="toggleMic()" disabled>Start Live Mic</button>
          <button id="flushBtn" onclick="flushUtterance(true)" disabled>Send Buffered Speech</button>
          <button class="cyan" id="silentBtn" onclick="triggerSilence()" disabled>Simulate &gt;3.5s Silence</button>
        </div>
        <div class="meter-wrap"><div class="meter-bar" id="rmsBar"></div></div>
        <div class="small" id="micHint" style="margin-top: 6px;">Start a call, then enable your microphone or send a text utterance below.</div>
      </div>

      <div class="card">
        <h2>2. Live Conversation &amp; Text / Scenario Input</h2>
        <div class="transcript" id="transcript"></div>
        <div class="row" style="margin-top: 10px;">
          <select id="profileSelect">
            <option value="auto" selected>Acoustic: Auto (Text Only)</option>
            <option value="calm">Acoustic: Calm</option>
            <option value="anxious">Acoustic: Anxious</option>
            <option value="panic">Acoustic: Screaming/Panic</option>
          </select>
          <input id="textInput" type="text" placeholder="Type Tamil, Tanglish, Hindi, or English..." style="flex: 1; min-width: 190px;" onkeydown="if(event.key==='Enter')sendText()" />
          <button id="sendTextBtn" onclick="sendText()" disabled>Send</button>
        </div>
        <div class="row" style="margin-top: 8px;">
          <button class="small" onclick="quickSend('panic', 'ஐயோ! ரத்தம் கொட்டுது! மூச்சு விடல!')">Sample Panic (Tamil)</button>
          <button class="small" onclick="quickSend('anxious', 'எங்க அப்பாக்கு நெஞ்சு வலி, மாரடைப்பு மாதிரி இருக்கு')">Sample Heart Attack (Tamil)</button>
          <button class="small" onclick="quickSend('anxious', 'accident aayiduchu near Anna Nagar, 2 per injured')">Sample Tanglish</button>
          <button class="small" onclick="quickSend('anxious', 'My father is having a heart attack and severe chest pain')">Sample Heart Attack (EN)</button>
          <button class="small" onclick="quickSend('calm', 'Patient is conscious and breathing, leg fracture near Guindy signal')">Sample Calm (EN)</button>
        </div>
      </div>
    </section>

    <section>
      <div class="card">
        <h2>3. Real-Time Emotion &amp; Acoustic Engine</h2>
        <div class="row" style="justify-content: space-between; margin-bottom: 10px;">
          <span class="emo-badge emo-CALM_FOCUSED" id="emoBadge">CALM_FOCUSED</span>
          <span class="small" id="emoMeta">score=0.00 | pace=1.0x | latency=0ms</span>
        </div>
        <div class="kv">
          <div><span>RMS Energy / Peak</span><strong id="mRms">0.000 / 0.000</strong></div>
          <div><span>Pitch (F0) / Jitter</span><strong id="mF0">0 Hz / 0.0 Hz</strong></div>
          <div><span>Speech Rate / Silence</span><strong id="mWpm">0 WPM / 0.0s</strong></div>
          <div><span>Call Status</span><strong id="mStatus">IDLE</strong></div>
        </div>
      </div>

      <div class="card">
        <h2>4. Mid-Call SMS Geolocation &amp; Ambulance Dispatch</h2>
        <div class="small" id="smsStatus">Waiting for emergency call...</div>
        <a class="sms-link" id="smsLink" href="#" target="_blank" style="display:none;"></a>
        <div id="ambBox" style="margin-top: 10px; font-size: 13px; color: #86efac;"></div>
      </div>

      <div class="card">
        <h2>5. Live Medical Triage &amp; Hospital ER Prep</h2>
        <div class="kv">
          <div><span>Triage Severity</span><strong id="tSeverity">UNKNOWN</strong></div>
          <div><span>Patients</span><strong id="tPatients">-</strong></div>
          <div><span>Consciousness</span><strong id="tConscious">UNKNOWN</strong></div>
          <div><span>Breathing</span><strong id="tBreathing">UNKNOWN</strong></div>
          <div><span>Bleeding</span><strong id="tBleeding">UNKNOWN</strong></div>
          <div><span>Landmark / GPS</span><strong id="tLocation">PENDING</strong></div>
        </div>
        <div class="tags" id="prepTags"></div>
      </div>
    </section>
  </main>

  <script>
    let voiceWs = null;
    let eventsWs = null;
    let currentCallId = null;
    let audioCtx = null;
    let activeSources = [];
    let nextPlayAt = 0;
    let playbackStartedAtMs = 0;
    let isAgentStreaming = false;
    let lastSpeakingPingAtMs = 0;
    let speechSynthActive = false;
    let speechSynthSafetyTimer = null;
    let mp3DecodeInFlight = false;
    let sarvamSttHealthy = true;
    let speechRec = null;
    let streamingAgentMsgEl = null;
    let streamingAgentChunks = [];
    let micStream = null;
    let micProcessor = null;
    let micActive = false;
    let speechChunks = [];
    let preRollChunks = [];
    let speechActive = false;
    let silenceSinceMs = 0;
    let noiseFloorRms = 0.008;
    let bargeInStreak = 0;

    function wsProto() { return location.protocol === "https:" ? "wss:" : "ws:"; }

    async function loadHealth() {
      try {
        const res = await fetch("/health");
        const h = await res.json();
        document.getElementById("providerPill").textContent =
          `Sarvam: ${h.providers.sarvam ? "CHECKING..." : "STUB"} · Exotel SMS: ${h.providers.exotel_sms ? "LIVE" : "SIM"} · AWS: ${h.providers.aws ? "CHECKING..." : "OFF"}`;
        if (h.providers.sarvam) {
          const dRes = await fetch("/api/v1/diagnostics?probe=true");
          const d = await dRes.json();
          const s = d.sarvam || {};
          const a = d.aws || {};
          sarvamSttHealthy = Boolean(s.stt_ok);
          const sStatus = `Sarvam STT:${s.stt_ok ? "OK" : "BROWSER_FALLBACK"} · TTS:${s.tts_ok ? "SARVAM" : (s.neural_fallback_ok ? "NEURAL_FALLBACK" : "STUB")}`;
          const aStatus = a.configured ? (a.fallback_active ? "AWS:FALLBACK" : "AWS:OK") : "AWS:OFF";
          document.getElementById("providerPill").textContent = `${sStatus} · ${aStatus}`;
        }
      } catch (_) {}
    }

    async function runDiagnostics() {
      const btn = document.getElementById("diagBtn");
      const pill = document.getElementById("providerPill");
      btn.disabled = true;
      btn.textContent = "Probing APIs...";
      try {
        const res = await fetch("/api/v1/diagnostics?probe=true");
        const d = await res.json();
        const s = d.sarvam || {};
        const a = d.aws || {};
        sarvamSttHealthy = Boolean(s.stt_ok);
        const sStatus = `Sarvam STT:${s.stt_ok ? "OK" : "FAIL"} LLM:${s.llm_ok ? "OK" : "FAIL"} TTS:${s.tts_ok ? "OK" : (s.neural_fallback_ok ? "NEURAL_FALLBACK" : "STUB")}`;
        const aStatus = a.configured ? (a.fallback_active ? "AWS:FALLBACK->SARVAM" : "AWS:OK") : "AWS:OFF";
        pill.textContent = `${sStatus} · ${aStatus}`;
        appendMsg(
          "SYSTEM",
          `API Probe -> ${sStatus} (${s.stt_latency_ms || 0}ms STT / ${s.llm_latency_ms || 0}ms LLM / ${s.tts_latency_ms || 0}ms TTS) | ${aStatus}`
        );
      } catch (err) {
        appendMsg("SYSTEM", `API Probe failed: ${err.message}`);
      } finally {
        btn.disabled = false;
        btn.textContent = "Check Live APIs";
      }
    }

    function connectEvents(callId) {
      if (eventsWs) eventsWs.close();
      eventsWs = new WebSocket(`${wsProto()}//${location.host}/ws/events?call_id=${encodeURIComponent(callId)}`);
      eventsWs.onmessage = (ev) => {
        const msg = JSON.parse(ev.data);
        handleAgentEvent(msg);
      };
    }

    function handleAgentEvent(ev) {
      if (ev.event_type === "incident.emotion_updated") {
        const p = ev.payload || {};
        const state = p.emotion_state || "CALM_FOCUSED";
        const badge = document.getElementById("emoBadge");
        badge.textContent = state;
        badge.className = `emo-badge emo-${state}`;
        document.getElementById("emoMeta").textContent =
          `score=${Number(p.score || 0).toFixed(2)} | pace=${p.pace || 1.0}x | tone=${p.tone || "-"}`;
        if (p.acoustic) {
          const a = p.acoustic;
          document.getElementById("mRms").textContent = `${Number(a.rms_energy).toFixed(3)} / ${Number(a.peak_rms).toFixed(3)}`;
          document.getElementById("mF0").textContent = `${Math.round(a.f0_mean_hz)} Hz / ${Number(a.f0_std_hz).toFixed(1)} Hz`;
          document.getElementById("mWpm").textContent = `${Math.round(a.estimated_wpm)} WPM / ${Number(a.silence_duration_s).toFixed(1)}s`;
        }
      } else if (ev.event_type === "sms.sent") {
        const p = ev.payload || {};
        if (p.location_token) {
          const localUrl = `${location.origin}/l/${p.location_token}`;
          document.getElementById("smsStatus").textContent = "SMS link sent! Click below to test caller GPS tap mid-call:";
          const a = document.getElementById("smsLink");
          a.href = localUrl;
          a.textContent = localUrl;
          a.style.display = "inline-block";
        }
        if (p.triage) updateTriage(p.triage);
      } else if (ev.event_type === "incident.triage_updated") {
        if (ev.payload && ev.payload.triage) updateTriage(ev.payload.triage);
      } else if (ev.event_type === "incident.location_locked") {
        const p = ev.payload || {};
        document.getElementById("tLocation").textContent = `${p.address_text} (${p.location_status})`;
      } else if (ev.event_type === "ambulance.assigned") {
        const p = ev.payload || {};
        document.getElementById("ambBox").innerHTML =
          `<b>DISPATCHED:</b> ${p.vehicle_number} (${p.ambulance_type}) · Driver: ${p.driver_name} (${p.driver_phone}) · ETA: <b>${p.eta_minutes} mins</b> (${p.distance_km} km)`;
      } else if (ev.event_type === "barge_in.detected") {
        stopPlayback();
        appendMsg("SYSTEM", "Barge-in detected: flushed agent audio");
      } else if (ev.event_type === "system.stt_retry") {
        sarvamSttHealthy = false;
        appendMsg("SYSTEM", "Sarvam STT unavailable — switching mic to Browser Speech Recognition fallback.");
        if (micActive && !speechRec) startBrowserSpeechRec();
      } else if (ev.event_type === "call.ended") {
        document.getElementById("mStatus").textContent = "ENDED";
      }
    }

    function updateTriage(t) {
      document.getElementById("tSeverity").textContent = t.triage_severity || "UNKNOWN";
      document.getElementById("tPatients").textContent = t.patient_count ?? "-";
      document.getElementById("tConscious").textContent = t.consciousness_status || "UNKNOWN";
      document.getElementById("tBreathing").textContent = t.breathing_status || "UNKNOWN";
      document.getElementById("tBleeding").textContent = t.bleeding_status || "UNKNOWN";
      if (t.address_text || t.spoken_landmark) {
        document.getElementById("tLocation").textContent = t.address_text || t.spoken_landmark;
      }
      const tags = document.getElementById("prepTags");
      tags.innerHTML = "";
      (t.hospital_prep_requirements || []).forEach((item) => {
        const s = document.createElement("span");
        s.className = "tag";
        s.textContent = item;
        tags.appendChild(s);
      });
    }

    function appendMsg(speaker, text, english = "", meta = "") {
      const box = document.getElementById("transcript");
      const div = document.createElement("div");
      div.className = `msg ${speaker}`;
      let html = `<div class="who">${speaker}${meta ? " · " + meta : ""}</div><div>${escapeHtml(text)}</div>`;
      if (english && english !== text) {
        html += `<div class="en">EN: ${escapeHtml(english)}</div>`;
      }
      div.innerHTML = html;
      box.appendChild(div);
      box.scrollTop = box.scrollHeight;
    }

    function escapeHtml(s) {
      return String(s).replace(/[&<>"']/g, (c) => ({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[c]));
    }

    function ensureAudioCtx() {
      if (!audioCtx) audioCtx = new (window.AudioContext || window.webkitAudioContext)();
      if (audioCtx.state === "suspended") audioCtx.resume();
    }

    function stopPlayback() {
      activeSources.forEach((src) => {
        try { src.onended = null; src.stop(); } catch (_) {}
      });
      activeSources = [];
      nextPlayAt = 0;
      playbackStartedAtMs = 0;
      speechSynthActive = false;
      if (speechSynthSafetyTimer) { clearTimeout(speechSynthSafetyTimer); speechSynthSafetyTimer = null; }
      if ("speechSynthesis" in window) window.speechSynthesis.cancel();
    }

    function isBotPlaying() {
      if (playbackStartedAtMs > 0 && (performance.now() - playbackStartedAtMs) > 20000) {
        stopPlayback();
        return false;
      }
      return activeSources.length > 0 || speechSynthActive || ("speechSynthesis" in window && window.speechSynthesis.speaking);
    }

    function playDecodedBuffer(buf, isQueuedChunk) {
      const src = audioCtx.createBufferSource();
      src.buffer = buf;
      src.connect(audioCtx.destination);
      const nowCtx = audioCtx.currentTime;
      const startAt = isQueuedChunk ? Math.max(nowCtx, nextPlayAt) : nowCtx;
      nextPlayAt = startAt + buf.duration;
      if (activeSources.length === 0) playbackStartedAtMs = performance.now();
      activeSources.push(src);
      src.onended = () => {
        activeSources = activeSources.filter((s) => s !== src);
        if (activeSources.length === 0 && !mp3DecodeInFlight) {
          nextPlayAt = 0;
          if (!isAgentStreaming && voiceWs && voiceWs.readyState === WebSocket.OPEN) {
            voiceWs.send(JSON.stringify({ type: "playback_ended" }));
          }
        }
      };
      src.start(startAt);
    }

    function playServerAudio(msg, isQueuedChunk = false) {
      if (!isQueuedChunk) stopPlayback();

      if (msg.audio_mp3_b64) {
        ensureAudioCtx();
        const raw = atob(msg.audio_mp3_b64);
        const bytes = new Uint8Array(raw.length);
        for (let i = 0; i < raw.length; i++) bytes[i] = raw.charCodeAt(i);
        mp3DecodeInFlight = true;
        audioCtx.decodeAudioData(
          bytes.buffer.slice(0),
          (decoded) => {
            mp3DecodeInFlight = false;
            playDecodedBuffer(decoded, isQueuedChunk);
          },
          () => {
            mp3DecodeInFlight = false;
          }
        );
        return;
      }

      const useFallbackVoice = document.getElementById("browserTtsChk").checked;
      if (msg.tts_provider === "local_tts_stub" && useFallbackVoice && "speechSynthesis" in window && msg.text_spoken) {
        const utter = new SpeechSynthesisUtterance(msg.text_spoken);
        utter.lang = msg.language || "ta-IN";
        const voices = window.speechSynthesis.getVoices ? window.speechSynthesis.getVoices() : [];
        const langPrefix = (utter.lang || "ta").split("-")[0].toLowerCase();
        const matchingVoice = voices.find((v) => v.lang && v.lang.toLowerCase() === utter.lang.toLowerCase())
          || voices.find((v) => v.lang && v.lang.toLowerCase().startsWith(langPrefix));
        if (matchingVoice) utter.voice = matchingVoice;
        utter.rate = Math.max(0.75, Math.min(1.2, Number(msg.pace || 1.0)));
        const finishSynth = () => {
          speechSynthActive = false;
          if (speechSynthSafetyTimer) { clearTimeout(speechSynthSafetyTimer); speechSynthSafetyTimer = null; }
          if (!isAgentStreaming && voiceWs && voiceWs.readyState === WebSocket.OPEN) {
            voiceWs.send(JSON.stringify({ type: "playback_ended" }));
          }
        };
        utter.onend = finishSynth;
        utter.onerror = finishSynth;
        speechSynthActive = true;
        playbackStartedAtMs = performance.now();
        if (speechSynthSafetyTimer) clearTimeout(speechSynthSafetyTimer);
        speechSynthSafetyTimer = setTimeout(finishSynth, 9000);
        window.speechSynthesis.speak(utter);
        return;
      }

      if (!msg.audio_b64) return;
      ensureAudioCtx();
      const raw = atob(msg.audio_b64);
      const bytes = new Uint8Array(raw.length);
      for (let i = 0; i < raw.length; i++) bytes[i] = raw.charCodeAt(i);
      const view = new DataView(bytes.buffer);
      const numSamples = Math.floor(bytes.length / 2);
      if (numSamples <= 0) return;
      const sr = msg.sample_rate || 16000;
      const buf = audioCtx.createBuffer(1, numSamples, sr);
      const ch = buf.getChannelData(0);
      for (let i = 0; i < numSamples; i++) {
        ch[i] = view.getInt16(i * 2, true) / 32768.0;
      }
      playDecodedBuffer(buf, isQueuedChunk);
    }

    function startCall() {
      ensureAudioCtx();
      document.getElementById("transcript").innerHTML = "";
      document.getElementById("ambBox").innerHTML = "";
      document.getElementById("smsLink").style.display = "none";
      document.getElementById("smsStatus").textContent = "Connecting emergency call...";

      voiceWs = new WebSocket(`${wsProto()}//${location.host}/ws/voice`);
      voiceWs.onopen = () => {
        document.getElementById("wsPill").textContent = "LIVE CALL";
        document.getElementById("wsPill").className = "pill live";
        voiceWs.send(JSON.stringify({
          type: "start",
          language: document.getElementById("langSelect").value,
          lock_language: document.getElementById("lockLangChk").checked,
          caller_phone: document.getElementById("phoneInput").value.trim() || "+919840099108",
          sample_rate: 16000
        }));
      };
      voiceWs.onmessage = (ev) => {
        const msg = JSON.parse(ev.data);
        if (msg.type === "started") {
          currentCallId = msg.call_id;
          document.getElementById("mStatus").textContent = `ACTIVE (${msg.call_id})`;
          document.getElementById("emoMeta").textContent = `answer_latency=${msg.answer_latency_ms}ms`;
          setCallButtons(true);
          connectEvents(currentCallId);
          appendMsg("AGENT", msg.text_spoken, msg.text_english, `${msg.language} · ${msg.tts_provider}`);
          playServerAudio(msg, false);
        } else if (msg.type === "caller_heard") {
          if (msg.caller_transcript) {
            appendMsg("CALLER", msg.caller_transcript, "", msg.emotion_state);
          }
          isAgentStreaming = true;
          streamingAgentMsgEl = null;
          streamingAgentChunks = [];
          stopPlayback();
        } else if (msg.type === "agent_chunk") {
          if (msg.text_spoken) {
            streamingAgentChunks.push(msg.text_spoken);
            const fullText = streamingAgentChunks.join(" ");
            if (!streamingAgentMsgEl) {
              const box = document.getElementById("transcript");
              const div = document.createElement("div");
              div.className = "msg AGENT";
              div.innerHTML = `<div class="who">AGENT · ${escapeHtml(msg.language || "")} · ${msg.pace}x · ${escapeHtml(msg.tts_provider || "")}</div><div class="body"></div><div class="en" style="display:none;"></div>`;
              box.appendChild(div);
              streamingAgentMsgEl = div;
            }
            streamingAgentMsgEl.querySelector(".body").textContent = fullText;
            const box = document.getElementById("transcript");
            box.scrollTop = box.scrollHeight;
            playServerAudio(msg, true);
          }
        } else if (msg.type === "agent_reply") {
          if (msg.streamed) {
            isAgentStreaming = false;
            if (streamingAgentMsgEl && msg.text_spoken) {
              const who = streamingAgentMsgEl.querySelector(".who");
              if (who) who.textContent = `AGENT · ${msg.language} · ${msg.pace}x · ${msg.llm_provider || "clinical"} · ${msg.tts_provider}`;
              const body = streamingAgentMsgEl.querySelector(".body");
              if (body) body.textContent = msg.text_spoken;
              const enEl = streamingAgentMsgEl.querySelector(".en");
              if (enEl && msg.text_english && msg.text_english !== msg.text_spoken) {
                enEl.textContent = `EN: ${msg.text_english}`;
                enEl.style.display = "block";
              }
            }
            streamingAgentMsgEl = null;
            streamingAgentChunks = [];
            if (!isBotPlaying() && voiceWs && voiceWs.readyState === WebSocket.OPEN) {
              voiceWs.send(JSON.stringify({ type: "playback_ended" }));
            }
            if (micActive) {
              document.getElementById("micHint").textContent = "Microphone live (16kHz): Listening... speak your full sentence; ~1.5s pause sends your turn.";
            }
            return;
          }
          if (msg.caller_transcript) {
            appendMsg("CALLER", msg.caller_transcript, "", msg.emotion_state);
          }
          if (msg.text_spoken) {
            appendMsg("AGENT", msg.text_spoken, msg.text_english, `${msg.language} · ${msg.pace}x · ${msg.llm_provider || "clinical"} · ${msg.tts_provider}`);
            playServerAudio(msg, false);
          }
        } else if (msg.type === "clear") {
          isAgentStreaming = false;
          streamingAgentMsgEl = null;
          streamingAgentChunks = [];
          stopPlayback();
        } else if (msg.type === "ended") {
          setCallButtons(false);
          stopMic();
        }
      };
      voiceWs.onclose = () => {
        document.getElementById("wsPill").textContent = "DISCONNECTED";
        document.getElementById("wsPill").className = "pill";
        setCallButtons(false);
        stopMic();
      };
    }

    function setCallButtons(active) {
      document.getElementById("startCallBtn").disabled = active;
      document.getElementById("endCallBtn").disabled = !active;
      document.getElementById("micBtn").disabled = !active;
      document.getElementById("flushBtn").disabled = !active;
      document.getElementById("silentBtn").disabled = !active;
      document.getElementById("sendTextBtn").disabled = !active;
    }

    function endCall() {
      stopPlayback();
      stopMic();
      if (voiceWs && voiceWs.readyState === WebSocket.OPEN) {
        voiceWs.send(JSON.stringify({ type: "stop" }));
        voiceWs.close();
      }
      setCallButtons(false);
    }

    function sendText() {
      const inp = document.getElementById("textInput");
      const text = inp.value.trim();
      if (!text || !voiceWs || voiceWs.readyState !== WebSocket.OPEN) return;
      const profile = document.getElementById("profileSelect").value;
      inp.value = "";
      appendMsg("CALLER", text, "", profile);
      voiceWs.send(JSON.stringify({ type: "text_turn", text, profile }));
    }

    function quickSend(profile, text) {
      if (!voiceWs || voiceWs.readyState !== WebSocket.OPEN) return;
      appendMsg("CALLER", text, "", profile);
      voiceWs.send(JSON.stringify({ type: "text_turn", text, profile }));
    }

    function triggerSilence() {
      if (!voiceWs || voiceWs.readyState !== WebSocket.OPEN) return;
      appendMsg("SYSTEM", "Simulating >3.5s caller silence...");
      voiceWs.send(JSON.stringify({ type: "silence_tick", seconds: 4.2 }));
    }

    function downsampleTo16kInt16(floatSamples, srcRate) {
      const targetRate = 16000;
      if (srcRate === targetRate) {
        const pcm = new Int16Array(floatSamples.length);
        for (let i = 0; i < floatSamples.length; i++) {
          const s = Math.max(-1, Math.min(1, floatSamples[i]));
          pcm[i] = s < 0 ? s * 0x8000 : s * 0x7fff;
        }
        return pcm;
      }
      const ratio = srcRate / targetRate;
      const outLen = Math.max(1, Math.floor(floatSamples.length / ratio));
      const pcm = new Int16Array(outLen);
      for (let i = 0; i < outLen; i++) {
        const idx = i * ratio;
        const i0 = Math.floor(idx);
        const i1 = Math.min(floatSamples.length - 1, i0 + 1);
        const frac = idx - i0;
        const s = Math.max(-1, Math.min(1, floatSamples[i0] + (floatSamples[i1] - floatSamples[i0]) * frac));
        pcm[i] = s < 0 ? s * 0x8000 : s * 0x7fff;
      }
      return pcm;
    }

    function int16ConcatToBase64(chunks) {
      let total = 0;
      chunks.forEach((c) => total += c.length);
      const merged = new Int16Array(total);
      let off = 0;
      chunks.forEach((c) => { merged.set(c, off); off += c.length; });
      const bytes = new Uint8Array(merged.buffer);
      let bin = "";
      for (let i = 0; i < bytes.length; i++) bin += String.fromCharCode(bytes[i]);
      return btoa(bin);
    }

    function startBrowserSpeechRec() {
      const Rec = window.SpeechRecognition || window.webkitSpeechRecognition;
      if (!Rec || speechRec) return;
      const rec = new Rec();
      rec.lang = document.getElementById("langSelect").value || "ta-IN";
      rec.continuous = true;
      rec.interimResults = false;
      rec.onresult = (event) => {
        if (!micActive || isBotPlaying()) return;
        for (let i = event.resultIndex; i < event.results.length; i++) {
          if (event.results[i].isFinal) {
            const text = (event.results[i][0]?.transcript || "").trim();
            if (text && voiceWs && voiceWs.readyState === WebSocket.OPEN) {
              appendMsg("CALLER", text, "", "browser_stt");
              voiceWs.send(JSON.stringify({ type: "text_turn", text, profile: "auto" }));
            }
          }
        }
      };
      rec.onerror = () => {};
      rec.onend = () => {
        if (micActive && !sarvamSttHealthy && speechRec === rec) {
          try { rec.start(); } catch (_) {}
        }
      };
      speechRec = rec;
      try {
        rec.start();
        document.getElementById("micHint").textContent = `Browser Speech Recognition (${rec.lang}) active — speak naturally.`;
      } catch (_) {}
    }

    function stopBrowserSpeechRec() {
      if (speechRec) {
        const rec = speechRec;
        speechRec = null;
        try { rec.onend = null; rec.stop(); } catch (_) {}
      }
    }

    function flushUtterance(manual = false) {
      if (!sarvamSttHealthy && speechRec) {
        speechChunks = [];
        preRollChunks = [];
        speechActive = false;
        return;
      }
      const chunksToSend = speechChunks.length ? speechChunks : (manual ? preRollChunks : []);
      if (!chunksToSend.length || !voiceWs || voiceWs.readyState !== WebSocket.OPEN) return;
      if (!manual && chunksToSend.length < 2) {
        speechChunks = [];
        speechActive = false;
        return;
      }
      const b64 = int16ConcatToBase64(chunksToSend);
      speechChunks = [];
      preRollChunks = [];
      speechActive = false;
      bargeInStreak = 0;
      if (micActive) {
        document.getElementById("micHint").textContent = "Sending speech to Sarvam STT...";
      }
      voiceWs.send(JSON.stringify({ type: "audio_utterance", pcm_b64: b64 }));
    }

    async function toggleMic() {
      if (micActive) { stopMic(); return; }
      ensureAudioCtx();
      try {
        micStream = await navigator.mediaDevices.getUserMedia({
          audio: { echoCancellation: true, noiseSuppression: true, autoGainControl: true, channelCount: 1 }
        });
        const source = audioCtx.createMediaStreamSource(micStream);
        micProcessor = audioCtx.createScriptProcessor(4096, 1, 1);
        const muteGain = audioCtx.createGain();
        muteGain.gain.value = 0;
        source.connect(micProcessor);
        micProcessor.connect(muteGain);
        muteGain.connect(audioCtx.destination);
        window._micDebugRefs = { source, micProcessor, muteGain };
        micActive = true;
        noiseFloorRms = 0.008;
        preRollChunks = [];
        speechChunks = [];
        speechActive = false;
        bargeInStreak = 0;
        document.getElementById("micBtn").textContent = "Stop Live Mic";
        document.getElementById("micBtn").className = "mic-on";
        document.getElementById("micHint").textContent = "Microphone live (16kHz): Listening... speak your full sentence; ~1.5s pause sends your turn.";
        if (!sarvamSttHealthy) startBrowserSpeechRec();

        micProcessor.onaudioprocess = (e) => {
          if (!micActive) return;
          const input = e.inputBuffer.getChannelData(0);
          let sum = 0;
          for (let i = 0; i < input.length; i++) sum += input[i] * input[i];
          const rms = Math.sqrt(sum / input.length);
          document.getElementById("rmsBar").style.width = `${Math.min(100, Math.round(rms * 350))}%`;

          const pcm16k = downsampleTo16kInt16(input, audioCtx.sampleRate);
          const now = performance.now();
          const botPlaying = isBotPlaying();
          const speechThresh = Math.min(0.032, Math.max(0.014, noiseFloorRms * 2.2));
          const bargeInThresh = Math.max(0.085, noiseFloorRms * 5.0);

          if (!speechActive) {
            preRollChunks.push(pcm16k);
            if (preRollChunks.length > 5) preRollChunks.shift();
            if (rms < speechThresh && !botPlaying) {
              noiseFloorRms = Math.max(0.004, Math.min(0.015, 0.92 * noiseFloorRms + 0.08 * rms));
            }
          }

          if (botPlaying) {
            // Require sustained loud speech after initial playback settle to avoid speaker-echo barge-in
            if (rms >= bargeInThresh && (now - playbackStartedAtMs > 450)) {
              bargeInStreak += 1;
              if (bargeInStreak >= 3) {
                isAgentStreaming = false;
                stopPlayback();
                if (voiceWs && voiceWs.readyState === WebSocket.OPEN) {
                  voiceWs.send(JSON.stringify({ type: "barge_in" }));
                }
                speechActive = true;
                lastSpeakingPingAtMs = now;
                document.getElementById("micHint").textContent = "Capturing voice (barge-in)...";
                speechChunks = preRollChunks.slice();
                preRollChunks = [];
                speechChunks.push(pcm16k);
                silenceSinceMs = now;
              }
            } else {
              bargeInStreak = 0;
            }
            return;
          }

          if (rms >= speechThresh) {
            if (!speechActive) {
              speechActive = true;
              lastSpeakingPingAtMs = now;
              document.getElementById("micHint").textContent = "Capturing full voice...";
              if (voiceWs && voiceWs.readyState === WebSocket.OPEN) {
                voiceWs.send(JSON.stringify({ type: "caller_speaking" }));
              }
              speechChunks = preRollChunks.slice();
              preRollChunks = [];
            } else if (now - lastSpeakingPingAtMs >= 1500) {
              lastSpeakingPingAtMs = now;
              if (voiceWs && voiceWs.readyState === WebSocket.OPEN) {
                voiceWs.send(JSON.stringify({ type: "caller_speaking" }));
              }
            }
            speechChunks.push(pcm16k);
            silenceSinceMs = now;
            if (speechChunks.length >= 180) flushUtterance();
          } else if (speechActive) {
            speechChunks.push(pcm16k);
            if (now - silenceSinceMs >= 1500) flushUtterance();
          }
        };
      } catch (err) {
        document.getElementById("micHint").textContent = `Mic access failed: ${err.message}`;
      }
    }

    function stopMic() {
      stopBrowserSpeechRec();
      if (micActive && speechChunks.length >= 2) {
        flushUtterance(false);
      }
      micActive = false;
      speechActive = false;
      speechChunks = [];
      preRollChunks = [];
      bargeInStreak = 0;
      if (micProcessor) { micProcessor.disconnect(); micProcessor = null; }
      if (micStream) { micStream.getTracks().forEach((t) => t.stop()); micStream = null; }
      window._micDebugRefs = null;
      const btn = document.getElementById("micBtn");
      btn.textContent = "Start Live Mic";
      btn.className = "";
      document.getElementById("rmsBar").style.width = "0%";
    }

    loadHealth();
  </script>
</body>
</html>"""
