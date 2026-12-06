#!/usr/bin/env python3
"""
droid-vitals: Zero-dependency Android Hardware Vitals & Live GPS Map Dashboard.
- Hardware vitals via ADB (Charging W/mA/mV, Battery Cycles, Battery Temp, CPU Temp)
- Live GPS Map endpoint compatible with OwnTracks (HTTP), Traccar, or Termux
"""
import json
import mimetypes
import os
import re
import subprocess
import time
import urllib.error
import urllib.parse
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

ROOT_DIR = os.path.dirname(os.path.abspath(__file__))
STATIC_DIR = os.path.join(ROOT_DIR, "static")
PORT = int(os.environ.get("PORT", "8765"))

# Latest GPS fix received from OwnTracks / Traccar / Termux / webhook
LATEST_LOCATION = {
    "lat": None,
    "lon": None,
    "acc": None,
    "alt": None,
    "vel": None,
    "batt": None,
    "source": None,
    "updated_at": None,
}


def run_adb(args, serial=None, timeout=4):
    cmd = ["adb"]
    if serial:
        cmd += ["-s", serial]
    cmd += args
    try:
        p = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
        return p.returncode == 0, p.stdout.strip(), p.stderr.strip()
    except FileNotFoundError:
        return False, "", "adb not installed or not in PATH"
    except subprocess.TimeoutExpired:
        return False, "", "adb command timed out"


def list_devices():
    ok, out, err = run_adb(["devices", "-l"])
    if not ok:
        return [], err
    devices = []
    for line in out.splitlines()[1:]:
        line = line.strip()
        if not line:
            continue
        parts = line.split()
        serial = parts[0]
        state = parts[1] if len(parts) > 1 else "unknown"
        model = ""
        for p in parts[2:]:
            if p.startswith("model:"):
                model = p.split(":", 1)[1].replace("_", " ")
        devices.append({"serial": serial, "state": state, "model": model or serial})
    return devices, ""


def _read_sysfs_int(serial, path):
    ok, out, _ = run_adb(["shell", f"cat {path} 2>/dev/null"])
    if ok and out:
        m = re.search(r"-?\d+", out)
        if m:
            return int(m.group(0))
    return None


def get_vitals(serial):
    ok, batt_out, err = run_adb(["shell", "dumpsys battery"], serial=serial)
    if not ok:
        return {"error": err or "Failed to query device"}

    def grab_int(key):
        m = re.search(rf"^{key}:\s*(-?\d+)", batt_out, re.M)
        return int(m.group(1)) if m else None

    def grab_bool(key):
        m = re.search(rf"^{key}:\s*(true|false)", batt_out, re.M | re.I)
        return m.group(1).lower() == "true" if m else False

    level = grab_int("level")
    voltage_mv = grab_int("voltage")
    temp_tenths = grab_int("temperature")
    battery_temp_c = round(temp_tenths / 10.0, 1) if temp_tenths is not None else None
    cycles = grab_int("cycleCount")

    if cycles is None:
        cycles = _read_sysfs_int(serial, "/sys/class/power_supply/battery/cycle_count")

    # Charging current (uA or mA depending on kernel)
    raw_curr = _read_sysfs_int(serial, "/sys/class/power_supply/battery/current_now")
    current_ma = None
    if raw_curr is not None:
        current_ma = round(abs(raw_curr) / 1000.0, 1) if abs(raw_curr) > 10000 else abs(raw_curr)

    watts = None
    if current_ma is not None and voltage_mv is not None:
        watts = round((voltage_mv / 1000.0) * (current_ma / 1000.0), 2)

    ac = grab_bool("AC powered")
    usb = grab_bool("USB powered")
    wireless = grab_bool("Wireless powered")
    if ac:
        source = "AC Fast/Wall"
    elif wireless:
        source = "Wireless"
    elif usb:
        source = "USB"
    else:
        source = "Discharging"

    # CPU / SoC thermal zones
    cpu_temp_c = None
    ok_t, t_out, _ = run_adb(
        ["shell", "for z in /sys/class/thermal/thermal_zone*; do echo $(cat $z/type 2>/dev/null):$(cat $z/temp 2>/dev/null); done"],
        serial=serial,
    )
    if ok_t and t_out:
        candidates = []
        for line in t_out.splitlines():
            if ":" not in line:
                continue
            ztype, zval = line.split(":", 1)
            if any(k in ztype.lower() for k in ("cpu", "soc", "tsens", "ap", "cluster")):
                try:
                    val = int(zval.strip())
                    c = val / 1000.0 if val > 1000 else float(val)
                    if 10.0 <= c <= 120.0:
                        candidates.append(c)
                except ValueError:
                    pass
        if candidates:
            cpu_temp_c = round(max(candidates), 1)

    _, model, _ = run_adb(["shell", "getprop ro.product.model"], serial=serial)
    _, android_ver, _ = run_adb(["shell", "getprop ro.build.version.release"], serial=serial)
    _, ip_out, _ = run_adb(["shell", "ip route get 1.1.1.1 2>/dev/null | awk '{print $7; exit}'"], serial=serial)
    _, mem_out, _ = run_adb(["shell", "awk '/MemTotal|MemAvailable/{print $1,$2}' /proc/meminfo"], serial=serial)
    ram_total_mb = ram_used_mb = None
    if mem_out:
        mt = ma = 0
        for ln in mem_out.splitlines():
            if ln.startswith("MemTotal:"):
                mt = int(ln.split()[1])
            elif ln.startswith("MemAvailable:"):
                ma = int(ln.split()[1])
        if mt:
            ram_total_mb = round(mt / 1024)
            ram_used_mb = round((mt - ma) / 1024)

    return {
        "serial": serial,
        "model": model or serial,
        "android": android_ver or "?",
        "ip": ip_out or None,
        "level": level,
        "source": source,
        "watts": watts,
        "current_ma": current_ma,
        "voltage_mv": voltage_mv,
        "cycles": cycles,
        "battery_temp_c": battery_temp_c,
        "cpu_temp_c": cpu_temp_c,
        "ram_used_mb": ram_used_mb,
        "ram_total_mb": ram_total_mb,
        "ts": time.time(),
    }


AI_TOOLS = [{
    "functionDeclarations": [
        {
            "name": "adb_shell",
            "description": "Run an adb shell command on the Android phone (e.g. dumpsys, input tap/swipe/text, settings, pm, am).",
            "parameters": {
                "type": "OBJECT",
                "properties": {"command": {"type": "STRING", "description": "Shell command to execute"}},
                "required": ["command"],
            },
        },
        {
            "name": "launch_app",
            "description": "Find and launch an installed Android app by partial name or package (e.g. 'chrome', 'youtube', 'settings', 'whatsapp').",
            "parameters": {
                "type": "OBJECT",
                "properties": {"query": {"type": "STRING", "description": "App name or package substring"}},
                "required": ["query"],
            },
        },
        {
            "name": "open_url",
            "description": "Open a URL in the phone's browser.",
            "parameters": {
                "type": "OBJECT",
                "properties": {"url": {"type": "STRING", "description": "Full https:// URL"}},
                "required": ["url"],
            },
        },
        {
            "name": "press_key",
            "description": "Press an Android keycode: HOME, BACK, VOLUME_UP, VOLUME_DOWN, MUTE, POWER, ENTER, MEDIA_PLAY_PAUSE, MEDIA_NEXT.",
            "parameters": {
                "type": "OBJECT",
                "properties": {"key": {"type": "STRING", "description": "Key name"}},
                "required": ["key"],
            },
        },
        {
            "name": "get_vitals",
            "description": "Get live battery, charging watts, temperatures, RAM, and IP of the connected phone.",
            "parameters": {"type": "OBJECT", "properties": {}},
        },
    ]
}]


def exec_ai_tool(name, args, serial):
    if name == "adb_shell":
        ok, out, err = run_adb(["shell", str(args.get("command", ""))], serial=serial, timeout=10)
        return {"ok": ok, "stdout": out[:3000], "stderr": err[:1000]}
    if name == "launch_app":
        q = str(args.get("query", "")).lower().strip()
        ok, out, err = run_adb(["shell", "pm list packages"], serial=serial, timeout=6)
        if not ok:
            return {"ok": False, "error": err}
        pkgs = [ln.replace("package:", "").strip() for ln in out.splitlines() if ln.startswith("package:")]
        matches = [p for p in pkgs if q in p.lower()]
        if not matches:
            return {"ok": False, "error": f"No package matching '{q}'"}
        pkg = sorted(matches, key=len)[0]
        ok2, out2, err2 = run_adb(["shell", f"monkey -p {pkg} -c android.intent.category.LAUNCHER 1"], serial=serial)
        return {"ok": ok2, "package": pkg, "output": out2, "error": err2}
    if name == "open_url":
        url = str(args.get("url", "")).strip()
        ok, out, err = run_adb(["shell", "am", "start", "-a", "android.intent.action.VIEW", "-d", url], serial=serial)
        return {"ok": ok, "output": out, "error": err}
    if name == "press_key":
        key = str(args.get("key", "HOME")).upper().strip()
        if not key.startswith("KEYCODE_"):
            key = f"KEYCODE_{key}"
        ok, out, err = run_adb(["shell", "input", "keyevent", key], serial=serial)
        return {"ok": ok, "key": key, "error": err}
    if name == "get_vitals":
        return get_vitals(serial)
    return {"error": f"Unknown tool: {name}"}


def run_gemini_agent(prompt, api_key, serial, model=None):
    model = model or os.environ.get("GEMINI_MODEL", "gemini-3.5-flash-lite")
    url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent?key={urllib.parse.quote(api_key)}"
    contents = [{"role": "user", "parts": [{"text": prompt}]}]
    steps = []
    sys_inst = {
        "parts": [{
            "text": "You are an Android ADB automation agent inside DroidVitals. "
                    "Use the provided tools to fulfill the user's request on their Android phone. "
                    "For complex tasks, chain multiple tool calls step by step, then summarize concisely."
        }]
    }

    for _ in range(6):
        payload = json.dumps({"systemInstruction": sys_inst, "contents": contents, "tools": AI_TOOLS}).encode("utf-8")
        req = urllib.request.Request(url, data=payload, headers={"Content-Type": "application/json"}, method="POST")
        try:
            with urllib.request.urlopen(req, timeout=25) as resp:
                data = json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as e:
            return {"ok": False, "error": f"Gemini API HTTP {e.code}: {e.read().decode(errors='replace')[:300]}", "steps": steps}
        except Exception as e:
            return {"ok": False, "error": str(e), "steps": steps}

        cand = (data.get("candidates") or [{}])[0]
        content = cand.get("content") or {}
        parts = content.get("parts") or []
        contents.append({"role": "model", "parts": parts})

        fn_calls = [p["functionCall"] for p in parts if "functionCall" in p]
        if not fn_calls:
            reply = "\n".join(p.get("text", "") for p in parts if "text" in p).strip()
            return {"ok": True, "reply": reply or "Done.", "steps": steps}

        fn_responses = []
        for fc in fn_calls:
            fname = fc["name"]
            fargs = fc.get("args") or {}
            result = exec_ai_tool(fname, fargs, serial)
            steps.append({"tool": fname, "args": fargs, "result": result})
            fn_responses.append({"functionResponse": {"name": fname, "response": {"result": result}}})
        contents.append({"role": "user", "parts": fn_responses})

    return {"ok": True, "reply": "Reached max tool steps.", "steps": steps}


class Handler(BaseHTTPRequestHandler):
    def log_message(self, fmt, *args):
        pass

    def _send_json(self, obj, code=200):
        data = json.dumps(obj).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path
        qs = urllib.parse.parse_qs(parsed.query)

        if path == "/api/devices":
            devs, err = list_devices()
            return self._send_json({"devices": devs, "error": err})

        if path == "/api/vitals":
            serial = (qs.get("serial") or [None])[0]
            if not serial:
                devs, err = list_devices()
                online = [d for d in devs if d["state"] == "device"]
                if not online:
                    return self._send_json({"error": err or "No authorized ADB device connected"})
                serial = online[0]["serial"]
            return self._send_json(get_vitals(serial))

        if path == "/api/location":
            # Also accept Traccar GET query params (?lat=...&lon=...)
            if "lat" in qs and "lon" in qs:
                LATEST_LOCATION.update({
                    "lat": float(qs["lat"][0]),
                    "lon": float(qs["lon"][0]),
                    "acc": float(qs["accuracy"][0]) if "accuracy" in qs else None,
                    "alt": float(qs["altitude"][0]) if "altitude" in qs else None,
                    "vel": float(qs["speed"][0]) if "speed" in qs else None,
                    "batt": float(qs["batt"][0]) if "batt" in qs else None,
                    "source": "traccar-get",
                    "updated_at": time.time(),
                })
                return self._send_json({"ok": True})
            return self._send_json(LATEST_LOCATION)

        if path == "/api/packages":
            serial = (qs.get("serial") or [None])[0]
            ok, out, err = run_adb(["shell", "pm list packages -3"], serial=serial, timeout=6)
            pkgs = sorted(ln.replace("package:", "").strip() for ln in out.splitlines() if ln.startswith("package:")) if ok else []
            return self._send_json({"ok": ok, "packages": pkgs, "error": err})

        if path == "/api/screenshot":
            serial = (qs.get("serial") or [None])[0]
            cmd = ["adb"] + (["-s", serial] if serial else []) + ["exec-out", "screencap", "-p"]
            try:
                p = subprocess.run(cmd, capture_output=True, timeout=8)
                if p.returncode != 0 or not p.stdout:
                    return self._send_json({"error": "Failed to capture screenshot"}, code=500)
                self.send_response(200)
                self.send_header("Content-Type", "image/png")
                self.send_header("Content-Disposition", 'attachment; filename="screenshot.png"')
                self.send_header("Content-Length", str(len(p.stdout)))
                self.end_headers()
                self.wfile.write(p.stdout)
            except Exception as e:
                self._send_json({"error": str(e)}, code=500)
            return

        # Serve static files
        rel = "index.html" if path == "/" else path.lstrip("/")
        full = os.path.realpath(os.path.join(STATIC_DIR, rel))
        if not full.startswith(os.path.realpath(STATIC_DIR)) or not os.path.isfile(full):
            self.send_error(404)
            return
        ctype, _ = mimetypes.guess_type(full)
        with open(full, "rb") as f:
            body = f.read()
        self.send_response(200)
        self.send_header("Content-Type", ctype or "application/octet-stream")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self):
        parsed = urllib.parse.urlparse(self.path)
        length = int(self.headers.get("Content-Length", "0"))
        raw = self.rfile.read(length) if length > 0 else b"{}"
        try:
            body = json.loads(raw.decode("utf-8"))
        except Exception:
            body = {}

        if parsed.path == "/api/location":
            # Supports OwnTracks HTTP JSON (_type: location, lat, lon, acc, alt, vel, batt) & generic JSON
            if "lat" in body and "lon" in body:
                LATEST_LOCATION.update({
                    "lat": float(body["lat"]),
                    "lon": float(body["lon"]),
                    "acc": body.get("acc"),
                    "alt": body.get("alt"),
                    "vel": body.get("vel"),
                    "batt": body.get("batt"),
                    "source": body.get("_type") or body.get("source") or "http-post",
                    "updated_at": time.time(),
                })
                return self._send_json({"ok": True, "location": LATEST_LOCATION})
            return self._send_json({"ok": False, "error": "Missing lat/lon"}, code=400)

        if parsed.path == "/api/wireless":
            serial = body.get("serial")
            ok, out, err = run_adb(["tcpip", "5555"], serial=serial)
            return self._send_json({"ok": ok, "output": out, "error": err})

        if parsed.path == "/api/connect":
            target = str(body.get("target", "")).strip()
            if not target:
                return self._send_json({"ok": False, "error": "Missing IP:port"}, code=400)
            ok, out, err = run_adb(["connect", target])
            return self._send_json({"ok": ok, "output": out, "error": err})

        if parsed.path == "/api/shell":
            serial = body.get("serial")
            cmd_str = str(body.get("cmd", "")).strip()
            if not cmd_str:
                return self._send_json({"ok": False, "error": "Empty command"}, code=400)
            ok, out, err = run_adb(["shell", cmd_str], serial=serial, timeout=10)
            return self._send_json({"ok": ok, "stdout": out, "stderr": err})

        if parsed.path == "/api/reboot":
            serial = body.get("serial")
            mode = str(body.get("mode", "")).strip()
            args = ["reboot", mode] if mode in ("recovery", "bootloader") else ["reboot"]
            ok, out, err = run_adb(args, serial=serial, timeout=6)
            return self._send_json({"ok": ok, "output": out, "error": err})

        if parsed.path == "/api/app":
            serial = body.get("serial")
            pkg = str(body.get("package", "")).strip()
            action = str(body.get("action", "launch")).strip()
            if not pkg or not re.match(r"^[A-Za-z0-9._]+$", pkg):
                return self._send_json({"ok": False, "error": "Invalid package name"}, code=400)
            if action == "stop":
                ok, out, err = run_adb(["shell", f"am force-stop {pkg}"], serial=serial)
            else:
                ok, out, err = run_adb(["shell", f"monkey -p {pkg} -c android.intent.category.LAUNCHER 1"], serial=serial)
            return self._send_json({"ok": ok, "output": out, "error": err})

        if parsed.path == "/api/ai":
            prompt = str(body.get("prompt", "")).strip()
            api_key = str(body.get("api_key", "") or os.environ.get("GEMINI_API_KEY", "")).strip()
            serial = body.get("serial")
            if not prompt:
                return self._send_json({"ok": False, "error": "Empty prompt"}, code=400)
            if not api_key:
                return self._send_json({"ok": False, "error": "Missing Gemini API key"}, code=400)
            return self._send_json(run_gemini_agent(prompt, api_key, serial))

        self.send_error(404)


if __name__ == "__main__":
    print(f"droid-vitals running at http://0.0.0.0:{PORT}")
    ThreadingHTTPServer(("0.0.0.0", PORT), Handler).serve_forever()
