# droid-vitals

Zero-dependency **Android Hardware Vitals & Live GPS Map** web dashboard.

## Features
- **Charging Speed:** Live **Watts (`W`)**, **Current (`mA`)**, **Voltage (`mV`)**, and power source (`AC Fast/Wall`, `USB`, `Wireless`, `Discharging`).
- **Battery Charge Cycles:** Reads kernel `cycle_count` / `dumpsys battery` `cycleCount` (shows `N/A` if hidden by the device).
- **Thermals:** Live **Battery Temp (°C)** and **CPU/SoC Temp (°C)**.
- **Live GPS Map (Leaflet + OpenStreetMap):** Built-in `/api/location` webhook compatible with **OwnTracks** (HTTP mode), **Traccar Client**, or **Termux:API**.
- **Wireless ADB:** 1-click `adb tcpip 5555` + `IP:5555` connect.

## Quick Start

```bash
git clone https://github.com/azasticmaxxer/droid-vitals.git
cd droid-vitals
python3 server.py
```

Open **http://localhost:8765** in your browser.

### Connect Live GPS Map (Phone)
- **OwnTracks (Android):** Set Mode → **HTTP**, URL → `http://<YOUR_PC_IP>:8765/api/location`.
- **Traccar Client:** Set Server URL → `http://<YOUR_PC_IP>:8765/api/location`.
- **Termux (`termux-api`):**
  ```bash
  termux-location | curl -s -X POST -H "Content-Type: application/json" -d @- http://<YOUR_PC_IP>:8765/api/location
  ```
