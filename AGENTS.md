# Faith Mini Drone & Remote Controller — AI Session Entrypoint (`AGENTS.md`)

> **Living-Document Size Rule (`< 10 KB` Limit):** Keep this entrypoint file **under 10 KB** so the AI harness never truncates it on new sessions. Put detailed hardware pinouts, protocols, equipment lists, and chronological logs in [`docs/`](file:///home/sealion/dev/drone/docs/). Always distinguish **Verified Observations** from **Hypotheses**.

---

## 1. Project Goal & Origin

* **Target:** **C-Fly Faith Mini** drone and its **Remote Controller** ([github.com/reedsha/no-faith](https://github.com/reedsha/no-faith)).
* **Origin Problem:** The user uses an **iPhone** where official `Cfly Go` is unavailable in the local App Store, and the manual QR opens *Razor X* (an account-gated third-party rebrand refused for privacy/security reasons).
* **Absolute Goal (North Star):** Make the **Faith Mini drone genuinely usable for the user by whatever practical route works**. The custom viewer/controller and Options A/B/C are possible routes, **not the goal itself**.
* **Final Deployment Goal 1 — Independent of the Local Network:** Use the web app through a direct connection between the user's device and the Remote, **without connecting the Remote to a home/local network or router**. A private point-to-point USB or Ethernet link is acceptable. The current local-network bridge is allowed **during development**, but is not the desired final setup.
* **Final Deployment Goal 2 — Cross-Platform Access:** Support **iPhone, Android, and laptops** through safe, practical connection methods for each platform. This does not override the USB safety rules: laptops must use point-to-point Ethernet or another verified route, never a host-to-host USB cable into the Remote's side Micro-AB port.
* **Creative Solutioning:** Agents should think creatively and discuss alternative routes and trade-offs with the user instead of assuming the current reverse-engineering/custom-app path is mandatory. Every route remains subject to the safety, host, and privacy rules below.
* **Current Approach:** Give AI agents on host `vivodeb` safe board-level visibility and develop a clean, offline, login-free custom viewer/controller ([`faith/`](file:///home/sealion/dev/drone/faith/) & [`scripts/faith_app.py`](file:///home/sealion/dev/drone/scripts/faith_app.py)).

---

## 2. User Profile & Communication Rules (Mandatory)

* User is **very new to electronics and hardware hacking** — explain concepts in simple, everyday words without unexplained jargon.
* **Explain every tool mentioned** (hardware or software): briefly state what it looks like and what it does in plain language.
* Give step-by-step multimeter/probe instructions before any physical wiring.
* **Interactive coordination:** Use `ask_question` with clear **"Done / Ready"** and **"I have a question"** options for any physical desk action.
* **Always state the road/goal context:** Whenever proposing or doing any step with the user, briefly specify which route/methodology we are on (e.g., camera management vs. flight control, and *why* this step moves us toward making the drone usable) so the user always sees the big picture.
* Always use clickable `file://` links when referencing files.

---

## 3. Mandatory Safety, Host & Privacy Rules

1. **Propellers OFF** whenever the Drone is powered indoors; start bench work on the Remote first.
2. **Measure voltage first (`HABOTEST HT9205A-PRO`):** Find `GND` (power OFF, continuity buzzer) and logic level `1.8V` vs `3.3V` vs `5V` (power ON, DC Volts) before clipping any USB tool.
3. **NEVER connect `VCC` / `3V3` / `5V` power pins** from FT232RL, ST-Link V2, or the Logic Analyzer to a battery-powered board. Start UART in listen-only (`GND` + `RX` only, `LEVEL` cap matching measured voltage).
4. **Keep `CH341A` sidelined (arrived 2026-12-04 — keep in box)** until Phase 2 AND both chip rail voltage and CH341A pin voltages are measured safe.
5. **NEVER touch `vivodeb` `wlp2s0` Wi-Fi:** `vivodeb` has **only one** NIC (`wlp2s0`, no Ethernet jack) carrying SSH + AI access. Changing it disconnects the session.
6. **NEVER plug a laptop USB port into the Remote's side Micro-AB socket:** That socket is USB Host port `1-1.1` (`1a40:0101` hub) with live 5V VBUS (`musb` always sees `VBUS_ERROR`).
7. **Public repo privacy:** Never store Wi-Fi PSKs, `/etc/shadow` hashes, or personal UDIDs in tracked files. Keep [`logs/v3s_inspect_*.log`](file:///home/sealion/dev/drone/logs/), `logs/*.sr`, `firmware/*.bin`, and `downloads/` gitignored. **Do not `git commit` or `git push` unless asked.**

---

## 4. Host Quick Reference (`vivodeb`)

* **Workspace:** [`/home/sealion/dev/drone`](file:///home/sealion/dev/drone) on **Debian 13 (`trixie`)**, kernel `6.12.117+deb13-amd64` (`x86_64`), direct host access (no Docker).
* **Permissions:** User `sealion` is in `/etc/group` for `dialout` and `plugdev`; pre-relogin shells use `sg dialout -c "..."` and `sg plugdev -c "..."`. `libsigrok` udev rules exist in `/lib/udev/rules.d/`.
* **Verified Software:** `python3` (`3.13.5`), `pyserial` (`3.5`), **`sigrok-cli` (`0.7.2`)**, `ffmpeg` & `ffplay` (`7.1.5`), `lsusb`, `ssh`, `scp`, `git`, `gh`. (`openocd`, `gdb-multiarch`, `flashrom`, `binwalk`, `minicom` not yet installed.)

---

## 5. Current Status & Next-Session Continuation Plan (2026-12-06 Wrap-Up)

* **Verified Complete:**
  * **Persistent Remote Auto-Bridge & Self-Hosted Web Gateway ([`remote/`](file:///home/sealion/dev/drone/remote/)):** Installed `/root/bridge/` (`r8153_cdc.ko`, dual-mode `watch.sh`, `dnsmasq.conf`, `tty_bridge`, `faith_httpd`, `index.html` with `MediaSource`/`ManagedMediaSource` fMP4 + `WebCodecs`; `2.3 MB` free `/overlay`), hooked before `start_dataProxy` in `/etc/init.d/rc.final`. Cold-boot verified; live Drone `/api/status`, `/api/telemetry`, `/api/media?path=/FL/`, and `/ws/video` H.264 verified on **both iPhone and laptop browsers** (`192.168.1.250:8080`); direct `172.50.10.254` cable/travel-router test pending.
  * **Drone Hardware & SWD Fault Isolation ([`photos/top.jpg`](file:///home/sealion/dev/drone/photos/top.jpg), [`photos/bottom_cover_off.jpg`](file:///home/sealion/dev/drone/photos/bottom_cover_off.jpg)):** All accessible top/bottom power rails healthy (`VBAT=8.38V`, `+5V`/`PLV=5.06V`, `3.3V=3.29V`, `LW-2537G` `5V=4.69V`, `0res=5.03V`, `2R2=3.37V`, `mgrey=1.53V`, `bgrey=0.93–0.98V`). `ST-Link V2` SWD (`3.3V/SDIO/CLK/GND`) dumped FC `FLIGHT-DF816-D-v7.8-2023.5.2` (`512 KB` flash, `144 KB` SRAM) and proved I2C (`IST8310`, `BATTERY`) works while **both SPI2 sensors (`SPL06` baro `0x00` & `ICM-20608` IMU)** on the hidden middle board fail to respond, trapping boot in `"Barometer not healthy"`.
* **Faith App ([`faith/`](file:///home/sealion/dev/drone/faith/)) & Tests ([`tests/`](file:///home/sealion/dev/drone/tests/)):** **34 passing tests** (including [`tests/test_remote_httpd.py`](file:///home/sealion/dev/drone/tests/test_remote_httpd.py)); live `/FL/` (empty), status, `14550`/`14551` telemetry, MJPEG, and `63,344 B` host `.mkv` recording verified on hardware; microSD checks remain pending ([`docs/APP_CAPABILITIES.md`](file:///home/sealion/dev/drone/docs/APP_CAPABILITIES.md)).
* **Continuation Order (User Plan — DIY Repair & Self-Built App; NO warranty claim):**
  1. **DIY Drone Repair (Waiting on Soldering Kit ETA `2026-12-09`):** Open hidden middle FC layer and inspect `VDD_3V3_SENSORS` regulator/switch, `SPL06`, `ICM-20608`, and `SPI2` lines.
  2. **Track 2 & Field Deployment (Live Video Verified; Direct Cable/Travel-Router Next):** Test direct `172.50.10.254` DHCP via phone/laptop Ethernet adapter or pocket travel Wi-Fi router, and complete microSD capture checks.

---

## 6. Documentation Map (Read On Demand)

New AI sessions should open the relevant document below before acting:

| File | When to Read It |
|---|---|
| [`docs/TOOLS_AND_SETUP.md`](file:///home/sealion/dev/drone/docs/TOOLS_AND_SETUP.md) | Before bench wiring, ordering accessories (`RTL8152`/`RTL8153`, OTG), or installing host packages/udev rules |
| [`docs/HARDWARE.md`](file:///home/sealion/dev/drone/docs/HARDWARE.md) | When working with PCB headers (`J3`, `RP2`, `TX0`/`RX0`), measured voltages, chips, USB hub layout, or photos |
| [`docs/PROTOCOL.md`](file:///home/sealion/dev/drone/docs/PROTOCOL.md) | When working with Tina Linux `V3s`, `/usbproxy/`, `Drone-957626`, Ambarella `:7878`, RTSP `:554`, or Cherokee `:80` |
| [`docs/APP_CAPABILITIES.md`](file:///home/sealion/dev/drone/docs/APP_CAPABILITIES.md) | Before changing app functions; visible/hidden evidence, safe enablement flags, and live verification checklist |
| [`docs/OPERATIONS_LOG.md`](file:///home/sealion/dev/drone/docs/OPERATIONS_LOG.md) | **Before trying new V3s/Wi-Fi/USB tweaks** — contains chronological captures and the **Dead Ends** list (`rmmod`/`unbind` panic, etc.) |
| [`README.md`](file:///home/sealion/dev/drone/README.md) | Quick-start commands for `faith_app.py` and automated tests |
