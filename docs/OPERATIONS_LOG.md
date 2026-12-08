# Operations Log & Lessons Learned

> **Purpose:** Complete chronological lab notebook of everything tested, which log files hold raw captures, and all confirmed dead ends so future AI sessions never waste time repeating failed experiments.

---

## 1. Dead Ends & Do Not Repeat

| Tested Approach | Why It Failed / Hazard | What To Do Instead |
|---|---|---|
| Plugging Drone USB-C or Remote USB ports directly into laptop | Drone USB-C has no PC data interface; Remote side Micro-AB port is USB Host (`usb 1-1.1` on `1a40:0101` hub with constant 5V VBUS). Host-to-Host cannot enumerate and risks power conflict. | Inspect via internal UART/Logic Analyzer pads, or bridge through a USB-to-Ethernet adapter (`RTL8152`/`RTL8153`) on the Remote's side port. |
| Switching laptop `wlp2s0` Wi-Fi onto Drone Wi-Fi (`Drone-957626`) | `vivodeb` has **only one** NIC (`wlp2s0`, no Ethernet jack); switching it kills SSH + agent connectivity, and standard Wi-Fi cards cannot even see `rtw_nb_config=6` narrow-band APs. | Never modify `wlp2s0`. Always use the Remote's `DF-WIFI V3S V1.6` board as the radio bridge. |
| Unloading or unbinding `8812cu.ko` (`rmmod 8812cu` or sysfs `unbind 1-1.2:1.0`) on V3s | Both immediately trigger a kernel panic (`rtw_dev_remove`) and automatic warm reboot (`panic=3`) back to stock settings. | Do **not** attempt live Wi-Fi driver reloads on `DF-WIFI V3S V1.6`. *(RAM `mount -o bind` works cleanly without panicking.)* |
| Connecting laptop to `musb-hdrc.1.auto` (`usb3` / `usb0` `g_ether`) | `musb` is not routed to the external side rectangular Micro-AB port (`1a40:0101` hub `1-1.1` is), and `musb` sees constant `VBUS_ERROR in b_idle (98, VALID)` even when `gpio34 = 0`. | Keep laptop USB ports disconnected from Remote Micro-AB port. |
| Direct iPhone USB tethering (`ipheth` `eth1`) on Remote | Remote detects iPhone (`05ac:12a8`), attaches `ipheth` (`eth1`), and bridges into `br0`, but `eth1` stays `UP` without `RUNNING` (`udhcpc` fails) because Remote lacks `idevicepair` lockdown pairing on modern iOS. | Use a driverless `cdc_ether` USB-to-Ethernet adapter (`Realtek RTL8152`/`RTL8153`) via a Micro-USB OTG adapter instead. |
| Buying `HLF1081A` USB 2.0 to Ethernet adapter (฿69) | Uses `SR9700`/`JP1081A` (`sr9700`), which has **no driver** compiled in the Remote's `4.14.212` kernel. | Buy `Realtek RTL8152` or `RTL8153` (`cdc_ether` is built into the kernel). |
| BusyBox `wget http://172.50.10.1/` on V3s | Causes `Segmentation fault` on the V3s BusyBox binary. | Use `socat` on V3s, or Python `faith` client on `vivodeb`. |
| `socat -T1` + `sleep 1` against Ambarella `:7878` | `socat` closes after 1s inactivity before queued follow-up commands return. | Use [`faith/ambarella.py`](file:///home/sealion/dev/drone/faith/ambarella.py) (`JSONDecoder().raw_decode()`). |
| Querying `172.50.10.1` immediately upon Wi-Fi associate | Drone needs ~25–30 seconds after Wi-Fi link up before its Ambarella IP stack answers pings. | Wait ~30s after power-on before querying `:80`/`:554`/`:7878`. |
| Logging unmasked shell heredocs with Wi-Fi PSKs over noisy UART | Async kernel/Wi-Fi console messages can split an echoed line and defeat naive line-based redaction. | Always disable echo logging (`log_echo=False`) and use regex redaction (`_PSK_HEX_RE`) if transmitting sensitive text. |
| Loading out-of-tree `.ko` modules built against default `sunxi_defconfig` on V3s | V3s kernel has `CONFIG_PERF_EVENTS=n` and `CONFIG_MODULES_TREE_LOOKUP=n`, shifting `struct module` `init` (`0xd8`) / `exit` (`0x168`) offsets by 92 B (`insmod` freezes/breaks). | Inspect `vmlinux.bin` `m_show` (`kallsyms` + `mtd2_kernel.bin`) and build with matching config (`init_module` at `0xd8`, `cleanup_module` at `0x168`). |
| Sending `-rtsp_transport tcp` to Drone RTSP `:554/live` | Drone rejects TCP RTSP (`Nonmatching transport in server reply`). | Use UDP RTP (`client_port=50000-50001` via [`_iter_udp_rtsp_mjpeg`](file:///home/sealion/dev/drone/faith/stream.py)) and relay Remote `:50000` -> `vivodeb:50000`. |
| Plugging `COMWORK RTL8153` (`0bda:8153`) into Remote while `usb_daemon` + `proxyserver` run | Stock `proxyserver` (`CAndroidMgr`) throws `terminate called without an active exception` every 10s, and `dnsmasq` conflicts with home router DHCP. | Stop `dnsmasq`, `usb_daemon`, and `proxyserver` via [`go.sh`](file:///home/sealion/dev/drone/downloads/kbuild/go.sh) before plugging Cat 6 into the home router; run [`tty_bridge`](file:///home/sealion/dev/drone/downloads/kbuild/tty_bridge) instead. |
| Bridging only UDP `:10005` for Drone flight control | Drone (`172.50.10.1:10005`) sends MAVLink replies to **`172.50.10.254:10001`**, not `10005` (`ICMP Port Unreachable` drops telemetry). | Bind both `:10005` and `:10001` in [`tty_bridge.c`](file:///home/sealion/dev/drone/downloads/kbuild/tty_bridge.c) and forward `:10001` back to `/dev/ttyS2`. |

---

## 2. Chronological Operation Record

### 2026-12-01 — Initial Host Check, App Diagnosis & Tool Ordering
1. Checked USB enumeration with Drone & Remote plugged into laptop -> all root hub ports `not attached`; diagnosed iOS missing `Cfly Go` / login-gated `Razor X` issue.
2. Selected and ordered 7 beginner hardware tools from Shopee Thailand (฿1,246 total; ETA Dec 2–3). Marked `CH341A` black kit as sidelined for Phase 2 (no SOIC8 test clip, no `1.8V` adapter).
3. Migrated AI workspace off Docker onto native Debian 13 (`trixie`) host `vivodeb` at `/home/sealion/dev/drone`.
4. Initialized Git repo (`https://github.com/reedsha/no-faith`, `main`) with `.gitignore` and pushed initial `AGENTS.md`.

### 2026-12-02 — Hardware Teardown, Serial Consoles, Live Drone Discovery & Offline Toolkit
1. **Host setup & kit arrival:** Items 1–6 arrived on 2026-12-02; item 7 (`CH341A`) had **NOT arrived yet** (still in transit; keep sidelined for Phase 2 once it arrives). Added `sealion` to `dialout`/`plugdev`, installed `pyserial` (`3.5`), verified FT232RL (`0403:6001`) at `/dev/ttyUSB0`.
2. **Remote teardown (`E05-MB-V1.9`):** Opened Remote shell; photographed [`remote_front.jpg`](file:///home/sealion/dev/drone/remote_front.jpg) and [`remote_back.jpg`](file:///home/sealion/dev/drone/remote_back.jpg). Found sub-board `E05-KB-V0.2` on `J8`, mezzanine `J7` daughterboard, front `J3`, and back `RP2`.
3. **UART probing on `J3` & `RP2` (`scripts/uart_listen.py`):**
   * `J3` DC voltages: `3V3 = 3.33V`, `Rx = 3.31V`, `Tx = 0.00V`.
   * `J3` `Tx` capture (`logs/j3_boot_115200.log`): `0` bytes.
   * `J3` `Rx` boot capture (`logs/j3_rxpin_boot_115200.log`): 10 boot bytes (`f8 fc 00 00 00 00 00 00 e0 00`), silent afterward across baud sweep.
   * `RP2` DC voltages: `VCC = 3.33V`, `RX = 0.00V`, `TX = 3.13V`.
   * `RP2` `TX` steady capture (`logs/rp2_tx_115200.log`): 261 bytes of `0xfe` at **50 Hz** (`20 ms` interval) — queued for **Option B2** Logic Analyzer decode.
4. **Daughterboard discovery (`DF-WIFI V3S V1.6`):**
   * Photographed [`photos/j7_v3s_top.jpg`](file:///home/sealion/dev/drone/photos/j7_v3s_top.jpg) and [`photos/j7_v3s_bottom.jpg`](file:///home/sealion/dev/drone/photos/j7_v3s_bottom.jpg): Allwinner `V3s`, Zbit `25VQ128ASIG` (`16 MiB` SPI NOR), `RTL8822C` module, gold debug pads (`RX0`/`TX0` = `3.30V`).
   * Boot console (`logs/v3s_tx0_boot_115200.log`, 495 lines): Confirmed U-Boot `2017.01`, Tina Linux (`4.14.212`), MTD layout, `8812cu.ko rtw_nb_config=6`, unlocked root shell.
   * Read-only shell probes (`scripts/v3s_probe.py`, `logs/v3s_inspect_01.log`..`05.log`): Mapped `br0` (`172.50.10.254`), `Drone-957626` (`5.18 GHz`), `/etc/init.d/rc.final`, `/etc/addr.conf`, `/usbproxy/` (`usbmuxd`, `usb_daemon`, `proxyserver`), `/usr/sbin/datalink`, and `musb` vs `ehci` USB layout.
   * Tested Way 1 (`scripts/v3s_wifi_temp.py`): Confirmed `mount -o bind` works while `rmmod`/`unbind` triggers kernel panic reboot (`panic=3`). Halted Way 1 and scrubbed `/tmp/v3s_wifi_psk` + `logs/v3s_wifi_temp.log` + trimmed `logs/v3s_wifi_diag2.log`.
5. **Option A — Live Drone (`172.50.10.1`) Verification (`logs/v3s_inspect_06.log`, `07.log`):**
   * Verified `2.1–2.5 ms` ping, `0%` loss, open FTP `:21`, password-prompted Telnet `:23`, Cherokee `:80` HTTP (`/icons/amba_logo.png`, `/FL/`, `/SD/`), unencrypted H.264 RTSP `:554` (`/live`), and login-free Ambarella JSON `:7878` (`msg_id=257` -> `token=1`).
6. **Option B1 — USB Topology & iPhone USB Test (`logs/v3s_inspect_08_iphone.log`, `09_eth1.log`, `10_pair.log`):**
   * Solved full USB hardware layout: side rectangular Micro-AB port is `usb 1-1.1` on `1a40:0101` hub (`ehci-platform`) and auto-bridges `eth1` into `br0`.
   * Proved iOS `ipheth` fails carrier/DHCP without `idevicepair` lockdown pairing; vetted two Shopee listings and rejected incompatible `HLF1081A` (`sr9700`).
7. **Option C — Offline Toolkit ([`faith/`](file:///home/sealion/dev/drone/faith/), [`scripts/faith_app.py`](file:///home/sealion/dev/drone/scripts/faith_app.py), [`tests/test_faith.py`](file:///home/sealion/dev/drone/tests/test_faith.py)):**
   * Built pure-Python Ambarella `:7878` client, Cherokee `:80` media browser/downloader, RTSP `ffmpeg`/`ffplay` relay, and single-file dark-mode offline Web UI (`--mock` demo mode supported). All **6/6 automated tests pass**.
8. **Option B2 Prep & Repo Continuity Refactor:**
   * User installed `sigrok-cli` (`0.7.2`).
   * Split `50 KB` monolithic `AGENTS.md` (which exceeded auto-load limits) into compact `<10 KB` hub + `docs/` + `README.md`, and cleaned `/tmp/v3s_session_rsa*`.
9. **Option B2 — Logic Analyzer Bring-Up & Unresolved Signal Recheck (evening):**
   * **Verified:** Analyzer enumerates as `0925:3881` (`Lakeview Research Saleae Logic`). `sigrok-cli` initially lacked `fx2lafw-saleae-logic.fw`; Debian's verified `sigrok-firmware-fx2lafw 0.1.7-3` package was downloaded/extracted locally under ignored `downloads/sigrok-firmware/` (no system install). Scan and `1 MHz` test capture succeeded (`logs/logic_analyzer_selftest.sr`).
   * **Verified:** `1 MHz` VCD captures completed, but `logs/rp2_tx_live.vcd`, `logs/rp2_tx_30s_1mhz.vcd`, and `logs/j3_rx_boot_1mhz.vcd` did **not** reproduce the earlier UART streams. A `4 MHz` attempt stopped after only `820736` samples (`logs/rp2_tx_live_4mhz.vcd`); use `1 MHz` for the next attempt.
   * **Unresolved measurements:** RP2 `VCC` read `3.3V`, but later signal-pad readings conflicted with the morning measurements. The meter's SMART mode auto-selected `24 kΩ` on bare J3 `Rx`; manual `20V DC` showed `0.00V` there. Do not overwrite the morning's verified values yet—first recheck RP2 `TX` using **manual `20V DC`**, with CH1 unclipped.
   * **Next capture:** Use all 8 channels at `1 MHz` to avoid unresolved clone-label/channel-selection ambiguity (`CH1`–`CH7` + `CLK`, no `CH0`). Keep captures in ignored `logs/*.vcd`.

10. **Option B2 Recheck & Option B1 Hardware Ordered (late night):**
    * **Multimeter recheck (manual `20V DC`):** `RP2` `VCC` = `3.3 V`, while `GND`, `RX`, and `TX` all read `0.00 V` even with Remote front status LEDs lit.
    * **10s `1 MHz` 8-channel capture (`logs/rp2_tx_hand_1mhz.vcd`):** `CH1` held by hand on `RP2` `TX` with `GND` clipped to `J9` shell; confirmed clone label **`CH1` = `D0`** (`D0 = 0` steady, `D1`–`D7 = 1` floating) and `RP2` `TX` stayed flat at `0.00 V`.
    * **Decision:** Paused `RP2` probing in favor of the most reliable path to live Drone use. Re-verified `6/6` tests pass in `tests/test_faith.py`. User ordered `UGREEN Micro-USB 2.0 OTG`, `COMWORK RTL8153` (`USB3 GRAY`), and `UGREEN Cat 6 1m` (**ETA Dec 4**); `CH341A` has **ETA Dec 3** (keep sidelined).

### 2026-12-04 — Live Ethernet Bridge, `faith_app.py` Success & Drone Flight-Control Diagnosis
1. **Hardware delivery (10/10 on desk):** `CH341A` (kept sidelined in box), `UGREEN Micro-USB 2.0 OTG`, `COMWORK RTL8153` (`0bda:8153`, `bcdDevice 31.00`, `MaxPower 350mA`, 2 configurations), and `UGREEN Cat 6 1m` arrived.
2. **Custom V3s kernel module (`r8153_cdc.ko`):**
   * Dumped V3s `kallsyms.txt`, `mtd1_dtb.bin`, `mtd2_kernel.bin` -> `vmlinux.bin`, plus `/usr/sbin/datalink`, `proxyserver`, and `usb_daemon` into gitignored [`firmware/v3s_dump/`](file:///home/sealion/dev/drone/firmware/v3s_dump/).
   * Disassembled `vmlinux.bin` `m_show` (`0x1806bc`): matched `CONFIG_PERF_EVENTS=n` and `CONFIG_MODULES_TREE_LOOKUP=n` (`init_module` at `0xd8`, `cleanup_module` at `0x168`) and built [`r8153_cdc.c`](file:///home/sealion/dev/drone/downloads/kbuild/cdc_mod/r8153_cdc.c) -> `r8153_cdc.ko` (`3.5K`). Verified `insmod` (`INSMOD_RC=0`, `eth1` bridged to `br0`, `192.168.1.250` ping `~2 ms`, root SSH working).
3. **Camera & Live Bridge verification ([`faith/`](file:///home/sealion/dev/drone/faith/), [`scripts/faith_app.py`](file:///home/sealion/dev/drone/scripts/faith_app.py)):**
   * Fixed live Ambarella `:7878` framing (`_recv_matching_locked` handling unsolicited `msg_id=7`, kept socket open) and added UDP RTSP fallback (`_iter_udp_rtsp_mjpeg` on `50000-50001` + `socat` UDP `:50000` relay in [`go.sh`](file:///home/sealion/dev/drone/downloads/kbuild/go.sh)).
   * Verified live against `192.168.1.250`: `video_resolution = "2716x1524 25P 16:9"`, `free_space` (`msg_id=5`, `total: 0, free: 0` without microSD), while `device_info` (`11`), `battery` (`13`), and `get_all_settings` (`3`) time out on live C-Fly Ambarella firmware. Verified live RTSP JPEG frame (`20762` B) and user verified live Web UI (`:8090`, `"nice, it's worked"`). Automated `tests/test_faith.py`: `6/6` passed after edits.
4. **Remote flight-control teardown & `tty_bridge` bring-up:**
   * User tested both bridged and stock modes (propellers OFF): Remote (`LED4` green, `LED5` red, Sport mode ON) caused zero Drone reaction; user discovered top-left gimbal wheel board **`E05-RB-V0.4`** was disconnected from **`J6`**, reconnected it cleanly, and switched Sport mode OFF.
   * Firmware analysis proved `datalink` fails cleanly because `/dev/ttyS1` is unused, while `E05-MB-V1.9` sends 50 Hz MAVLink v1 frames (`msgid=69`/`0x45`, `57600` 8N1) on **`/dev/ttyS2`** to `proxyserver` (`172.50.10.1:10005`). Packet sniffing on `wlan0` proved the Drone replies back to **`172.50.10.254:10001`**.
   * Built [`tty_bridge.c`](file:///home/sealion/dev/drone/downloads/kbuild/tty_bridge.c) (listening on `:10005` and `:10001`, bridging `/dev/ttyS2` <-> `172.50.10.1:10005`, teeing RX->`14550`, TX->`14551`, and adding MAVLink injection port `14552` -> `10005`). Once `:10001` flowed back to `/dev/ttyS2`, Remote **`LED3` turned green** alongside `LED4` green / `LED5` red.
   * Live 8.5s stick/wheel capture proved Remote sticks (`ch1`: `1456..1900`, `ch2`: `1100..1502`) and reconnected **`E05-RB-V0.4`** wheel (`ch9`: **`1100..1900`**, centered `1498`) work 100%.
5. **Drone flight-controller (`SYSID 7`) diagnosis:**
   * Captured Drone MAVLink (`sysid=7, compid=1`, `type=2` quadrotor, `ap=3` ArduPilot, `base_mode=0x51`, `custom_mode=0`, `sys_status=4`). Across two separate boots (before and after Drone power cycle), Drone continuously emits **`STATUSTEXT (severity=2, CRITICAL): "Barometer not healthy"`** twice/sec (`ARMING_CHECK = 127`).
   * Queried ArduPilot parameters (`logs/v3s_inspect_params.log` gitignored; `377` of `559` reported params read: `SYSID_SW_MREV=120`, `GIMB_*`, `COMPASS_DEV_ID=405513`, `COMPASS_OFS_*=0`, `INS_ACCSCAL_*=0`, `INS_ACCOFFS_*=0`; `MAV_CMD_REQUEST_MESSAGE` `512` returns `UNSUPPORTED`).
   * User confirmed on Drone power-on: **only battery capacity LEDs light up** (no motor startup beeps, no gimbal stiffening/movement, no under-arm LEDs). Session wrapped before opening the Drone shell to inspect internal cables/power/barometer.

### 2026-12-04 — Faith App Real-Capability Refinement (Software/Fixtures Only)

6. **Honest live camera state:** [`faith/web.py`](file:///home/sealion/dev/drone/faith/web.py) now calls only verified Ambarella session/single-setting/storage requests. Battery, device-info, and get-all-settings UI/probes were removed. No-card (`total=0`) and unavailable values are distinct; unverified SD capture and setting writes return HTTP `403` without sending drone commands.
7. **Real functions added:** Responsive phone/laptop UI, inline Cherokee media preview/download, host-side ffmpeg H.264 recording with actual file/process state, and read-only MAVLink heartbeat/`STATUSTEXT` plus physical remote channels on UDP `14550`/`14551`. No flight injection or `14552` writes were added. Demo mode is explicit and has no simulated telemetry or host recordings.
8. **Verification boundary:** **32/32 automated tests pass** across camera, staged error responses, media, web, host-recording/storage lifecycle, and telemetry parsers/UDP loopback. This was a software-only pass: the current UI, host RTSP recording, actual media preview, and web telemetry panel still require live-hardware regression tests. No microSD was available; capture and setting writes remain hidden. See [`docs/APP_CAPABILITIES.md`](file:///home/sealion/dev/drone/docs/APP_CAPABILITIES.md) for the complete evidence matrix and enablement procedure.
9. **Staged error refinement:** Added stable error codes/hints for app-server, camera, video, media, telemetry, recording, hidden-feature, and host-storage failures. Camera connection refusal/unreachability, accepted-but-silent replies, disconnects, protocol errors, and command rejection are distinct; response timeouts no longer trigger a masking reconnect. Camera partial data returns structured warnings. Telemetry distinguishes waiting/live/partial/stale/listener error, and old values are labeled last-known. Seven focused web-error tests plus six camera-error tests were added.

### 2026-12-05 — Persistent V3s Auto-Bridge & Drone Hardware Teardown / Diagnosis

1. **Persistent Remote Auto-Bridge (`V3s` `/root/bridge/`):**
   * Over `FT232RL` `UART0` (`TX0`/`RX0`, `3.3V`), installed `/root/bridge/r8153_cdc.ko` (`md5 3dce7b803c0caf9064c5c282d3743733`) and `/root/bridge/watch.sh` (`sleep 8` startup wait, checks `/sys/bus/usb/devices/*` for `0bda:8153`, kills `dnsmasq`/`usb_daemon`/`proxyserver`/`usbmuxd`, loads `r8153_cdc.ko`, sets `br0:1 192.168.1.250`, bridges `eth1`, launches `tty_bridge` + `socat` relays), hooked cleanly before `start_dataProxy` in `/etc/init.d/rc.final` (`/root/rc.final.orig` backup; `2.9 MB` free on `/overlay`).
   * Verified cold boot plugged directly into router (`COMWORK RTL8153` + `UGREEN OTG` + Cat 6): `192.168.1.250` reachable (`~3.8 ms`), uploaded stripped `tty_bridge` (`md5 128cbfd72cdba80f55c920d7e3aec04d`) over SSH, verified Drone `172.50.10.1` (`2.2–2.4 ms` ping), `faith_app.py status --drone-ip 192.168.1.250` (`2716x1524 25P 16:9`, no microSD), and `14551` remote channel packets.
2. **Drone Top & Bottom Teardown Inspection:**
   * Opened Drone shell (battery out, propellers OFF) and photographed [`photos/top.jpg`](file:///home/sealion/dev/drone/photos/top.jpg), [`photos/top_close.jpg`](file:///home/sealion/dev/drone/photos/top_close.jpg), [`photos/bottom_close.jpg`](file:///home/sealion/dev/drone/photos/bottom_close.jpg), [`photos/bottom_cover_off.jpg`](file:///home/sealion/dev/drone/photos/bottom_cover_off.jpg), and [`photos/bottom_under_cover.jpg`](file:///home/sealion/dev/drone/photos/bottom_under_cover.jpg).
   * Top board (`GPS` + `4-in-1 ESC` + `PRO-FPC-V1.2`) cannot lift out without stressing 12 tight soldered motor wires. Multimeter (`HABOTEST HT9205A-PRO`, `20V DC`): `VBAT = 8.38 V`, `+5V = 5.06 V`, `PLV = 5.06 V`, `3.3V = 3.29 V`, `RX2 = 3.29 V`, `TX2 = 3.29 V`; empty 4-pin white port = `0.00 V, 3.40 V, 3.28 V, 0.00 V`; Drone USB-C shell continuity-beeps to `GND`.
   * Removed 2 silver screws on the bottom sensor cover (`DF816`, **`AT32F413CBT7`** optical-flow/ultrasound/gimbal pass-through). Bottom measurements: `3V3 = 3.31 V`, `Ultrasound 5V = 4.69 V`, `LW-2537G` `5V` pad (next to `OPPTO / PA15 / UT`) = `0.54 V`. All reachable plugs, ribbons, and FPC latches on top, `LW-2537G`, and `DF816` are cleanly seated with no visible burns.
3. **Deep MAVLink & Listen-Only UART Check:**
   * Retrieved `508/559` parameters (`SR0_* = 2.0`, `GND_ABS_PRESS = 101856.77`, `GND_TEMP = 19.11`, `COMPASS_DEV_ID = 405513.0`). `MAV_CMD_SET_MESSAGE_INTERVAL (511)` returns `UNSUPPORTED (3)`. Even after `REQUEST_DATA_STREAM (66)` and GCS `HEARTBEAT`, Drone emits only `HEARTBEAT (0)` and `STATUSTEXT (253): "Barometer not healthy"` (no `SYS_STATUS`, `RAW_IMU`, `SCALED_PRESSURE`, or `ATTITUDE`).
   * Listen-only `FT232RL` (`LEVEL = 3.3V`, `GND` + `RXD`) on `TX2` at boot (`115200`): `0` bytes; `RX2` + 4-pin white port while ON: `17` bytes (`<00><ff>...` pulses only).
4. **Conclusion & Next Plan:**
   * User confirmed the fault existed from initial purchase. Inner FC/barometer stack is sealed behind soldered motor wires (top) and soldered shield tabs `1..15`/`1..16` + glued U.FL coax (`LW-2537G`).
   * User chose **Path 2 first**: pursue warranty/exchange or replacement Drone mainboard/unit; **Path 3 fallback**: deeper soldered teardown/repair if Path 2 is unavailable.

### 2026-12-06 — Repo-Wide Audit & Structured Continuation Plan

1. **Overlooked clues surfaced from full repo/log review:**
   * **Uninspected `/FL/` directory on Drone HTTP `:80` ([`logs/v3s_inspect_07.log`](file:///home/sealion/dev/drone/logs/v3s_inspect_07.log#L72-L90)):** `GET /` listed both `/FL/` (internal flash symlink) and `/SD/`; `/FL/` was never opened (`python3 scripts/faith_app.py media --drone-ip 192.168.1.250 --path /FL/` takes 5s next time Drone is on).
   * **Factory-abnormal parameter flash ([`logs/v3s_inspect_params.log`](file:///home/sealion/dev/drone/logs/v3s_inspect_params.log#L290-L368)):** `ATC_RAT_YAW_D = nan` (`0xFFFFFFFF` unwritten flash) and `INS_ACCSCAL_X/Y/Z = 0.0` (should be `~1.0`), plus custom flags (`DRONE_FLY = 0.0`, `DRONE_ACTN = 1.0`, `STOP_FLY = 0.0`). Confirms abnormal factory state alongside `"Barometer not healthy"`.
   * **Key Path 3 shortcut (`LW-2537G` `5V` pad = `0.54 V`):** Sits beside two 5-pin SOT-23-5 regulator/switch ICs and a small grey inductor on the accessible bottom face of `LW-2537G` ([`photos/bottom_under_cover.jpg`](file:///home/sealion/dev/drone/photos/bottom_under_cover.jpg)). Measure resistance-to-`GND` (battery OUT) and the 3 `LW-2537G` inductors **before** ever desoldering the 12 motor wires!
   * **Remote `0xae 0x19` local commands:** Stock `/usbproxy/proxyserver` strings show local `/dev/ttyS2` commands for Remote version, stick-mode switching, and muting the return-to-home buzzer (optional future web-app feature).
   * **Router-free field deployment (Goals 1 & 2):** V3s has `2.9 MB` free `/overlay`, built-in `dnsmasq`, and static C cross-compilation — enabling **point-to-point Ethernet** (`Remote OTG -> RTL8153 -> Cat 6 -> USB-C/Lightning Ethernet` on iPhone/Android/laptop, or pocket travel Wi-Fi router) with a tiny self-hosted C web/WebSocket server on `/root/bridge/` + browser-side H.264 decoding (`WebCodecs`/`JMuxer`).

2. **Live `/FL/` Check, Host-Recording Fix & Path 2 Reassembly (2026-12-06):**
   * **Verified `/FL/` empty:** `faith_app.py media --drone-ip 192.168.1.250 --path /FL/` and raw HTTP `GET http://192.168.1.250/FL/` returned HTTP `200` with an empty directory listing (same as `/SD/` without a microSD card).
   * **Caught & fixed two live host-recording bugs in [`faith/`](file:///home/sealion/dev/drone/faith/):**
     1. Direct `ffmpeg -i rtsp://...` bound an arbitrary UDP port instead of the V3s `socat` `50000` relay (`Could not find codec parameters`). Extracted shared `UdpRtspSession` (`DESCRIBE`/`SETUP client_port=50000-50001`/`PLAY`/`TEARDOWN` + temp `.sdp`) in [`faith/stream.py`](file:///home/sealion/dev/drone/faith/stream.py) and wired it into [`faith/recording.py`](file:///home/sealion/dev/drone/faith/recording.py) and [`scripts/faith_app.py`](file:///home/sealion/dev/drone/scripts/faith_app.py) (`watch`, `record-stream`).
     2. Switching immediately from `/stream.mjpeg` to `/api/local-record/start` hit `UDP bind failed: Address already in use`; added cancellable `stop_event` stream teardown (`FaithWebServer.stop_active_streams`) in [`faith/web.py`](file:///home/sealion/dev/drone/faith/web.py) before `recorder.start()`.
   * **Verified live web regression & tests:** **33/33** unit tests pass (`python3 -m unittest discover -s tests -v`). Live `faith_app.py web --drone-ip 192.168.1.250` passed `/api/status` (`2716x1524 25P 16:9`, `No card`), `/api/telemetry` (`sysid=7`, `Barometer not healthy`, live `ch0`–`ch9`), `/stream.mjpeg` (`26,008 B` JPEG in `3.67 s`), zero-delay switch to host recording (`63,344 B` `.mkv`, `1280x720` H.264 `20 fps` verified via `ffprobe`, downloaded via `/api/local-record/download`), and HTTP `403` `sd_capture_unverified` gate on `/api/photo`.
   * **Shell reassembled temporarily (2026-12-06):** User clarified warranty/claim from China is not viable; all hardware repair/diagnosis and software work will be done DIY in-house.

3. **DIY Drone Power-Rail Recheck & Next Tooling (2026-12-06):**
   * Reopened Drone shell (`4` corner screws; battery OUT, props OFF) and verified `LW-2537G` resistance to `GND`: `LW-2537G 5V` to `Ultrasound 5V` beeps (`1.2 Ω`); `2R2` = `8.31 kΩ`, middle grey = `7.69 kΩ`, bottom grey = `0.22 kΩ` (zero shorted rails).
   * Measured live `20V DC` on `LW-2537G`: **`5V` = `4.69 V`**, **`UT` = `3.27 V`**, **`2R2` = `3.37 V`**, **middle grey = `1.53 V`**, **bottom grey = `0.93–0.98 V`**, **`0` resistor = `5.03 V`** (correcting the earlier `0.54 V` probe miss). All accessible top and bottom power rails are healthy; fault is isolated inside the hidden middle FC layer.
   * **Soldering kit ordered (ETA `2026-12-09`)**; proceeding first with non-destructive `3.3V / SDIO / CLK / GND` multimeter + `ST-Link V2` SWD check on the Top PCB.

4. **Top PCB SWD Breakthrough via `ST-Link V2` (`openocd`, 2026-12-06):**
   * Measured Top PCB `3.3V / SDIO / CLK / GND` header: `3.3V = 3.28 V`, `SDIO = 3.26 V`, `CLK = 0.00 V`, `GND = 0.00 V` (beeps to USB-C).
   * Installed `openocd` (`0.12.0`) + `gdb-multiarch` on `vivodeb`; connected `ST-Link V2` (`0483:3748`, `GND` + `SWDIO` + `SWCLK` only, no `VCC` wire).
   * **Unlocked FC discovered:** `Cortex-M4 r0p1` (`DBGMCU_IDCODE = 0x8f584511`, `512 KB` flash, `144 KB` SRAM). Dumped full firmware (`firmware/top_swd_512k.bin`, **`FLIGHT-DF816-D-v7.8-2023.5.2 (36ea946c)`**, NuttX + PX4FMU + ArduCopter) and live SRAM (`firmware/fc_sram_144k.bin`).
   * **Exact failure mechanism pinpointed:**
     * `rc.APM` starts `uorb`, `fmu mode_pwm`, `mtd` (`/fs/mtd_params`), `adc`, and `fmu sensor_reset 20`, then probes `SPL06` barometer (`SPI bus 2`, CS `3`). At `0x0804c480`, `SPL06` Chip ID register `0x0D` returned **`0x00`** instead of `0x10` (`cmp r0, #16`), jumping into `0x08044520`'s infinite `500 ms` loop (`"Barometer not healthy"` every `500 ms`), **blocking `ist8310`, `battery`, `mpu6000`/`ICM-20608`, motors, gimbal, and under-arm LEDs from ever initializing**.
     * Volatile RAM test skipping `0x080445e0` -> `0x080445d1` (`firmware/fc_sram_after_skip.bin`) proved **`IST8310` (I2C bus 1 `0x30`) and `BATTERY` (I2C bus 2 `0x50`) SUCCEED**, while **BOTH `SPL06` (SPI2 CS 3) AND `MPU6000`/`ICM-20608` (SPI2 CS 6) FAIL** (`no gyro` at `0x08044584`).
     * **Conclusion:** Both SPI2 sensors on the hidden middle FC board are silent/unpowered (e.g., dead `VDD_3V3_SENSORS` LDO / `sensor_reset` switch or broken middle-board trace/joint), whereas both I2C sensors work. Cleared breakpoints and reset FC normally.

5. **Track 2 — Self-Hosted V3s Gateway & Dual-Mode Field Bridge (`remote/`, 2026-12-06):**
   * Built [`remote/faith_httpd.c`](file:///home/sealion/dev/drone/remote/faith_httpd.c) (`454 KB` static ARM binary), [`remote/tty_bridge.c`](file:///home/sealion/dev/drone/remote/tty_bridge.c) (`454 KB`, tees `14550`/`14551` to `127.0.0.1` + optional `tee_ip` + active `/tmp/dnsmasq.leases` client), [`remote/www/index.html`](file:///home/sealion/dev/drone/remote/www/index.html) (`16 KB`, browser `WebCodecs` H.264 + read-only telemetry + media), [`remote/dnsmasq.conf`](file:///home/sealion/dev/drone/remote/dnsmasq.conf), and dual-mode [`remote/watch.sh`](file:///home/sealion/dev/drone/remote/watch.sh).
   * **Important `V3s` shell lessons learned:** Never run `ifconfig br0:1 down` on Linux `4.14` (clears `IFF_UP` on the entire `br0` interface — use `ip addr del`); never use Linux `reboot` over SSH on V3s (halts daughterboard until physical power toggle); set `brctl stp br0 off` + `brctl setfd br0 0` and wait for `eth1` carrier before `udhcpc` so router vs. direct mode detects cleanly on cold boot.
   * **Verified on hardware & automated tests (2026-12-06):**
     * Cold-boot auto-start (`Mode: router LAN (192.168.1.250)`, `2.3 MB` free `/overlay`).
     * Added plain-HTTP `MediaSource` / `ManagedMediaSource` fMP4 muxing (`buildFmp4Fragment`) in `index.html` (avoiding `WebCodecs` `[SecureContext]` limits over `http://` on Android Chrome, iPhone Safari, and Desktop browsers) and fast WebSocket disconnect polling (`ws_prune_closed_locked`) in `faith_httpd.c`.
     * Added [`tests/test_remote_httpd.py`](file:///home/sealion/dev/drone/tests/test_remote_httpd.py) (mock Ambarella, Cherokee Range, telemetry, RTP Single-NAL + FU-A WebSocket, MSE/ManagedMSE UI checks); **34/34** automated tests pass (`python3 -m unittest discover -s tests -v`).
     * Live Drone test (`192.168.1.250:8080`): `/api/status` (`2716x1524 25P 16:9`, `No card`), `/api/telemetry` (`sysid=7` + `Barometer not healthy` + `ch0..ch9`), `/api/media?path=/FL/` (empty), `/ws/video` live H.264 (`SPS`/`PPS`/`IDR`/`P-frames`), and **user confirmed live video works on both iPhone and laptop browsers**. Pending: direct `172.50.10.254` DHCP test via phone/laptop Ethernet adapter or pocket travel router.

---

## 3. Investigation Roadmap & Next-Session Continuation Plan

* **[DONE]** **Phase 1 (Remote Bridge & Control Link):** Reconnected `E05-RB-V0.4` -> `J6`, built `r8153_cdc.ko` + `tty_bridge`, and installed persistent `/root/bridge/` auto-start (`watch.sh` `sleep 8` on `0bda:8153`) in `/etc/init.d/rc.final`.
* **[DROPPED] Path 2 (Warranty Claim / Return to China):** Not viable; doing all hardware repair/replacement and software work ourselves.
* **[ACTIVE — STEP 1] DIY Drone Hardware Repair:**
  1. **[DONE]** Verified all accessible `LW-2537G` / `DF816` / Top PCB power rails are healthy (`4.69 V`, `5.03 V`, `3.37 V`, `1.53 V`, `0.95 V`).
  2. **[DONE]** Dumped FC flash & SRAM via `ST-Link V2` SWD and isolated the root cause: **both SPI bus 2 sensors (`SPL06` baro & `ICM-20608`/`MPU6000` IMU) on the hidden middle FC board fail to respond (`0x00`)**, while I2C (`IST8310` compass & `BATTERY`) works.
  3. **[WAITING ON ETA Dec 9]** Once the soldering kit arrives (`2026-12-09`), open the hidden middle FC layer and inspect the **`VDD_3V3_SENSORS` LDO/switch, `SPL06`, `ICM-20608`, and `SPI2` traces**.
* **[IN PROGRESS — STEP 3] Track 2 (Live Web App Verification & Router-Free Field Deployment):**
  1. **[DONE without microSD]** Live `faith_app.py web` regression passed (status, telemetry, MJPEG, host `.mkv` recording). Remaining in [`docs/APP_CAPABILITIES.md`](file:///home/sealion/dev/drone/docs/APP_CAPABILITIES.md): microSD media preview/download, capture (`769`/`513`/`514`), and setting writes (`2`) once a card + healthy Drone are available.
  2. **[LIVE VIDEO VERIFIED — DIRECT CABLE/ROUTER TEST NEXT]** Deployed [`remote/`](file:///home/sealion/dev/drone/remote/) to V3s `/root/bridge/` (`2.3 MB` free `/overlay`); **34/34** tests pass (including [`tests/test_remote_httpd.py`](file:///home/sealion/dev/drone/tests/test_remote_httpd.py)); live Drone H.264 video, camera status, and telemetry verified in **both iPhone and laptop browsers** (`192.168.1.250:8080`). Next: test direct `172.50.10.254` DHCP with a USB-C/Lightning Ethernet adapter or pocket travel router.
* **[PAUSED]** Option B2: `RP2` hardware probing superseded by direct V3s `/dev/ttyS2` + `tty_bridge` MAVLink capture.
