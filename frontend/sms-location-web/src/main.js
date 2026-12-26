const COPY = {
  ta: {
    finding: "அருகிலுள்ள ஆம்புலன்ஸைத் தேடுகிறோம்", on_the_way: "ஆம்புலன்ஸ் வருகிறது", arrived: "ஆம்புலன்ஸ் வந்துவிட்டது", to_hospital: "மருத்துவமனைக்குச் செல்கிறது", done: "மருத்துவமனையில் ஒப்படைக்கப்பட்டது", cancelled: "இந்த அழைப்பு ரத்து செய்யப்பட்டது", unit: "நிமிடங்கள்", stay: "நோயாளியுடன் இருங்கள். ஃபோனை அருகில் வைத்திருங்கள்.", call: "ஓட்டுநரை அழைக்க", steps: ["இடம் கிடைத்தது", "ஆம்புலன்ஸ் வருகிறது", "வந்துவிட்டது", "மருத்துவமனைக்கு"],
    title: "உடனடி ஆம்புலன்ஸ் உதவிக்கு உங்கள் இடத்தைப் பகிரவும்",
    subtitle: "கீழே உள்ள பொத்தானை அழுத்தி 'Allow Location' கொடுங்கள். அருகிலுள்ள ஆம்புலன்ஸ் உடனே அனுப்பப்படும்.",
    shareBtn: "இடத்தைப் பகிரவும்",
    manualToggle: "GPS வேலை செய்யலையா? வரைபடத்தில் குறிக்கவும்",
    mapHint: "விபத்து நடந்த இடத்தை வரைபடத்தில் தொடவும்.",
    locating: "உங்கள் GPS இடம் பெறப்படுகிறது...",
    gpsDenied: "GPS அனுமதி கிடைக்கவில்லை. கீழே வரைபடத்தில் இடத்தைக் குறிக்கவும்.",
    landmarkLabel: "அருகிலுள்ள கடை / பாலம் / அடையாளம்",
    confirmManual: "இடத்தை உறுதிப்படுத்தவும் / Confirm Spot",
    sentOk: "இடம் பெறப்பட்டது! அருகிலுள்ள ஆம்புலன்ஸ் ஏற்பாடு செய்யப்படுகிறது...",
    dispatchTitle: "ஆம்புலன்ஸ் கிளம்பிவிட்டது!",
    invalidToken: "இந்த லிங்க் காலாவதியாகிவிட்டது அல்லது தவறானது; அவசர எண்ணை மீண்டும் அழைக்கவும்."
  },
  hi: {
    finding: "नज़दीकी एम्बुलेंस खोज रहे हैं", on_the_way: "एम्बुलेंस रास्ते में है", arrived: "एम्बुलेंस पहुँच गई है", to_hospital: "अस्पताल ले जा रहे हैं", done: "अस्पताल पहुँचा दिया गया", cancelled: "यह कॉल रद्द कर दी गई", unit: "मिनट", stay: "मरीज़ के पास रहें। फ़ोन पास रखें।", call: "ड्राइवर को कॉल करें", steps: ["लोकेशन मिली", "रास्ते में", "पहुँच गई", "अस्पताल की ओर"],
    title: "तुरंत एम्बुलेंस सहायता के लिए अपना स्थान साझा करें",
    subtitle: "नीचे दिए बटन को दबाएँ और 'Allow Location' की अनुमति दें। नज़दीकी एम्बुलेंस तुरंत भेजी जाएगी।",
    shareBtn: "दुर्घटना स्थान साझा करें",
    manualToggle: "GPS काम नहीं कर रहा? नक्शे पर चुनें",
    mapHint: "दुर्घटना की जगह को नक्शे पर छुएँ।",
    locating: "आपकी सटीक GPS लोकेशन प्राप्त की जा रही है...",
    gpsDenied: "GPS अनुमति नहीं मिली। कृपया नीचे नक्शे पर जगह चुनें।",
    landmarkLabel: "नज़दीकी लैंडमार्क / चौराहा / मील का पत्थर",
    confirmManual: "स्थान की पुष्टि करें / Confirm Spot",
    sentOk: "स्थान प्राप्त हो गया! नज़दीकी एम्बुलेंस भेजी जा रही है...",
    dispatchTitle: "एम्बुलेंस रवाना हो गई है!",
    invalidToken: "यह लिंक समाप्त हो गया है या अमान्य है, आपातकालीन नंबर पर दोबारा कॉल करें।"
  },
  en: {
    finding: "Finding the nearest ambulance", on_the_way: "Ambulance on the way", arrived: "The ambulance has arrived", to_hospital: "Going to hospital", done: "Handed over at hospital", cancelled: "This call was cancelled", unit: "minutes", stay: "Stay with the patient. Keep your phone close.", call: "Call driver", steps: ["Location received", "On the way", "Arrived", "To hospital"],
    title: "Share Exact Accident Location",
    subtitle: "Tap the button below and allow browser GPS so we can dispatch the nearest ambulance immediately.",
    shareBtn: "Share Accident Location",
    manualToggle: "GPS not working? Mark it on a map",
    mapHint: "Tap the map where the accident happened.",
    locating: "Fetching high-accuracy GPS coordinates...",
    gpsDenied: "Your phone did not share GPS. Mark the spot on the map below.",
    landmarkLabel: "Nearby landmark / junction / milestone",
    confirmManual: "Confirm Spot",
    sentOk: "Location received! Dispatching nearest ambulance...",
    dispatchTitle: "Ambulance Dispatched!",
    invalidToken: "This link is expired or unrecognized, call the emergency number again."
  }
};

const LEAFLET = "https://unpkg.com/leaflet@1.9.4/dist/leaflet";
const TOKEN = window.location.pathname.split("/").filter(Boolean).pop();
const URL_PATH = `/api/v1/location-link/${encodeURIComponent(TOKEN)}`;
const el = (id) => document.getElementById(id);
let lang = "ta";
let pin = null;
let map = null;
let marker = null;
let statusKey = null;

function applyCopy() {
  const c = COPY[lang];
  document.documentElement.lang = lang;
  for (const [id, key] of [
    ["title", "title"], ["subtitle", "subtitle"], ["shareBtn", "shareBtn"],
    ["manualToggleBtn", "manualToggle"], ["mapHint", "mapHint"],
    ["landmarkLabel", "landmarkLabel"], ["confirmManualBtn", "confirmManual"]
  ]) el(id).textContent = c[key];
  if (statusKey) el("statusBox").textContent = c[statusKey] || statusKey;
  document.querySelectorAll("[data-lang]").forEach((b) => b.classList.toggle("active", b.dataset.lang === lang));
}

function setStatus(key, kind) {
  statusKey = key;
  const box = el("statusBox");
  box.textContent = COPY[lang][key] || key;
  box.className = `status ${kind}`;
  box.hidden = false;
}

let leaflet = null;
function loadLeaflet() {
  leaflet ??= new Promise((resolve, reject) => {
    const css = document.createElement("link");
    css.rel = "stylesheet";
    css.href = `${LEAFLET}.css`;
    const script = document.createElement("script");
    script.src = `${LEAFLET}.js`;
    script.onload = resolve;
    script.onerror = () => reject(new Error("Map could not load. Stay on the call and tell us where you are."));
    document.head.append(css, script);
  });
  return leaflet;
}

async function showMap() {
  el("manualBox").hidden = false;
  if (map) return;
  try {
    await loadLeaflet();
  } catch (err) {
    console.error(err);
    setStatus(err.message, "err");
    return;
  }
  map = window.L.map("map").setView([11.1, 78.6], 7);
  window.L.tileLayer("https://tile.openstreetmap.org/{z}/{x}/{y}.png", {
    maxZoom: 19,
    attribution: "&copy; OpenStreetMap"
  }).addTo(map);
  map.on("click", (e) => {
    pin = e.latlng;
    if (marker) marker.setLatLng(pin);
    else marker = window.L.circleMarker(pin, { radius: 10, color: "#c4261d", fillOpacity: 0.8 }).addTo(map);
    el("confirmManualBtn").disabled = false;
  });
}

const STEP_OF = { finding: 0, on_the_way: 1, arrived: 2, to_hospital: 3, done: 4 };
let tracking = null;
let trackMap = null;
let trackLayer = null;
let framed = "";

function renderTracking() {
  const t = tracking;
  const active = Boolean(t && t.stage !== "waiting_location");
  el("track").hidden = !active;
  el("ask").hidden = active;
  if (!active) return;
  const c = COPY[lang];
  el("statusBox").hidden = true;
  el("stageTitle").textContent = c[t.stage] || t.stage;
  const eta = t.eta_seconds ? Math.max(1, Math.round(t.eta_seconds / 60)) : null;
  el("etaValue").textContent = eta ?? "";
  el("etaUnit").textContent = eta ? c.unit : "";
  el("stageNote").textContent = ["done", "cancelled"].includes(t.stage) ? "" : c.stay;

  const step = STEP_OF[t.stage] ?? -1;
  el("steps").replaceChildren(...c.steps.map((label, i) => {
    const li = document.createElement("li");
    li.textContent = label;
    if (i <= step) li.className = i === step ? "now" : "done";
    return li;
  }));

  const a = t.ambulance;
  el("crew").hidden = !a;
  if (a) {
    el("crewVehicle").textContent = `${a.vehicle_number} ${a.ambulance_type}`;
    el("crewName").textContent = a.driver_name;
    el("crewCall").textContent = c.call;
    el("crewCall").href = `tel:${a.driver_phone}`;
  }
  drawTrip(t).catch((err) => console.error("Map failed", err));
}

async function drawTrip(t) {
  const a = t.ambulance;
  const points = [t.scene, a && a.lat != null ? a : null].filter(Boolean);
  el("trackMap").hidden = !points.length;
  if (!points.length) return;
  await loadLeaflet();
  const L = window.L;
  if (!trackMap) {
    trackMap = L.map("trackMap", { zoomControl: false }).setView([points[0].lat, points[0].lng], 14);
    L.tileLayer("https://tile.openstreetmap.org/{z}/{x}/{y}.png", { maxZoom: 19, attribution: "&copy; OpenStreetMap" }).addTo(trackMap);
    trackLayer = L.layerGroup().addTo(trackMap);
  }
  trackMap.invalidateSize();
  trackLayer.clearLayers();
  const pin = (p, kind) => L.marker([p.lat, p.lng], {
    icon: L.divIcon({ className: `pin pin-${kind}`, iconSize: kind === "amb" ? [44, 44] : [18, 18] }),
    keyboard: false
  }).addTo(trackLayer);
  if (t.scene) pin(t.scene, "scene");
  if (t.destination && t.stage === "to_hospital") pin(t.destination, "hospital");
  if (a && a.lat != null) pin(a, "amb");
  if (a && a.lat != null && t.destination) {
    // A straight line between the two, not the road route.
    L.polyline([[a.lat, a.lng], [t.destination.lat, t.destination.lng]], { color: "#0e2740", weight: 3, dashArray: "2 8" }).addTo(trackLayer);
  }
  // Reframe only when the trip changes stage, so the caller can move the map.
  if (framed !== t.stage) {
    framed = t.stage;
    const frame = [a, t.destination || t.scene].filter((p) => p && p.lat != null).map((p) => [p.lat, p.lng]);
    if (frame.length) trackMap.fitBounds(frame, { padding: [44, 44], maxZoom: 16 });
  }
}

async function postLocation(payload) {
  const res = await fetch(URL_PATH, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ ...payload, landmark_note: el("landmarkInput").value.trim() })
  });
  const data = await res.json().catch(() => ({}));
  if (!res.ok) throw new Error(data.detail || `Location not saved (${res.status}). Stay on the call.`);
  setStatus("sentOk", "ok");
  await pollStatus();
}

async function send(payload, button) {
  button.disabled = true;
  try {
    await postLocation(payload);
  } catch (err) {
    console.error(err);
    setStatus(err.message, "err");
  } finally {
    button.disabled = false;
  }
}

function gpsFailed(err) {
  console.error("GPS failed", err);
  el("shareBtn").disabled = false;
  setStatus("gpsDenied", "err");
  showMap();
}

function shareGPS() {
  if (!navigator.geolocation) return gpsFailed(new Error("geolocation unsupported"));
  el("shareBtn").disabled = true;
  setStatus("locating", "ok");
  navigator.geolocation.getCurrentPosition(
    (pos) => send({
      lat: pos.coords.latitude,
      lng: pos.coords.longitude,
      accuracy: pos.coords.accuracy,
      source: "gps"
    }, el("shareBtn")),
    gpsFailed,
    { enableHighAccuracy: true, timeout: 8000, maximumAge: 0 }
  );
}

async function pollStatus() {
  try {
    const res = await fetch(URL_PATH);
    if (res.status === 404) return setStatus("invalidToken", "err");
    if (!res.ok) throw new Error(`Status check failed (${res.status})`);
    const data = await res.json();
    tracking = data.tracking;
    renderTracking();
  } catch (err) {
    console.error(err);
  }
}

document.querySelectorAll("[data-lang]").forEach((btn) => {
  btn.addEventListener("click", () => {
    lang = btn.dataset.lang;
    applyCopy();
    renderTracking();
  });
});
el("shareBtn").addEventListener("click", shareGPS);
el("manualToggleBtn").addEventListener("click", showMap);
el("confirmManualBtn").addEventListener("click", () => {
  send({ lat: pin.lat, lng: pin.lng, accuracy: 100, source: "manual" }, el("confirmManualBtn"));
});

fetch(URL_PATH)
  .then((res) => (res.ok ? res.json() : null))
  .then((data) => {
    const code = data?.language?.slice(0, 2);
    if (code in COPY) lang = code;
    applyCopy();
    renderTracking();
  })
  .catch((err) => console.error(err));
applyCopy();
pollStatus();
setInterval(pollStatus, 3000);
