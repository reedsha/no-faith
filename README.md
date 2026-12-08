# no-faith — Faith Mini Local Camera & Telemetry App

An **offline, login-free** local web app for the **C-Fly Faith Mini** drone and remote controller. It provides real camera video, drone media browsing/download, host-side recording, and read-only flight/remote telemetry without third-party cloud accounts.

* **Repository:** https://github.com/reedsha/no-faith
* **Why:** The official `Cfly Go` iOS app is unavailable in the local App Store, and the manual QR opens an account-gated third-party rebrand. This project communicates directly with the drone through the remote controller’s special narrow-band radio bridge.
* **Exact feature status:** See [`docs/APP_CAPABILITIES.md`](file:///home/sealion/dev/drone/docs/APP_CAPABILITIES.md). Unsupported values are hidden, and features waiting for hardware verification are listed explicitly.

## What the App Does

* Connects to the drone’s **Ambarella camera API** (`TCP :7878`) for its real session, video resolution, and microSD capacity.
* Relays the **RTSP H.264 live stream** (`:554`, UDP RTP) into a phone/laptop browser as MJPEG.
* Browses, previews, and downloads files from the drone’s **Cherokee HTTP server** (`:80`).
* Records the original H.264 stream on the host computer using **ffmpeg** (a video conversion/recording tool) and offers the completed `.mkv` for download.
* Listens for real **ArduPilot heartbeat/fault messages** and **physical remote stick/gimbal-wheel channels** on UDP `14550`/`14551`. This is strictly read-only: no arming or virtual sticks.
* Handles **No card**, **unknown**, **offline**, and **stale** states separately instead of filling the dashboard with mock values.
* Gives stage-specific errors for the app server, camera bridge, accepted-but-silent camera replies, RTSP/UDP video, media, telemetry listeners, and host recording/storage. Partial camera data appears as a warning rather than a total failure.

MicroSD photo/recording and camera-setting writes remain **hidden in live mode until verified**. Battery, device info, and get-all-settings requests are not called because this drone timed out on them.

## Requirements

* Python 3 (the app server uses only the Python standard library).
* `ffmpeg` for browser preview and host recording; `ffplay` for the optional desktop viewer.
* The working remote/V3s USB-Ethernet and UDP relay setup documented in [`docs/PROTOCOL.md`](file:///home/sealion/dev/drone/docs/PROTOCOL.md) and [`docs/TOOLS_AND_SETUP.md`](file:///home/sealion/dev/drone/docs/TOOLS_AND_SETUP.md). An ordinary phone cannot join the drone’s narrow-band Wi-Fi directly.

## Quick Start — Live Hardware Mode

```bash
python3 scripts/faith_app.py web
```

Open **http://127.0.0.1:8090/** on the computer running the app. Live mode is the default; there is no need to pass a “real” flag.

### Use a Phone and Laptop on the Same Trusted Network

```bash
python3 scripts/faith_app.py web --host 0.0.0.0 --port 8090
```

Open `http://COMPUTER-LAN-IP:8090/` in the phone or laptop browser. The computer still needs its working connection to the remote/drone bridge. If the browser offers **Add to Home Screen**, the included web manifest provides an app-like window; live functions still require the host and drone connection.

**Network warning:** `0.0.0.0` makes the unauthenticated control server reachable by other devices on that network. Use only a trusted private network, never public Wi-Fi or an Internet-facing port. The default `127.0.0.1` is safer when using only the host computer.

## Explicit Demo Mode

```bash
python3 scripts/faith_app.py web --mock
```

Demo mode simulates only the camera and media library and is clearly labeled **DEMO**. It does not simulate flight/remote telemetry and does not create pretend host recordings.

## Command-Line Tools

```bash
# Only the status requests verified on this drone (no battery/device-info probes)
python3 scripts/faith_app.py status

# Browse or download drone media
python3 scripts/faith_app.py media --path /SD/
python3 scripts/faith_app.py media --path /SD/ --download-all downloads/

# Watch with ffplay, a desktop video player, using the required UDP route
python3 scripts/faith_app.py watch

# Save the real incoming H.264 stream without re-encoding
python3 scripts/faith_app.py record-stream --output downloads/flight.mkv
```

The `photo`, `record-start`, and `record-stop` CLI commands remain research tools for a future coordinated microSD test. They are hidden and blocked by the live web API until that verification succeeds; see the enabling procedure in [`docs/APP_CAPABILITIES.md`](file:///home/sealion/dev/drone/docs/APP_CAPABILITIES.md).

## Tests

```bash
python3 -m unittest discover -s tests -v
```

Current result: **33 tests passing** across Ambarella framing, staged error APIs, Cherokee media, no-card behavior, `UdpRtspSession`/host-recording/storage lifecycle, and read-only MAVLink telemetry. See [`docs/APP_CAPABILITIES.md`](file:///home/sealion/dev/drone/docs/APP_CAPABILITIES.md) for which live-hardware checks have passed and which still await a microSD card.

## Documentation & Workspace Map

| Path | Purpose |
|---|---|
| [`AGENTS.md`](file:///home/sealion/dev/drone/AGENTS.md) | Safety, privacy, host rules, and current project state |
| [`docs/APP_CAPABILITIES.md`](file:///home/sealion/dev/drone/docs/APP_CAPABILITIES.md) | **Visible/hidden feature ledger, evidence, limitations, and verification checklist** |
| [`docs/TOOLS_AND_SETUP.md`](file:///home/sealion/dev/drone/docs/TOOLS_AND_SETUP.md) | Bench tools, host setup, and safe wiring checklist |
| [`docs/HARDWARE.md`](file:///home/sealion/dev/drone/docs/HARDWARE.md) | Remote/drone PCB notes, measured voltages, and USB layout |
| [`docs/PROTOCOL.md`](file:///home/sealion/dev/drone/docs/PROTOCOL.md) | V3s bridge, Ambarella, RTSP, Cherokee, and MAVLink details |
| [`docs/OPERATIONS_LOG.md`](file:///home/sealion/dev/drone/docs/OPERATIONS_LOG.md) | Chronological hardware observations and dead ends |
| [`faith/`](file:///home/sealion/dev/drone/faith/) | Camera, media, stream, host-recording, telemetry, and web modules |
| [`scripts/faith_app.py`](file:///home/sealion/dev/drone/scripts/faith_app.py) | CLI and local web-app entry point |
| [`tests/`](file:///home/sealion/dev/drone/tests/) | Automated protocol, web, recording, and telemetry tests |

## Safety & Public Repo Privacy

* Always remove all four propellers before powering the drone on a desk.
* Never attach a serial/logic tool’s `VCC` to a battery-powered board.
* This app does not send arming or channel-override commands.
* [`.gitignore`](file:///home/sealion/dev/drone/.gitignore) excludes raw captures, proprietary firmware/APKs, and `downloads/`. Never commit Wi-Fi passwords, password hashes, or personal device identifiers.
* Do not expose the local control server to untrusted networks.
