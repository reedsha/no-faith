# Web App Roadmap & Design Notes (2026-12-18)

> **Road context:** Custom offline web UI served by the Remote controller
> (`DF-WIFI V3S V1.6`), so iPhone/Android/laptop can use the Faith Mini without
> the official app or internet.
> **Rule:** Only mark features verified after live hardware tests. Never invent
> telemetry or expose unverified flight commands.

> **Current priority (2026-12-18 night):** The boot readiness handshake is
> bench-verified: Remote-side automatic handshake works across Drone
> power-cycle, Remote-on and full clean-boot tests, with props OFF arm gestures
> succeeding each time ([§9 of FIRMWARE_ACTIVATION](file:///home/dog/devrepos/no-faith/docs/FIRMWARE_ACTIVATION.md)).
> **Next:** complete the props-OFF control map and then the outdoor props-ON
> flight test per [`docs/FLIGHT_READINESS.md`](file:///home/dog/devrepos/no-faith/docs/FLIGHT_READINESS.md).
> Only one arm/disarm gesture has been verified; stick axes, modes, failsafe,
> takeoff/landing, and RTH still need mapping. Web/PWA feature work stays paused
> until manual flight is proven. USB phone-link test findings are recorded in
> §2.3 below.

---

## 1. Current Pieces

| Piece | Where | Role |
|---|---|---|
| Web UI | [`remote/www/index.html`](file:///home/dog/devrepos/no-faith/remote/www/index.html) | Self-contained HTML/CSS/JS page served by the Remote. Live video, status, media browse, telemetry, browser clip record. |
| Web server | [`remote/faith_httpd.c`](file:///home/dog/devrepos/no-faith/remote/faith_httpd.c) | Serves UI, proxies Ambarella `:7878`/Cherokee `:80`, parses read-only telemetry `14550`/`14551`, streams H.264 over `/ws/video`, blocks unverified capture/settings with HTTP 403. |
| Bridge | [`remote/tty_bridge.c`](file:///home/dog/devrepos/no-faith/remote/tty_bridge.c) | Bridges `/dev/ttyS2` to Drone `172.50.10.1:10005/10001`, tees telemetry, exposes injection port `14552`, and auto-sends the normal companion-app readiness handshake on telemetry link-up or `"Drone unactivated"`. |
| Startup | [`remote/watch.sh`](file:///home/dog/devrepos/no-faith/remote/watch.sh) | Auto-detects router LAN vs direct point-to-point, starts `dnsmasq`, `tty_bridge`, `faith_httpd`. |
| Deployed copy | Remote `/root/bridge/` | Small binaries + `index.html`. Overlay has ~2.3 MB free; no python3/ffmpeg on Remote. |

Current Remote access during development: Remote `172.50.10.254` (direct
point-to-point), MSI at `172.50.10.100`, reached from `debdev` through MSI's
Tailscale subnet route. Reports are saved to `http://172.50.10.254/` and
`:8080`.

---

## 2. Phone Connection Options

### 2.1 Chosen direction: USB cable into Remote's side rectangular port

**Verified hardware fact:** the Remote's side Micro-AB socket is a **USB Host**
port (internal hub `1a40:0101`, port `1-1.1`, constant 5 V VBUS). A phone
connected there is a USB device to the Remote. The stock official app used
`usb_daemon`/`proxyserver` (`libusb`/`usbmuxd`) over this cable; our bridge
replaced those services.

**Consequence:** a browser cannot automatically appear over a plain USB gadget
link. For the browser to reach `faith_httpd` over that cable, the phone must
present a **network interface** to the Remote (and let the phone reach the
Remote's address):

* **iPhone:** USB Personal Hotspot / USB tethering exposes an `ipheth` network
  interface. Kernel driver `ipheth` is present on Remote.
* **Android:** USB tethering exposes RNDIS/CDC Ethernet (`rndis_host` /
  `cdc_ether` present on Remote).

This must be tested with the user's actual phones before relying on it. If no
network interface appears, the fallback is the Ethernet adapter/cable or a
pocket travel-router Wi-Fi link.

### 2.3 Live USB phone-link test results (2026-12-18)

Tested on the live Remote in direct mode with propellers OFF; raw serial logs
were collected on the Remote in `/tmp/phone_watch.log` and
`/tmp/phone_watch2.log` (copied locally to
`/tmp/opencode/phone_watch_remote.log` and `phone_watch2_remote.log`; not
tracked in the public repo).

* **iPhone 1st run:** `lsusb` showed `05ac:12a8 product=iPhone`; the `ipheth`
  driver attached (`1-1.1:4.2`) and created `eth1` (`86:b1:e4:0f:7c:2a`), but
  `carrier` stayed `0`, `RX/TX = 0`, and no DHCP lease/traffic appeared during
  the ~63 s connection (including the Personal Hotspot-on window). Unplugging
  restored `eth1` to the RTL8153 Ethernet adapter.
* **iPhone 2nd run (1 s watcher):** same USB/`ipheth` attach; `eth1` carrier
  stayed `0` continuously for ~36 s, 0 network bytes, no DHCP. Re-plugging the
  RTL8153 adapter restored `carrier=1` and the SSH path.
* **Verified conclusion:** the Remote side port, data cable, USB host hub, and
  Linux `ipheth` driver work, but the iPhone did not activate USB network
  sharing (likely Personal Hotspot not actually active, or blocked by
  carrier/no cellular data). A plain USB attachment is not enough for browser
  access.
* **Android USB tethering:** not tested yet; next phone-link check if pursued.
* **Remote integration still needed if tethering works:** current direct mode
  keeps `br0` static `172.50.10.254/16` with `dnsmasq`; an iPhone hotspot is
  its own `172.20.10.1/28` DHCP server. A tethering mode needs a DHCP client
  plus HTTP reachable on the acquired address, and must not fight the phone's
  DHCP server (`watch.sh` mode probing).
* **Side observation:** while the Drone is powered off, `/api/status` returns
  HTTP `502` `camera_unreachable` (`stage: camera_control`) while
  `/api/telemetry` still returns `200` with `flight.connected=false`.

### 2.2 Auto-open behavior

A web page cannot force itself to open when a cable is plugged in; the phone OS
controls that. Practical options:

1. **Home-screen PWA icon** (iPhone/Android): full-screen offline app-like
   launch from the Remote; reliable, no captive portal required.
2. **Phone automation/Shortcut** (optional per phone): e.g. iPhone Shortcuts
   automation on connection/charger event → open the URL; Android equivalent.
3. **Captive portal prompt:** only over Wi-Fi (travel router or Remote AP-like
   link), not over plain USB/Ethernet. Requires DHCP/DNS/gateway changes and
   careful testing.

---

## 3. Safety & Verification Boundaries

* **Propellers OFF** for all indoor motor-spin/arming tests; user confirmation
  required before physical actions via the interactive question prompt.
* Flight controls (arm, virtual sticks, takeoff, RTH) are **not implemented**
  yet. Physical Remote sticks are currently the only verified flight-control
  method.
* Never bind a capture `socat` to Remote loopback `14550/14551` while relying on
  `/api/telemetry`: it steals packets from `faith_httpd`. Prefer adding
  explicit debug logging in the server/bridge if raw frames are needed.
* Remote overlay has only ~2.3 MB free: keep web assets tiny; store recordings
  on phone/laptop or Drone microSD, never on Remote.
* Do not power-cycle Drone/FC unnecessarily: the readiness state is volatile,
  but `tty_bridge` now re-sends the handshake automatically after each
  Drone/FC boot (verified 3 bench power-up scenarios, props OFF).

---

## 4. Feature Phases

### Phase 0 — Button & Mode Map (props OFF, safe bench)

Map the Remote's controls with telemetry/raw-frame observation before building
UI equivalents:

| Control | Manual/known behavior | Safe bench plan |
|---|---|---|
| Power (top-right) | Hold ~1.5–2 s on/off; short press battery LEDs | Already used; don't power-cycle FC unnecessarily |
| Fn (top-left) | Labeled in manual; standalone behavior not documented/verified | Press once with props OFF while logging frames/messages; map effect |
| Photo (left shoulder) | Takes still photo, beep; needs microSD/phone path | Test if card present; observe beeps/messages/files |
| Video (right shoulder) | Start/stop video, B-B beep | Test with card present; observe state |
| Gimbal wheel (top-left) | Tilts camera; `ch9` 1100–1900 verified | Already verified in telemetry |
| Sport switch OFF/ON | Normal vs high-speed mode | Keep OFF; map changes only if safe |
| One-key takeoff/landing (up/down arrows) | Long-press 2–3 s commands auto takeoff/land | Don't press on bench; flight-area test only |
| RTH/Pause | Long-press RTH; short press pause/cancel | Outdoors/GPS only; short-press mapping can be observed safely |

### Phase 1 — PWA + Reliable Recording to Phone/Laptop

* Add manifest/icons/apple-touch-icon and offline service worker to
  `remote/www/` so the page can be added to the home screen and opens like an
  app. Keep total added assets small.
* Improve phone recording so it does not depend on browser WebCodecs:
  * Assemble the incoming H.264 stream into a downloadable MP4/fMP4 in JS
    (reuse fMP4 muxer) and save via Blob to phone/laptop; works over plain HTTP.
  * Snapshot button: current decoded frame → JPEG download on phone.
  * Keep laptop host recording via `faith_app.py` (`ffmpeg` stream copy).
* Show clear state: recording timer, estimated size, stop & save, filename.

### Phase 2 — Camera / Gimbal & microSD Controls

* Verify microSD card (`msg_id=5` non-zero), browse/preview/download files,
  then test photo `769`, start/stop record `513`/`514` one at a time.
* Only flip `sd_capture_verified` after live verification + tests.
* Investigate safest way to expose camera settings (`msg_id=2`) and gimbal
  control (e.g. remote channel `ch9`/MAVLink) with allowlisted choices only.
  Never guess arbitrary key/value writes.

### Phase 3 — Flight Control Groundwork (Web + Future Local LLM)

Goal: pave the way for future local-LLM/voice high-level control without
compromising manual safety.

* First understand conflicts: physical Remote sends ~50 Hz OEM RC frames from
  `/dev/ttyS2`; any web injection must define precedence/override and stop on
  timeout. Analyze FC behavior on bench with props OFF.
* Add a guarded control API on Remote (e.g. `POST /api/control`) with:
  * explicit arm/disarm state machine and emergency stop;
  * deadman timeout: sticks return to neutral / disarm if commands stop;
  * strict command validation/rate limits, single client ownership, audit log;
  * no motion commands while disarmed; no autonomous commands until manual
    virtual-stick control is verified;
  * only activate after explicit user confirmation and props OFF tests.
* Start with bench arm/disarm + small motor test via web, verify `armed` flag
  and messages, then move to virtual stick UI with hold-to-move controls.
* Future local LLM/voice lives on phone/laptop and talks to the same guarded
  API (high-level intents with confirmation), not on the V3s.
* Prerequisite: richer verified telemetry (armed/mode/channels/messages/GPS
  status) and logging; no invented state.

---

## 5. Deployment Workflow ("Putting it in the Remote")

1. Edit/test in repo on `debdev` (`python3 -m unittest discover -s tests`).
2. If `faith_httpd.c` or `tty_bridge.c` changes: cross-compile static ARM binary
   (`arm-linux-gnueabihf-gcc`) and copy to Remote `/root/bridge/` via SSH/SCP
   (`ssh -F /tmp/opencode/ssh_config -o HostName=172.50.10.254 remote ...`).
3. If only `index.html` changes: copy to `/root/bridge/index.html`; reload page.
4. Restart service (`watch.sh` loops or manual restart) or reboot Remote;
   verify `faith_httpd` is running with right args and `http://172.50.10.254/`
   + `:8080` respond; check `/tmp/faith_httpd.log`.
5. Update [`docs/APP_CAPABILITIES.md`](file:///home/dog/devrepos/no-faith/docs/APP_CAPABILITIES.md)
   / [`docs/PROTOCOL.md`](file:///home/dog/devrepos/no-faith/docs/PROTOCOL.md)
   with live verification evidence. Do not commit/push unless asked.

---

## 7. Phase 1 Cross-Platform App & Single-Cable USB Tunnel (2026-12-24)

**Chosen direction:** Single shared UI (`remote/www/index.html`) wrapped in a
**Capacitor 7** native app (`app/`) so **Android**, **iPhone**, and laptop
browsers all run the same dashboard while connecting over a **single plain USB
cable** into the Remote's side Micro-AB port (`1-1.1`) — no Personal Hotspot,
no Ethernet dongle, and no home router.

### Architecture (`FMUX v1`)

* **Remote daemon ([`remote/usb_tunnel.c`](file:///home/dog/devrepos/no-faith/remote/usb_tunnel.c)):**
  * Multiplexes up to 32 concurrent HTTP/WebSocket streams to `127.0.0.1:8080` (`faith_httpd`) over one bidirectional byte stream (`8`-byte big-endian header: `"FM"`, type, flags, `stream_id`, payload length up to `16000` B).
  * **Android (AOA):** Probes only port `1-1.1` (explicitly skips `1-1.2` Wi-Fi, `1a40:0101` hub, `0bda:8153` RTL8153, and `05ac:*` Apple), switches Android phones into Open Accessory mode (`NoFaith` / `FaithMini`), and runs FMUX over bulk IN/OUT endpoints (`usbdevfs`).
  * **iPhone (`usbmuxd`):** Connects through `/usbproxy/depends/usbmuxd -p` (`/var/run/usbmuxd`) to device TCP port `23456` (`PortNumber = htons(23456) = 41051`) and upgrades the socket to FMUX.
  * **Automated test mode:** `--tcp-peer HOST:PORT` runs the exact same FMUX engine over TCP in [`tests/test_usb_tunnel.py`](file:///home/dog/devrepos/no-faith/tests/test_usb_tunnel.py).
* **Remote gateway ([`remote/faith_httpd.c`](file:///home/dog/devrepos/no-faith/remote/faith_httpd.c)):** Added `Access-Control-Allow-Origin: *` and `OPTIONS` preflight (`204`) so Capacitor WebViews talk cleanly to `http://127.0.0.1:18080` or an optional direct URL.
* **Shared UI ([`remote/www/index.html`](file:///home/dog/devrepos/no-faith/remote/www/index.html)):** Lightweight browser fallback served from Remote flash (also includes CORS compatibility, `Flight Mode`, Snapshot, and universal fMP4 recording).
* **Dedicated Capacitor App UI ([`app/src/index.html`](file:///home/dog/devrepos/no-faith/app/src/index.html)):** Approved **Clean Studio** design (`#0c0c0e` neutral dark, tactical yellow/amber `#f59e0b` accent with `#1a1000` ink, hairline frosted glass, 100% offline with zero external CDNs).
  * Seamless single `#videoStage` shared between Portrait Home mini-preview and forced-landscape Flight Mode FPV cockpit (zero stream reconnect on rotation).
  * Pro right-edge shutter rail (Snapshot flash + morphing Record MP4 button + live `REC` badge + session Media count), vertical `ch9` gimbal pitch ruler (`+7°` to `-77°`), Grid/Crosshair toggle, Mode-2 dual-stick live Telemetry visualizer + `ch5` 6-bit switch matrix, Media library (`Session` / `/SD/` / `/FL/`), and slide-up Connection Sheet.
  * Synced into `app/www/index.html` by `npm run sync:www` ([`app/scripts/sync-www.mjs`](file:///home/dog/devrepos/no-faith/app/scripts/sync-www.mjs)) and verified by [`tests/test_app_ui.py`](file:///home/dog/devrepos/no-faith/tests/test_app_ui.py).
  * All unverified microSD capture, camera setting writes, and flight commands remain hidden/blocked (`403`).
* **Capacitor app & native plugin ([`app/`](file:///home/dog/devrepos/no-faith/app/), [`app/plugins/faith-usb-tunnel/`](file:///home/dog/devrepos/no-faith/app/plugins/faith-usb-tunnel/)):**
  * Android Kotlin plugin (`FmuxBridge.kt` + `FaithUsbTunnelPlugin.kt`) handles AOA permissions/bulk I/O (`16384`-byte reads) and `MediaStore` saving (`Pictures/FaithMini`, `Movies/FaithMini`).
  * iOS Swift plugin (`FmuxBridge.swift` + `FaithUsbTunnelPlugin.swift`) listens on TCP `23456` for `usbmuxd`, bridges `127.0.0.1:18080`, and saves images/MP4s to iOS Photos via `PHPhotoLibrary`.
* **Cloud build workflow ([`.github/workflows/build-app.yml`](file:///home/dog/devrepos/no-faith/.github/workflows/build-app.yml)):**
  * Builds `FaithMini-android-debug.apk` on `ubuntu-latest` (installs directly forever, no expiry).
  * Builds unsigned `FaithMini-ios-unsigned.ipa` on `macos-latest` (sideload onto iPhone from Windows via Sideloadly / AltStore whenever needed).
* **Binary footprint (ARM static):** `tty_bridge` `454 KB`, `faith_httpd` `454 KB`, `usb_tunnel` `518 KB` (`~1.4 MB` total; fits inside Remote's `2.3 MB` free `/overlay`).

### Next Hardware Verification Steps

1. **[DONE 2026-12-24]** Deployed `remote/build/faith_httpd`, `remote/build/usb_tunnel`, `remote/www/index.html` (with forced-landscape **Flight Mode** HUD), and `remote/watch.sh` to live Remote `/root/bridge/` (`172.50.10.254`, **`1.9M` free** on `/overlay`, `tty_bridge` uninterrupted). Verified live `tty_bridge`, `faith_httpd`, `usbmuxd -p`, and `usb_tunnel` running; `OPTIONS /api/status` (`204` + CORS), `GET /api/status` (`200` + CORS), `GET /api/telemetry` (`live`), and `/` (`setFlightMode` HUD) all live.
2. Run GitHub Actions `Build Faith Mini App` workflow to produce `.apk` and unsigned `.ipa`.
3. Install APK on Android, plug one USB cable into Remote's side port, confirm AOA popup + live video + telemetry + landscape Flight Mode + Snapshot/MP4 save to Gallery.
4. Sideload IPA on iPhone (Sideloadly/AltStore), plug one USB cable into Remote's side port, confirm `usbmuxd` tunnel + live video + telemetry + landscape Flight Mode + Photos save.

---

## 6. Open Questions

1. Does Android USB tethering work with the Remote (iPhone USB carrier stayed
   0), or is an Ethernet adapter / pocket travel router required for phones?
2. For "open automatically": accept home-screen PWA + optional phone Shortcut,
   or pursue Wi-Fi captive portal (needs travel router / Remote Wi-Fi changes)?
3. microSD card availability for camera capture/media verification.
4. Which future LLM/voice flow is envisioned (phone-local LLM → HTTP API vs
   voice → mission commands)? Keep safety layer independent of LLM choice.
