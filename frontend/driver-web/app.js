const $ = (id) => document.getElementById(id);
const STEPS = [
  ["EN_ROUTE_SCENE", "On the way"],
  ["ARRIVED_AT_SCENE", "Reached the patient"],
  ["PATIENT_ONBOARD", "Patient on board"],
  ["EN_ROUTE_HOSPITAL", "Driving to hospital"],
  ["HANDED_OVER", "Handed over"]
];
// Where the trip stands, worked out from the ambulance's saved status so a reload keeps it.
const STEP_FOR_STATUS = { AT_SCENE: 1, TRANSPORTING: 3 };
const words = (v) => String(v || "").replaceAll("_", " ").toLowerCase();

/** "HEAVY_BLEEDING" -> "Heavy bleeding", so drivers never read internal codes. */
function injuries(job) {
  const text = (job.suspected_injuries || []).map(words).join(", ");
  return text ? text.charAt(0).toUpperCase() + text.slice(1) : "";
}

let token = localStorage.getItem("driver_token") || "";
let unit, socket, watch, offer, countdown, mission, step = 0, position, map, markers = [], wakeLock;

function notice(text) {
  if (text) console.error(text);
  $("notice").textContent = text || "";
  $("notice").hidden = !text;
}

async function api(path, body) {
  const res = await fetch(path, {
    method: body === undefined ? "GET" : "POST",
    headers: { "Content-Type": "application/json", Authorization: `Bearer ${token}` },
    body: body === undefined ? undefined : JSON.stringify(body)
  }).catch(() => { throw new Error("Cannot reach the dispatch server"); });
  const data = await res.json().catch(() => ({}));
  if (res.status === 401 && path !== "/api/v1/auth/login") signOut();
  if (!res.ok) throw new Error(data.detail || `Request failed (${res.status})`);
  return data;
}

/** Straight-line distance to the patient, so the driver can see it closing. */
function showDistance() {
  const box = $("jobAway");
  const known = mission?.lat != null && position?.lat != null && step < 2;
  box.hidden = !known;
  if (!known) return;
  const rad = Math.PI / 180;
  const a = Math.sin(((mission.lat - position.lat) * rad) / 2) ** 2 +
    Math.cos(position.lat * rad) * Math.cos(mission.lat * rad) * Math.sin(((mission.lng - position.lng) * rad) / 2) ** 2;
  const km = 12742 * Math.asin(Math.sqrt(a));
  const value = document.createElement("b");
  value.textContent = km < 1 ? `${Math.round(km * 1000)} m` : `${km.toFixed(1)} km`;
  const label = document.createElement("span");
  label.textContent = "to the patient, in a straight line";
  box.replaceChildren(value, label);
}
setInterval(showDistance, 3000);
// A parked ambulance must still report in, or it stops being offered jobs after 30 seconds.
setInterval(() => unit && unit.status !== "OFFLINE" && sendPosition(), 10000);

function render() {
  const status = unit?.status || "OFFLINE";
  const on = status !== "OFFLINE";
  $("vehicle").textContent = unit?.vehicle_number || "Loading";
  $("driver").textContent = unit ? `${unit.driver_name}, ${unit.ambulance_type}` : "";
  $("state").textContent = on ? words(status) : "Off duty";
  $("state").style.textTransform = "capitalize";
  $("duty").textContent = on ? "Go off duty" : "Go on duty";
  $("duty").className = `big ${on ? "grey" : "green"}`;
  $("duty").hidden = Boolean(mission);
  $("dutyCard").classList.toggle("on", on);
  $("offer").hidden = !offer;
  $("job").hidden = !mission;
  $("waiting").hidden = Boolean(mission || offer);
  $("waitingText").textContent = on ? "Waiting for a job. Keep this page open." : "Go on duty to receive jobs.";
  if (mission) {
    $("jobSeverity").textContent = `${words(mission.triage_severity) || "new"} case`;
    $("jobWhere").textContent = mission.address_text || "Location on map";
    $("jobSummary").textContent = injuries(mission) || "No injury details yet. Check on arrival.";
    $("directions").href = `https://www.google.com/maps/dir/?api=1&destination=${mission.lat},${mission.lng}&travelmode=driving`;
    $("call").href = `tel:${mission.caller_phone}`;
    $("steps").replaceChildren(...STEPS.map(([key, label], index) => {
      const item = document.createElement("li");
      const button = document.createElement("button");
      button.type = "button";
      button.textContent = label;
      if (index < step) button.className = "done";
      button.onclick = () => advance(key, index);
      item.append(button);
      return item;
    }));
  }
  drawMap();
}

function drawMap() {
  if (!window.L) return notice("The map could not load. Check the internet connection.");
  if (!map) {
    map = L.map("map").setView([11.1, 78.6], 7);
    L.tileLayer("https://tile.openstreetmap.org/{z}/{x}/{y}.png", { maxZoom: 19, attribution: "&copy; OpenStreetMap" }).addTo(map);
  }
  markers.forEach((m) => m.remove());
  const job = mission || offer;
  const points = [];
  const dot = (lat, lng, color, label) => {
    points.push([lat, lng]);
    return L.circleMarker([lat, lng], { radius: 10, color: "#fff", weight: 3, fillColor: color, fillOpacity: 1 })
      .bindTooltip(label).addTo(map);
  };
  markers = [];
  if (position) markers.push(dot(position.lat, position.lng, "#1b59b5", "You"));
  if (job?.lat != null) markers.push(dot(job.lat, job.lng, "#d7261e", "Accident"));
  const key = `${job?.incident_id}:${Boolean(position)}`;
  map.invalidateSize();
  if (points.length && map.framed !== key) {
    map.framed = key;
    map.fitBounds(points, { padding: [40, 40], maxZoom: 15 });
  }
}

async function track() {
  const on = unit && unit.status !== "OFFLINE";
  if (!on) {
    if (watch !== undefined) navigator.geolocation.clearWatch(watch);
    watch = undefined;
    wakeLock?.release();
    wakeLock = null;
    return;
  }
  if (watch !== undefined) return;
  if (!navigator.geolocation) return notice("This browser cannot share location.");
  if (!window.isSecureContext) return notice("Location needs HTTPS (or localhost). Your position is not being sent.");
  wakeLock = await navigator.wakeLock?.request("screen").catch((err) => console.error(err));
  watch = navigator.geolocation.watchPosition(
    ({ coords }) => {
      position = { lat: coords.latitude, lng: coords.longitude };
      $("gps").textContent = `GPS ${position.lat.toFixed(4)}, ${position.lng.toFixed(4)}`;
      sendPosition(coords.heading, coords.speed);
      drawMap();
    },
    (err) => notice(`Location not sent: ${err.message}`),
    { enableHighAccuracy: true, maximumAge: 2000 }
  );
}

function sendPosition(heading, speed) {
  if (!position || socket?.readyState !== 1) return;
  socket.send(JSON.stringify({
    type: "location", ...position, heading: heading || 0, speed_kmh: Math.max(0, (speed || 0) * 3.6)
  }));
}

function showOffer(payload) {
  offer = payload;
  let left = Math.max(1, Math.round(payload.timeout_seconds));
  $("offerSeverity").textContent = `${words(payload.triage_severity) || "new"} case`;
  $("offerWhere").textContent = `${(payload.distance_meters / 1000).toFixed(1)} km, ${Math.max(1, Math.round(payload.eta_seconds / 60))} min away`;
  $("offerDetail").textContent = injuries(payload) || payload.address_text || "No injury details yet";
  $("countdown").textContent = left;
  clearInterval(countdown);
  countdown = setInterval(() => {
    $("countdown").textContent = --left;
    if (left <= 0) closeOffer("The job timed out and went to another ambulance.");
  }, 1000);
  navigator.vibrate?.([400, 200, 400]);
  render();
}

function closeOffer(message) {
  clearInterval(countdown);
  offer = null;
  if (message) notice(message);
  render();
}

async function answer(decision) {
  const current = offer;
  closeOffer();
  try {
    await api(`/api/v1/driver/dispatch/${current.offer_id}/respond`, { ambulance_id: unit.id, decision });
    if (decision === "ACCEPT") {
      unit.status = "DISPATCHED";
      mission = current;
      step = 0;
    }
    notice("");
  } catch (err) {
    notice(err.message);
  }
  render();
}

async function advance(key, index) {
  try {
    const data = await api("/api/v1/driver/trip-status", { ambulance_id: unit.id, trip_status: key });
    unit = data.ambulance;
    step = index + 1;
    if (key === "HANDED_OVER") mission = null;
    notice("");
  } catch (err) {
    notice(err.message);
  }
  render();
}

function connect() {
  if (!token || !unit) return;
  const scheme = location.protocol === "https:" ? "wss" : "ws";
  socket = new WebSocket(`${scheme}://${location.host}/ws/driver/${unit.id}`, ["bearer", token]);
  socket.onopen = () => {
    $("link").textContent = "Connected";
    $("link").className = "chip ok";
    sendPosition();
  };
  socket.onclose = () => {
    $("link").textContent = "Not connected";
    $("link").className = "chip bad";
    if (!token) return;
    api("/api/v1/auth/me").catch((err) => console.error(err));
    setTimeout(connect, 2500);
  };
  socket.onmessage = (event) => {
    const { event_type: type, payload: p = {} } = JSON.parse(event.data);
    if (type === "driver.connected") {
      unit = p.ambulance || unit;
      const job = p.active_incident;
      mission = job ? { ...job, incident_id: job.id } : null;
      step = STEP_FOR_STATUS[unit.status] ?? 0;
      track();
      render();
    } else if (type === "dispatch.offer") showOffer(p);
    else if (type === "dispatch.offer_cancelled") closeOffer("The job went to another ambulance.");
    else if (type === "dispatch.assigned_manual") {
      closeOffer();
      unit.status = "DISPATCHED";
      mission = p;
      step = 0;
      render();
    }
  };
}

async function start() {
  $("signin").hidden = Boolean(token);
  $("app").hidden = !token;
  if (!token) return;
  try {
    unit = (await api("/api/v1/auth/me")).ambulance;
    render();
    connect();
    track();
  } catch (err) {
    notice(err.message);
  }
}

function signOut() {
  token = "";
  localStorage.removeItem("driver_token");
  location.reload();
}

$("signin").onsubmit = async (event) => {
  event.preventDefault();
  $("signinError").textContent = "";
  try {
    const data = await api("/api/v1/auth/login", Object.fromEntries(new FormData(event.target)));
    if (data.role !== "driver") throw new Error("This account is for the hospital desk");
    token = data.token;
    localStorage.setItem("driver_token", token);
    start();
  } catch (err) {
    console.error(err);
    $("signinError").textContent = err.message;
  }
};
$("duty").onclick = async () => {
  try {
    const status = unit.status === "OFFLINE" ? "AVAILABLE" : "OFFLINE";
    unit = (await api("/api/v1/driver/status", { ambulance_id: unit.id, status, ...position })).ambulance;
    notice("");
    track();
    render();
  } catch (err) {
    notice(err.message);
  }
};
$("accept").onclick = () => answer("ACCEPT");
$("decline").onclick = () => answer("REJECT");
$("signout").onclick = signOut;
start();
