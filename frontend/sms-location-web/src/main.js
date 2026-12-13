const COPY = {
  ta: {
    title: "உடனடி ஆம்புலன்ஸ் உதவிக்கு உங்கள் இடத்தைப் பகிரவும்",
    subtitle: "கீழே உள்ள பொத்தானை அழுத்தி 'Allow Location' கொடுங்கள். அருகிலுள்ள ஆம்புலன்ஸ் உடனே அனுப்பப்படும்.",
    shareBtn: "இடத்தைப் பகிரவும் / Share Accident Location",
    manualToggle: "GPS வேலை செய்யலையா? அடையாளத்தை உள்ளிடவும்",
    locating: "உங்கள் GPS இடம் பெறப்படுகிறது...",
    gpsDenied: "GPS அனுமதி கிடைக்கவில்லை. கீழே அருகிலுள்ள அடையாளத்தை உள்ளிட்டு உறுதிப்படுத்தவும்.",
    landmarkLabel: "அருகிலுள்ள கடை / பாலம் / அடையாளம்",
    confirmManual: "இடத்தை உறுதிப்படுத்தவும் / Confirm Spot",
    sentOk: "இடம் பெறப்பட்டது! அருகிலுள்ள ஆம்புலன்ஸ் ஏற்பாடு செய்யப்படுகிறது...",
    dispatchTitle: "ஆம்புலன்ஸ் கிளம்பிவிட்டது!",
    invalidToken: "இந்த லிங்க் காலாவதியாகிவிட்டது அல்லது தவறானது; ஆனால் கீழே இடத்தை உள்ளிடலாம்."
  },
  hi: {
    title: "तुरंत एम्बुलेंस सहायता के लिए अपना स्थान साझा करें",
    subtitle: "नीचे दिए बटन को दबाएँ और 'Allow Location' की अनुमति दें। नज़दीकी एम्बुलेंस तुरंत भेजी जाएगी।",
    shareBtn: "दुर्घटना स्थान साझा करें / Share Location",
    manualToggle: "GPS काम नहीं कर रहा? पास का लैंडमार्क दर्ज करें",
    locating: "आपकी सटीक GPS लोकेशन प्राप्त की जा रही है...",
    gpsDenied: "GPS अनुमति नहीं मिली। कृपया नीचे नज़दीकी लैंडमार्क या कोऑर्डिनेट्स दर्ज करें।",
    landmarkLabel: "नज़दीकी लैंडमार्क / चौराहा / मील का पत्थर",
    confirmManual: "स्थान की पुष्टि करें / Confirm Spot",
    sentOk: "स्थान प्राप्त हो गया! नज़दीकी एम्बुलेंस भेजी जा रही है...",
    dispatchTitle: "एम्बुलेंस रवाना हो गई है!",
    invalidToken: "यह लिंक समाप्त हो गया है या अमान्य है, लेकिन आप नीचे स्थान दर्ज कर सकते हैं।"
  },
  en: {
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
    invalidToken: "This link is expired or unrecognized, but you can still submit your landmark below."
  }
};

const API_BASE = (import.meta.env?.VITE_DISPATCH_API_URL || "").replace(/\/$/, "");

function extractToken() {
  const parts = window.location.pathname.split("/").filter(Boolean);
  const idx = parts.indexOf("l");
  if (idx >= 0 && parts[idx + 1]) return parts[idx + 1];
  const params = new URLSearchParams(window.location.search);
  return params.get("token") || parts[parts.length - 1] || "demo";
}

const TOKEN = extractToken();
let lang = "ta";

const el = (id) => document.getElementById(id);

function applyCopy() {
  const c = COPY[lang];
  el("title").textContent = c.title;
  el("subtitle").textContent = c.subtitle;
  el("shareBtn").textContent = c.shareBtn;
  el("manualToggleBtn").textContent = c.manualToggle;
  el("landmarkLabel").textContent = c.landmarkLabel;
  el("confirmManualBtn").textContent = c.confirmManual;
  document.querySelectorAll(".lang-btn").forEach((b) => {
    b.classList.toggle("active", b.dataset.lang === lang);
  });
}

function setStatus(msg, kind) {
  const box = el("statusBox");
  box.textContent = msg;
  box.className = `status ${kind}`;
}

function showFallback() {
  el("fallbackBox").hidden = false;
}

function updateCoordReadout() {
  const lat = parseFloat(el("latInput").value) || 0;
  const lng = parseFloat(el("lngInput").value) || 0;
  el("coordReadout").textContent = `${lat.toFixed(5)}, ${lng.toFixed(5)}`;
}

function renderDispatch(data) {
  if (!data || !data.assigned_ambulance) return;
  const a = data.assigned_ambulance;
  const etaMins =
    a.eta_minutes ||
    (data.estimated_eta_seconds ? Math.max(1, Math.round(data.estimated_eta_seconds / 60)) : 5);
  el("dispatchTitle").textContent = COPY[lang].dispatchTitle;
  el("dispatchMeta").innerHTML =
    `<div><b>Vehicle:</b> ${a.vehicle_number} (${a.ambulance_type})</div>` +
    `<div><b>ETA:</b> ${etaMins} mins</div>` +
    `<div><b>Driver:</b> ${a.driver_name} · <a style="color:#93c5fd" href="tel:${a.driver_phone}">${a.driver_phone}</a></div>` +
    `<div><b>Spot:</b> ${data.address_text || "GPS Locked"}</div>`;
  el("dispatchBox").hidden = false;
}

async function postLocation(payload) {
  const res = await fetch(`${API_BASE}/api/v1/location-link/${encodeURIComponent(TOKEN)}`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload)
  });
  const data = await res.json();
  if (!res.ok) throw new Error(data.detail || data.error || "Location submission failed");
  setStatus(COPY[lang].sentOk, "ok");
  renderDispatch(data);
}

function shareGPS() {
  const btn = el("shareBtn");
  if (!navigator.geolocation) {
    setStatus(COPY[lang].gpsDenied, "err");
    showFallback();
    return;
  }
  btn.disabled = true;
  setStatus(COPY[lang].locating, "ok");
  navigator.geolocation.getCurrentPosition(
    async (pos) => {
      try {
        await postLocation({
          lat: pos.coords.latitude,
          lng: pos.coords.longitude,
          accuracy: pos.coords.accuracy,
          source: "gps",
          landmark_note: el("landmarkInput").value.trim()
        });
      } catch (err) {
        setStatus(err.message, "err");
        showFallback();
      } finally {
        btn.disabled = false;
      }
    },
    () => {
      btn.disabled = false;
      setStatus(COPY[lang].gpsDenied, "err");
      showFallback();
    },
    { enableHighAccuracy: true, timeout: 8000, maximumAge: 0 }
  );
}

async function submitManual() {
  const lat = parseFloat(el("latInput").value);
  const lng = parseFloat(el("lngInput").value);
  const landmark = el("landmarkInput").value.trim();
  try {
    await postLocation({
      lat: Number.isNaN(lat) ? 13.0827 : lat,
      lng: Number.isNaN(lng) ? 80.2707 : lng,
      accuracy: 35,
      source: "manual",
      landmark_note: landmark,
      address_text: landmark || "Manual Pin Location"
    });
  } catch (err) {
    setStatus(err.message, "err");
  }
}

async function pollStatus() {
  try {
    const res = await fetch(`${API_BASE}/api/v1/location-link/${encodeURIComponent(TOKEN)}`);
    if (!res.ok) {
      el("warnBox").textContent = COPY[lang].invalidToken;
      el("warnBox").hidden = false;
      return;
    }
    el("warnBox").hidden = true;
    const data = await res.json();
    if (data.language && data.language.startsWith("hi")) lang = "hi";
    else if (data.language && data.language.startsWith("en")) lang = "en";
    applyCopy();
    if (data.assigned_ambulance) renderDispatch(data);
  } catch (_) {}
}

document.querySelectorAll(".lang-btn").forEach((btn) => {
  btn.addEventListener("click", () => {
    lang = btn.dataset.lang;
    applyCopy();
  });
});

el("shareBtn").addEventListener("click", shareGPS);
el("manualToggleBtn").addEventListener("click", showFallback);
el("confirmManualBtn").addEventListener("click", submitManual);
el("latInput").addEventListener("input", updateCoordReadout);
el("lngInput").addEventListener("input", updateCoordReadout);

applyCopy();
pollStatus();
setInterval(pollStatus, 3000);
