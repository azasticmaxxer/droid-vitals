const deviceSelect = document.getElementById("deviceSelect");
const statusDot = document.getElementById("statusDot");
const chargeBadge = document.getElementById("chargeBadge");
const wattsVal = document.getElementById("wattsVal");
const chargeSub = document.getElementById("chargeSub");
const levelVal = document.getElementById("levelVal");
const cyclesVal = document.getElementById("cyclesVal");
const battTempVal = document.getElementById("battTempVal");
const modelVal = document.getElementById("modelVal");
const cpuTempVal = document.getElementById("cpuTempVal");
const ipVal = document.getElementById("ipVal");
const vitalsChart = document.getElementById("vitalsChart");
const appSelect = document.getElementById("appSelect");
const consoleOut = document.getElementById("consoleOut");
const historyData = [];
const shellCmd = document.getElementById("shellCmd");
const mapModal = document.getElementById("mapModal");
const locMeta = document.getElementById("locMeta");

let map = null;
let marker = null;
let circle = null;

function initMap() {
  if (map) return;
  const darkLayer = L.tileLayer("https://{s}.basemaps.cartocdn.com/dark_all/{z}/{x}/{y}{r}.png", {
    maxZoom: 19,
    attribution: "&copy; OpenStreetMap &copy; CARTO",
  });
  const satLayer = L.tileLayer(
    "https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/tile/{z}/{y}/{x}",
    { maxZoom: 19, attribution: "&copy; Esri" }
  );
  map = L.map("map", { layers: [darkLayer] }).setView([20.5937, 78.9629], 5);
  L.control.layers({ Dark: darkLayer, Satellite: satLayer }, null, { position: "topright" }).addTo(map);
}

async function refreshDevices() {
  const res = await fetch("/api/devices").then(r => r.json());
  const prev = deviceSelect.value;
  deviceSelect.innerHTML = "";
  const devs = res.devices || [];
  if (!devs.length) {
    statusDot.classList.remove("online");
    const opt = document.createElement("option");
    opt.value = "";
    opt.textContent = res.error ? `ADB: ${res.error}` : "No ADB Device";
    deviceSelect.appendChild(opt);
    return;
  }
  statusDot.classList.toggle("online", devs.some(d => d.state === "device"));
  for (const d of devs) {
    const opt = document.createElement("option");
    opt.value = d.serial;
    opt.textContent = `${d.model} (${d.state})`;
    deviceSelect.appendChild(opt);
  }
  if (prev && devs.some(d => d.serial === prev)) deviceSelect.value = prev;
}

async function refreshVitals() {
  const serial = deviceSelect.value;
  const q = serial ? `?serial=${encodeURIComponent(serial)}` : "";
  const v = await fetch(`/api/vitals${q}`).then(r => r.json());
  if (v.error) {
    modelVal.textContent = v.error;
    chargeBadge.textContent = "Offline";
    return;
  }
  wattsVal.textContent = v.watts != null ? `${v.watts} W` : "-- W";
  chargeSub.textContent = `${v.current_ma ?? "--"} mA · ${v.voltage_mv ?? "--"} mV`;
  chargeBadge.textContent = v.source || "Connected";
  levelVal.textContent = v.level != null ? `${v.level}%` : "--%";
  cyclesVal.textContent = `Cycles: ${v.cycles != null ? v.cycles : "N/A"}`;
  battTempVal.textContent = v.battery_temp_c != null ? `${v.battery_temp_c} °C` : "-- °C";
  modelVal.textContent = `${v.model} · Android ${v.android}`;
  cpuTempVal.textContent = v.cpu_temp_c != null ? `${v.cpu_temp_c} °C` : "N/A";
  const ramStr = v.ram_total_mb ? `${v.ram_used_mb}/${v.ram_total_mb} MB` : "--";
  ipVal.textContent = `IP: ${v.ip || "Unavailable"} · RAM: ${ramStr}`;

  historyData.push({ w: v.watts || 0, bt: v.battery_temp_c || 0, ct: v.cpu_temp_c || 0 });
  if (historyData.length > 40) historyData.shift();
  drawChart();
}

function drawChart() {
  const ctx = vitalsChart.getContext("2d");
  const w = (vitalsChart.width = vitalsChart.clientWidth);
  const h = (vitalsChart.height = vitalsChart.clientHeight);
  ctx.clearRect(0, 0, w, h);
  if (historyData.length < 2) return;
  const plot = (vals, maxV, color) => {
    ctx.beginPath();
    ctx.strokeStyle = color;
    ctx.lineWidth = 2;
    vals.forEach((val, i) => {
      const x = (i / (historyData.length - 1)) * (w - 8) + 4;
      const y = h - 6 - (Math.min(val, maxV) / maxV) * (h - 12);
      if (i === 0) ctx.moveTo(x, y); else ctx.lineTo(x, y);
    });
    ctx.stroke();
  };
  plot(historyData.map(d => d.w), 65, "#38bdf8");
  plot(historyData.map(d => d.bt), 60, "#fbbf24");
  plot(historyData.map(d => d.ct), 90, "#a78bfa");
}

async function runShell(cmd) {
  const serial = deviceSelect.value;
  consoleOut.textContent = `$ adb shell ${cmd}\nRunning...`;
  const res = await fetch("/api/shell", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ serial, cmd }),
  }).then(r => r.json());
  const out = [res.stdout, res.stderr, res.error].filter(Boolean).join("\n");
  consoleOut.textContent = `$ adb shell ${cmd}\n${out || "(no output)"}`;
}

async function refreshLocation(centerMap = false) {
  const loc = await fetch("/api/location").then(r => r.json());
  if (loc.lat == null || loc.lon == null || !map) return;
  const pos = [loc.lat, loc.lon];
  if (!marker) {
    marker = L.marker(pos).addTo(map);
    map.setView(pos, 16);
  } else {
    marker.setLatLng(pos);
    if (centerMap) map.setView(pos, 16);
  }
  if (circle) map.removeLayer(circle);
  if (loc.acc) {
    circle = L.circle(pos, { radius: loc.acc, color: "#38bdf8", fillOpacity: 0.14 }).addTo(map);
  }
  const ts = loc.updated_at ? new Date(loc.updated_at * 1000).toLocaleTimeString() : "--";
  locMeta.textContent = `${loc.lat.toFixed(5)}, ${loc.lon.toFixed(5)} · ${loc.source || "GPS"} · ${ts}`;
}

document.getElementById("shellForm").onsubmit = async (e) => {
  e.preventDefault();
  const cmd = shellCmd.value.trim();
  if (!cmd) return;
  await runShell(cmd);
};

document.querySelectorAll(".qcmd").forEach(btn => {
  btn.onclick = () => {
    shellCmd.value = btn.dataset.cmd;
    runShell(btn.dataset.cmd);
  };
});

document.getElementById("screenshotBtn").onclick = () => {
  const serial = deviceSelect.value;
  const q = serial ? `?serial=${encodeURIComponent(serial)}` : "";
  window.open(`/api/screenshot${q}`, "_blank");
};

document.getElementById("rebootBtn").onclick = async () => {
  if (!confirm("Reboot connected Android device?")) return;
  await fetch("/api/reboot", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ serial: deviceSelect.value }),
  });
};

document.getElementById("wirelessBtn").onclick = async () => {
  const res = await fetch("/api/wireless", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ serial: deviceSelect.value }),
  }).then(r => r.json());
  consoleOut.textContent = res.ok ? "Wireless ADB enabled on port 5555." : (res.error || "Failed");
};

document.getElementById("connectBtn").onclick = async () => {
  const target = document.getElementById("connectIp").value.trim();
  if (!target) return;
  const res = await fetch("/api/connect", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ target }),
  }).then(r => r.json());
  consoleOut.textContent = res.output || res.error || "Done";
  await refreshDevices();
};

document.getElementById("loadAppsBtn").onclick = async () => {
  const serial = deviceSelect.value;
  const q = serial ? `?serial=${encodeURIComponent(serial)}` : "";
  const res = await fetch(`/api/packages${q}`).then(r => r.json());
  appSelect.innerHTML = "";
  (res.packages || []).forEach(pkg => {
    const opt = document.createElement("option");
    opt.value = pkg;
    opt.textContent = pkg;
    appSelect.appendChild(opt);
  });
  if (!res.packages?.length) appSelect.innerHTML = '<option value="">No user packages found</option>';
};

async function appAction(action) {
  const pkg = appSelect.value;
  if (!pkg) return;
  const res = await fetch("/api/app", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ serial: deviceSelect.value, package: pkg, action }),
  }).then(r => r.json());
  consoleOut.textContent = `${action.toUpperCase()} ${pkg}: ${res.ok ? "OK" : (res.error || "Failed")}`;
}

document.getElementById("launchAppBtn").onclick = () => appAction("launch");
document.getElementById("stopAppBtn").onclick = () => appAction("stop");

const themeBtn = document.getElementById("themeBtn");
const geminiKeyInput = document.getElementById("geminiKey");
const aiPromptInput = document.getElementById("aiPrompt");

geminiKeyInput.value = localStorage.getItem("dv_gemini_key") || "";
geminiKeyInput.onchange = () => localStorage.setItem("dv_gemini_key", geminiKeyInput.value.trim());

document.getElementById("aiForm").onsubmit = async (e) => {
  e.preventDefault();
  const prompt = aiPromptInput.value.trim();
  const api_key = geminiKeyInput.value.trim();
  if (!prompt) return;
  localStorage.setItem("dv_gemini_key", api_key);
  consoleOut.textContent = `Gemini Agent > ${prompt}\nThinking & executing...`;
  const res = await fetch("/api/ai", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ serial: deviceSelect.value, prompt, api_key }),
  }).then(r => r.json());
  const trace = (res.steps || []).map(s => `[${s.tool}] ${JSON.stringify(s.args)} -> ${JSON.stringify(s.result)}`).join("\n");
  consoleOut.textContent = `Gemini Agent > ${prompt}\n${trace ? trace + "\n\n" : ""}${res.reply || res.error || "Done"}`;
};

function applyTheme(mode) {
  document.body.classList.toggle("light", mode === "light");
  themeBtn.textContent = mode === "light" ? "Dark Mode" : "Light Mode";
  localStorage.setItem("dv_theme", mode);
}
themeBtn.onclick = () => applyTheme(document.body.classList.contains("light") ? "dark" : "light");
applyTheme(localStorage.getItem("dv_theme") || "dark");

document.getElementById("openMapBtn").onclick = () => {
  mapModal.classList.remove("hidden");
  initMap();
  setTimeout(() => {
    map.invalidateSize();
    refreshLocation(true);
  }, 50);
};

document.getElementById("closeMapBtn").onclick = () => mapModal.classList.add("hidden");
document.getElementById("refreshLocBtn").onclick = () => refreshLocation(true);

refreshDevices().then(refreshVitals);
setInterval(refreshVitals, 2500);
setInterval(() => refreshLocation(false), 4000);
setInterval(refreshDevices, 8000);
