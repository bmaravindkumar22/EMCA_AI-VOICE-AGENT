"""Zero-dependency, sub-30KB bilingual (Tamil + English) SMS Geolocation Micro-Webpage (Section 8)."""

from __future__ import annotations

import html


def render_location_page(token: str, language: str = "ta-IN", call_found: bool = True) -> str:
    """Render mobile-first HTML5 geolocation + manual landmark fallback + live dispatch confirmation."""
    safe_token = html.escape(token, quote=True)
    default_lang = "ta" if language.startswith("ta") else "en"
    invalid_banner = (
        ""
        if call_found
        else '<div class="warn">This emergency link is expired or unrecognized, but you can still submit your landmark below.</div>'
    )

    return f"""<!DOCTYPE html>
<html lang="{default_lang}">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0, maximum-scale=1.0" />
  <title>Emergency Ambulance Location | அவசர ஆம்புலன்ஸ்</title>
  <style>
    :root {{
      --bg: #0b1220; --card: #131c2e; --border: #24324d;
      --red: #ef4444; --green: #22c55e; --amber: #f59e0b;
      --text: #f8fafc; --muted: #94a3b8;
    }}
    * {{ box-sizing: border-box; font-family: system-ui, -apple-system, sans-serif; }}
    body {{ margin: 0; background: var(--bg); color: var(--text); padding: 16px; display: flex; justify-content: center; }}
    .wrap {{ width: 100%; max-width: 460px; }}
    .card {{ background: var(--card); border: 1px solid var(--border); border-radius: 16px; padding: 20px; box-shadow: 0 12px 32px rgba(0,0,0,.35); }}
    .top {{ display: flex; justify-content: space-between; align-items: center; margin-bottom: 12px; }}
    .badge {{ background: rgba(239,68,68,.18); color: #fca5a5; border: 1px solid rgba(239,68,68,.4); padding: 4px 10px; border-radius: 999px; font-size: 12px; font-weight: 700; }}
    .lang-btn {{ background: #1e293b; color: var(--text); border: 1px solid var(--border); padding: 6px 10px; border-radius: 8px; cursor: pointer; font-size: 12px; }}
    h1 {{ font-size: 20px; margin: 6px 0 8px; line-height: 1.3; }}
    p {{ color: var(--muted); font-size: 14px; line-height: 1.45; margin: 0 0 16px; }}
    .btn-primary {{
      width: 100%; border: 0; border-radius: 12px; padding: 16px; font-size: 17px; font-weight: 700;
      background: var(--red); color: #fff; cursor: pointer; box-shadow: 0 6px 20px rgba(239,68,68,.35);
    }}
    .btn-primary:disabled {{ opacity: .6; cursor: wait; }}
    .btn-secondary {{
      width: 100%; border: 1px solid var(--border); border-radius: 10px; padding: 12px; font-size: 15px; font-weight: 600;
      background: #1e293b; color: #fff; cursor: pointer; margin-top: 10px;
    }}
    .status {{ margin-top: 14px; padding: 12px; border-radius: 10px; background: #0f172a; border: 1px solid var(--border); font-size: 14px; display: none; }}
    .status.ok {{ display: block; border-color: rgba(34,197,94,.5); background: rgba(34,197,94,.12); }}
    .status.err {{ display: block; border-color: rgba(245,158,11,.5); background: rgba(245,158,11,.12); }}
    .warn {{ background: rgba(245,158,11,.14); border: 1px solid rgba(245,158,11,.45); color: #fde68a; padding: 10px; border-radius: 10px; font-size: 13px; margin-bottom: 12px; }}
    .fallback {{ display: none; margin-top: 16px; border-top: 1px solid var(--border); padding-top: 14px; }}
    label {{ display: block; font-size: 13px; color: var(--muted); margin-bottom: 6px; }}
    input {{ width: 100%; padding: 11px 12px; border-radius: 10px; border: 1px solid var(--border); background: #0f172a; color: #fff; font-size: 14px; margin-bottom: 10px; }}
    .grid2 {{ display: grid; grid-template-columns: 1fr 1fr; gap: 8px; }}
    .dispatch-box {{ display: none; margin-top: 16px; padding: 14px; border-radius: 12px; border: 1px solid rgba(34,197,94,.5); background: rgba(34,197,94,.1); }}
    .dispatch-box h2 {{ margin: 0 0 8px; font-size: 17px; color: #86efac; }}
    .meta {{ font-size: 14px; line-height: 1.5; }}
  </style>
</head>
<body>
  <div class="wrap">
    <div class="card">
      <div class="top">
        <span class="badge">SOS · 108 EMERGENCY</span>
        <button class="lang-btn" id="langBtn" type="button" onclick="toggleLang()">English / தமிழ்</button>
      </div>
      {invalid_banner}
      <h1 id="title"></h1>
      <p id="subtitle"></p>

      <button class="btn-primary" id="shareBtn" type="button" onclick="shareGPS()"></button>
      <button class="btn-secondary" id="manualToggleBtn" type="button" onclick="showFallback()"></button>

      <div class="status" id="statusBox"></div>

      <div class="fallback" id="fallbackBox">
        <label id="landmarkLabel"></label>
        <input id="landmarkInput" type="text" placeholder="e.g. Near Anna Nagar Arch / Metro Pillar 42" />
        <div class="grid2">
          <div>
            <label>Latitude</label>
            <input id="latInput" type="number" step="0.00001" value="13.08500" />
          </div>
          <div>
            <label>Longitude</label>
            <input id="lngInput" type="number" step="0.00001" value="80.21010" />
          </div>
        </div>
        <button class="btn-primary" id="confirmManualBtn" type="button" onclick="submitManual()"></button>
      </div>

      <div class="dispatch-box" id="dispatchBox">
        <h2 id="dispatchTitle"></h2>
        <div class="meta" id="dispatchMeta"></div>
      </div>
    </div>
  </div>

  <script>
    const TOKEN = "{safe_token}";
    let lang = "{default_lang}";
    const COPY = {{
      ta: {{
        title: "உடனடி ஆம்புலன்ஸ் உதவிக்கு உங்கள் இடத்தைப் பகிரவும்",
        subtitle: "கீழே உள்ள பொத்தானை அழுத்தி 'Allow Location' கொடுங்கள். அருகிலுள்ள ஆம்புலன்ஸ் உடனே அனுப்பப்படும்.",
        shareBtn: "இடத்தைப் பகிரவும் / Share Accident Location",
        manualToggle: "GPS வேலை செய்யலையா? அடையாளத்தை உள்ளிடவும்",
        locating: "உங்கள் GPS இடம் பெறப்படுகிறது...",
        gpsDenied: "GPS அனுமதி கிடைக்கவில்லை. கீழே அருகிலுள்ள அடையாளத்தை உள்ளிட்டு உறுதிப்படுத்தவும்.",
        landmarkLabel: "அருகிலுள்ள கடை / பாலம் / அடையாளம்",
        confirmManual: "இடத்தை உறுதிப்படுத்தவும் / Confirm Spot",
        sentOk: "இடம் பெறப்பட்டது! ஆம்புலன்ஸ் ஏற்பாடு செய்யப்படுகிறது...",
        dispatchTitle: "ஆம்புலன்ஸ் கிளம்பிவிட்டது!",
      }},
      en: {{
        title: "Share Exact Accident Location",
        subtitle: "Tap the button below and allow browser GPS so we can dispatch the nearest ambulance immediately.",
        shareBtn: "Share Accident Location",
        manualToggle: "GPS not working? Enter landmark manually",
        locating: "Fetching high-accuracy GPS coordinates...",
        gpsDenied: "Could not read GPS automatically. Enter the nearest landmark or pin coordinates below.",
        landmarkLabel: "Nearby landmark / junction / milestone",
        confirmManual: "Confirm Spot",
        sentOk: "Location received! Dispatching nearest ambulance...",
        dispatchTitle: "Ambulance Dispatched!",
      }}
    }};

    function applyCopy() {{
      const c = COPY[lang];
      document.getElementById("title").textContent = c.title;
      document.getElementById("subtitle").textContent = c.subtitle;
      document.getElementById("shareBtn").textContent = c.shareBtn;
      document.getElementById("manualToggleBtn").textContent = c.manualToggle;
      document.getElementById("landmarkLabel").textContent = c.landmarkLabel;
      document.getElementById("confirmManual").textContent = c.confirmManual;
    }}

    function toggleLang() {{
      lang = lang === "ta" ? "en" : "ta";
      applyCopy();
    }}

    function setStatus(msg, kind) {{
      const el = document.getElementById("statusBox");
      el.textContent = msg;
      el.className = "status " + kind;
    }}

    function showFallback() {{
      document.getElementById("fallbackBox").style.display = "block";
    }}

    function renderDispatch(data) {{
      if (!data || !data.assigned_ambulance) return;
      const a = data.assigned_ambulance;
      const box = document.getElementById("dispatchBox");
      document.getElementById("dispatchTitle").textContent = COPY[lang].dispatchTitle;
      document.getElementById("dispatchMeta").innerHTML =
        `<div><b>Vehicle:</b> ${{a.vehicle_number}} (${{a.ambulance_type}})</div>` +
        `<div><b>ETA:</b> ${{a.eta_minutes}} mins (${{a.distance_km}} km)</div>` +
        `<div><b>Driver:</b> ${{a.driver_name}} · <a style="color:#93c5fd" href="tel:${{a.driver_phone}}">${{a.driver_phone}}</a></div>` +
        `<div><b>Spot:</b> ${{data.address_text || "GPS Locked"}}</div>`;
      box.style.display = "block";
    }}

    async function postLocation(payload) {{
      const res = await fetch(`/api/v1/location-link/${{encodeURIComponent(TOKEN)}}`, {{
        method: "POST",
        headers: {{ "Content-Type": "application/json" }},
        body: JSON.stringify(payload)
      }});
      const data = await res.json();
      if (!res.ok) throw new Error(data.detail || data.error || "Submission failed");
      setStatus(COPY[lang].sentOk, "ok");
      renderDispatch(data);
    }}

    function shareGPS() {{
      const btn = document.getElementById("shareBtn");
      if (!navigator.geolocation) {{
        setStatus(COPY[lang].gpsDenied, "err");
        showFallback();
        return;
      }}
      btn.disabled = true;
      setStatus(COPY[lang].locating, "ok");
      navigator.geolocation.getCurrentPosition(
        async (pos) => {{
          try {{
            await postLocation({{
              lat: pos.coords.latitude,
              lng: pos.coords.longitude,
              accuracy: pos.coords.accuracy,
              source: "gps",
              landmark_note: document.getElementById("landmarkInput").value.trim()
            }});
          }} catch (e) {{
            setStatus(e.message, "err");
            showFallback();
          }} finally {{
            btn.disabled = false;
          }}
        }},
        () => {{
          btn.disabled = false;
          setStatus(COPY[lang].gpsDenied, "err");
          showFallback();
        }},
        {{ enableHighAccuracy: true, timeout: 8000, maximumAge: 0 }}
      );
    }}

    async function submitManual() {{
      const lat = parseFloat(document.getElementById("latInput").value);
      const lng = parseFloat(document.getElementById("lngInput").value);
      const landmark = document.getElementById("landmarkInput").value.trim();
      try {{
        await postLocation({{
          lat: isNaN(lat) ? 13.0850 : lat,
          lng: isNaN(lng) ? 80.2101 : lng,
          accuracy: 35,
          source: "manual",
          landmark_note: landmark,
          address_text: landmark || "Manual Pin Location"
        }});
      }} catch (e) {{
        setStatus(e.message, "err");
      }}
    }}

    async function pollExisting() {{
      try {{
        const res = await fetch(`/api/v1/location-link/${{encodeURIComponent(TOKEN)}}`);
        if (res.ok) {{
          const data = await res.json();
          if (data.assigned_ambulance) renderDispatch(data);
        }}
      }} catch (_) {{}}
    }}

    applyCopy();
    pollExisting();
    setInterval(pollExisting, 3000);
  </script>
</body>
</html>"""
