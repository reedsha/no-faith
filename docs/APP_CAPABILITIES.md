# Faith App Capabilities & Verification Ledger

> **Updated:** 2026-12-06  
> **Rule:** Live mode must not invent telemetry or expose commands that have not been verified on this Faith Mini. Demo mode is always started explicitly with `--mock`.

This document separates **protocol evidence** (a request or packet was observed on the real hardware) from **app verification** (the current app completed the whole workflow). Automated tests use simulated servers/processes and are not represented as hardware verification.

## 1. Current Live-Mode Feature Matrix

| Function | Live UI | Evidence and current state |
|---|---|---|
| Camera session and aircraft IP | **Shown** | Ambarella `msg_id=257` verified live. `/api/status` reports the real token and connection errors. |
| Current video resolution | **Shown** | Single-key `msg_id=1`, `type=video_resolution` verified live as `2716x1524 25P 16:9`. The app does not call `get_all_settings`. |
| microSD capacity / no-card state | **Shown** | `msg_id=5` verified live. `total=0` displays **No card**; missing/unreadable values display **unavailable**, never zero. |
| Browser live video | **Shown** | RTSP H.264 with pinned UDP `50000` (`UdpRtspSession` + `ffmpeg` MJPEG relay) verified live on the current web server (`26,008 B` JPEG frame in `3.67 s`). |
| Browse and download drone media | **Shown** | Cherokee `/SD/` and `/FL/` directory listing and file transfer are implemented and covered by HTTP tests. Both `/FL/` and `/SD/` (no card) returned empty HTTP 200 directory listings live; file preview/download still needs a microSD card. |
| Inline photo/video preview | **Shown for JPG/PNG and browser-supported video** | Direct `/api/media/content` streaming route with range forwarding for real HTTP responses. Automated tests pass; live photo/video preview needs a microSD card for end-to-end verification. Unsupported formats offer download instead of pretending to play. |
| Drone heartbeat and `STATUSTEXT` | **Shown, read-only** | Real ArduPilot heartbeat (`sysid=7`) and critical `Barometer not healthy` verified live via `/api/telemetry` (`telemetry_status: "live"`). |
| Physical remote channels | **Shown, read-only** | Real `ch0`–`ch9` frames (`msg_id=69`) on UDP `14551` verified live via `/api/telemetry` alongside drone telemetry. |
| Host-side H.264 recording | **Shown** | `LocalStreamRecorder` uses pinned-port `UdpRtspSession` + `ffmpeg` stream copy (`-c:v copy`) after cancelling active MJPEG previews (`stop_active_streams`). Verified live: `4.6 s` recording (`63,344 B` `.mkv`, `1280x720` H.264 `20 fps` via `ffprobe`) stopped cleanly and downloaded via `/api/local-record/download`. |
| Take photo to microSD (`769`) | **Hidden** | No microSD was available for verification. Live API returns HTTP `403` without sending the command. Demo mode may simulate it explicitly. |
| Start/stop microSD recording (`513`/`514`) | **Hidden** | Same microSD verification requirement. No live command is sent while `sd_capture_verified=False`. |
| Change camera settings (`2`) | **Hidden** | `set_setting` is not yet verified. Live `POST /api/settings` returns HTTP `403`; only `video_resolution` is read. |
| Battery percentage | **Not shown** | Ambarella battery `msg_id=13` timed out on the real drone. No replacement value is guessed from the remote or battery LEDs. |
| Device info / firmware version | **Not shown** | `msg_id=11` timed out. The static aircraft name **Faith Mini** is known project identity, not an invented firmware response. |
| Get-all-settings panel | **Removed** | `msg_id=3` timed out and could disrupt the control session. |
| Arming, virtual sticks, autonomous flight | **Not implemented** | The app never sends to injection port `14552` and never transmits flight-control commands. The current barometer fault also makes flight-control work unsafe and premature. |
| GPS, battery, signal strength, or health scores | **Not shown** | No verified source currently exists for these values. A heartbeat means packets are arriving; it does **not** mean the drone is healthy or safe to fly. |

## 2. Demo Mode Is Deliberately Limited

```bash
python3 scripts/faith_app.py web --mock
```

* Simulates only the Ambarella camera, microSD storage, and Cherokee media library.
* Clearly labels itself **DEMO**.
* Does **not** simulate drone heartbeat, fault messages, or physical remote channels.
* Disables host recording rather than creating pretend video files.
* Is never the default; plain `python3 scripts/faith_app.py web` always uses live clients.

## 3. Read-Only Telemetry Boundaries

* UDP `14550`: drone-to-remote traffic teed by `tty_bridge`.
* UDP `14551`: physical-remote-to-drone traffic teed by `tty_bridge`.
* Flight data is considered stale after **3 seconds**; remote channels after **2 seconds**.
* Repeated `STATUSTEXT` messages are deduplicated with a count; the latest eight distinct messages are retained.
* MAVLink v1 framing, payload lengths, and the observed remote system/component IDs are checked. **CRC checksums are not currently validated**, so the parser is telemetry-only and must not be reused as proof that a command is safe.
* Bind/receive failures appear in the telemetry footer and do not crash camera/media functions.
* No telemetry code sends UDP packets, arms the drone, overrides channels, or accesses UDP `14552`.

## 4. Host Recording Behavior

* Recording is performed by **ffmpeg**, the installed video conversion tool, using the verified UDP-oriented RTSP route and H.264 stream copy (no re-encoding).
* Files are saved on the computer running Faith App, not automatically on the phone browser.
* The browser shows the actual filename, elapsed process time, byte size, completion state, and ffmpeg error text.
* **Current bridge limitation:** stop MJPEG preview before starting host recording. The UI stops preview automatically and `FaithWebServer` also cancels active MJPEG streams (`stop_active_streams`) before opening the recording `UdpRtspSession` so both do not compete for the UDP `50000` relay. Simultaneous preview + recording needs a shared stream/relay redesign and separate verification.
* Downloads and recordings remain inside the gitignored `downloads/` directory.

## 5. Enabling a Hidden Feature After Real Verification

### MicroSD photo/video capture

1. Follow the project safety rules: propellers off and coordinate any physical action with the user.
2. Insert a suitable microSD card and confirm `msg_id=5` reports non-zero total capacity.
3. Test photo `769`, record start `513`, and record stop `514` individually. Save exact responses and verify that the files exist and open through Cherokee.
4. Only after all required workflows pass, change `DroneConfig.sd_capture_verified` in `faith/__init__.py` to `True`.
5. Update this matrix and `docs/OPERATIONS_LOG.md`; add/adjust tests for the observed responses.

### Camera setting changes

1. Test one setting and one value at a time with `msg_id=2`; read it back with single-key `msg_id=1`.
2. Record accepted values and any camera/stream side effects. Do not enable arbitrary key/value writes.
3. Keep the allowlist in `faith/web.py` narrow, add a UI only for verified choices, then change `DroneConfig.settings_write_verified` to `True`.
4. Update this document and the tests with real accepted values.

## 6. Next Hardware Verification Checklist

No microSD card was available during the 2026-12-06 live check, so the no-card items passed while the microSD items remain pending:

- [x] Current responsive UI/API opens in live mode and reports real resolution/no-card state (`/api/status`: `2716x1524 25P 16:9`, `No card`).
- [x] MJPEG preview health check and fallback work with the V3s UDP relay (`/stream.mjpeg`: `26,008 B` JPEG frame in `3.67 s`).
- [x] UDP `14550` heartbeat/fault messages and UDP `14551` stick/wheel channels arrive in `/api/telemetry` (`telemetry_status: "live"`).
- [x] Host recording produces a playable non-empty `.mkv`, stops cleanly, and downloads (`63,344 B`, `1280x720` H.264 `20 fps` verified with `ffprobe`).
- [ ] JPG/PNG inline preview and at least one real drone video download are checked with a microSD card.
- [ ] Photo and microSD recording are verified before enabling their flags.
- [ ] Each camera setting is verified independently before enabling writes.

## 7. Automated Verification

```bash
python3 -m unittest discover -s tests -v
```

Current result: **33 tests passing** across camera protocol, staged error responses, Cherokee media, no-card behavior, `UdpRtspSession`/host-recording/storage lifecycle, and read-only MAVLink telemetry. These tests prove software behavior against controlled fixtures alongside the live non-microSD checks above.

## 8. Error Reporting Model

Every web API error now includes a human-readable `error`, stable `error_code`, optional `stage`, and cautious `hint`. Technical `detail` may be included for diagnosis, but the UI leads with the meaningful explanation rather than a raw socket timeout.

| Stage | Distinguished cases |
|---|---|
| App server | Browser cannot reach Faith App; invalid server JSON; unknown API route. These are not presented as drone failures. |
| Camera control | Unreachable, refused, disconnected, accepted-but-silent response timeout, malformed JSON, session failure, command rejection. Response timeouts are not hidden by an automatic reconnect. |
| Camera partial data | Session succeeds but resolution/free/total space fails: HTTP 200 with structured `warnings`; available values remain visible. |
| Video | Host ffmpeg missing, RTSP refused/unreachable, and preview ending without usable frames. A successful TCP health check is explicitly not proof of UDP frame delivery. |
| Media | Invalid/unsafe path, missing file/folder, HTTP error, refused connection, response timeout, unreachable service. Missing `/SD/` content does not claim to prove why the card/path is unavailable. |
| Telemetry | `waiting`, `live`, `partial`, `stale`, `listener_error`, `disabled`, and `demo`. Last-known values are labeled stale; no packets does not prove camera failure. |
| Host recording | Already active, ffmpeg missing/launch failure, video process failure, no usable video, stop failure/timeout, no completed file, missing/unreadable file, unsafe path, and host folder permission/storage failure. |
| Hidden functions | MicroSD capture and camera-setting writes return their own `*_unverified` codes and explicitly state that no drone command was sent. |

Error hints list plausible checks—such as drone/remote power, `go.sh`, `tty_bridge`, the relevant TCP/UDP relay, browser codec support, or host permissions—without claiming which unverified component caused the failure.
