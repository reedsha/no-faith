# Network, Firmware & Protocol Reference

> **Last updated:** 2026-12-04  
> **Privacy rule:** Passwords, PSKs, `/etc/shadow` hashes, and device UDIDs are intentionally omitted from this public document.

---

## 1. End-to-End Radio & Network Architecture

```text
[Drone: 172.50.10.1] ◀── 5.18 GHz Narrow-Band Wi-Fi (rtw_nb_config=6, SSID: Drone-957626) ──▶ [Remote V3s: br0 172.50.10.254]
                                                                                                    │
                                              ┌─── wlan0 (STA) ── eth0 ── usb0 (g_ether) ──────────┼── br0 bridge ── eth1 (USB 1-1.1)
                                              ▼                                                     ▼
                                     /usbproxy/proxyserver (UDP :10005)                   External USB-Ethernet Dongle (RTL8152/8153)
                                       └─ usbmuxd / libusb ──▶ Phone App                    └─ Plug-and-play LAN access for laptop PC
```

* **Why a standard phone or laptop Wi-Fi card cannot join the Drone directly:**
  * The Remote's `/etc/init.d/rc.modules` loads `8812cu.ko` with **`rtw_nb_config=6`** (Realtek narrow-band Wi-Fi channel mode) on **`5.18 GHz` (`freq=5180`, 144.4 Mb/s, `key_mgmt=NONE`)**.
  * Verified manually with an iPhone on 2026-12-02 (`Settings -> Wi-Fi -> Other...` for `Drone-957626`): iOS returned *"Could not find the network"*. The Remote's `DF-WIFI V3S V1.6` board is the **required radio bridge** to reach `172.50.10.1`.
* **Bridge configuration (`/etc/init.d/rc.final`):**
  * Creates bridge **`br0`** (`172.50.10.254/16`), sets Drone target IP **`172.50.10.1`**, and bridges **`eth0`–`eth1`**, **`usb0`–`usb1`**, and **`wlan0`–`wlan2`** into `br0`.
  * USB network drivers verified compiled in the Remote's Linux kernel (`logs/v3s_tx0_boot_115200.log`): **`cdc_ether`**, **`rndis_host`**, **`rndis_wlan`**, **`cdc_subset`**, **`ipheth`**, and **`g_ether`**. Drivers **NOT** compiled in: `sr9700`, `dm9601`, `asix`.

---

## 2. Remote Controller OS (`DF-WIFI V3S V1.6` — Tina Linux)

### 2.1 Bootloader, Kernel & Root Shell
* **Bootloader:** `U-Boot SPL 2017.01` & `U-Boot 2017.01` (`Mar 15 2023 - 20:42:48`), CPU `Allwinner V3s (SUN8I 1681)`, Model `Lichee Pi Zero`, `64 MiB DRAM`, SPI flash `zb25vq128a` (`16 MiB`).
* **Operating System:** OpenWrt-based **Tina Linux** (`Neptune, 5C1C9C53`, `BusyBox v1.27.2`), `Linux TinaLinux 4.14.212 #10 SMP Thu Mar 16 00:03:42 PDT 2023 armv7l GNU/Linux`.
* **Serial console (`UART0`, pads `TX0`/`RX0`, `115200` 8N1):** Drops straight into an **unlocked passwordless root shell** (`root@TinaLinux:/#`, `uid=0(root)`).
* **SSH (`/etc/config/dropbear`):** Runs on **TCP `:22`** (`PasswordAuth 'on'`, `RootPasswordAuth 'on'`), and `root` has an empty password in `/etc/shadow` (only `root` has `/bin/ash`).

### 2.2 SPI Flash Partition Layout (`/dev/mtd*` on `spi0.0`, 16 MiB)

| Offset Range | Partition Name | Purpose |
|---|---|---|
| `0x000000 – 0x0e0000` | `u-boot` | SPL + U-Boot bootloader |
| `0x0e0000 – 0x100000` | `dtb` | Linux Device Tree Blob (`dr_mode = otg`, `ttyS2`, etc.) |
| `0x100000 – 0x500000` | `kernel` | Compressed Linux `4.14.212` uImage/zImage |
| `0x500000 – 0xc00000` | `rootfs` | Read-only SquashFS root filesystem |
| `0xc00000 – 0xfff000` | `rootfs_data` | Writable JFFS2 + `overlayfs` overlay |
| `0xfff000 – 0x1000000` | `flag` | Boot/update status flag sector |

### 2.3 Startup Services & Configuration Files
* **`/etc/init.d/rc.final` (`14,796` B):** Configures `br0`, launches Wi-Fi (`wpa_supplicant` in `sta_mode` on `wlan0` using `/etc/addr.conf`), starts `dnsmasq`, `dropbear`, `datalink`, and `start_dataProxy`, and exports `gpio34` (`out` = `1`). *(Commented-out helpers `start_ser2net()` and `start_audiolink()` also exist; `/etc/config/network` and `/etc/config/wireless` do not exist.)*
* **`/etc/addr.conf` & `/tmp/wpa-wlan0.conf`:** `src_addr=172.50.10.254`, `dst_addr=172.50.10.1`, `wlan0_ap=no`, connects to open `Drone-957626` (`scan_ssid=1`, `key_mgmt=NONE`). Secondary factory profiles (`FP6A0001`/`FP6A0002`) also exist in `/etc/addr.conf`.
* **`/etc/dnsmasq.conf`:** Binds `br0`, runs on TCP/UDP `:53` and UDP `:67` (template `listen-address=127.0.0.1,192.168.42.6` and `dhcp-range=192.168.42.140,192.168.42.199`).
* **`/usr/sbin/datalink` (`34,712` B):** Started with `-u 1 -S ${src_addr} -D ${dst_addr}` after `stty -F /dev/ttyS1 raw speed 115200` (which logs `stty: /dev/ttyS1: I/O error` during boot). Strings contain `/dev/ttyS1`, `udp send%d,%s`, legacy IPs `192.168.42.4`/`192.168.42.6`, and `AT+WLAN05G`/`15G`/`25G`.
* **`/usbproxy/` Stack (`dataproxy-923`, `cflydrone-2022`):**
  * `usb_daemon` (`119,052` B, `/home/xww/MyProject/dataproxy/src/daemon.cpp`) spawns `/rom/usbproxy/proxyserver` / `/tmp/proxyserver`.
  * `proxyserver` (`1,470,432` B, `/home/xww/MyProject/dataproxy-923/src/`, listens on **UDP `:10005`**) bundles `usbmuxd` (`212,496` B, launched with `-p`), `libimobiledevice-1.0.so.6` (`1,468,084` B), `libplist`, `libusbmuxd`, `libusb-1.0`, and `libudev`.
  * Implements `iOSUsbMuxListener` / `iOSUsbMuxManager` + Android `libusb` handling and relays TCP `:7878`, HTTP, FTP, TTy, generic TCP/UDP, and OTA updates (`fly update`) between attached phones and `172.50.10.1`.
* **Useful on-board tools:** `socat`, `scp`, `ssh`, `gdbserver`, `iperf`, `iwinfo`, `iw`, `iwpriv`, `wpa_cli`, `cswpriv`, `reload.sh`, `audiolink`, `ser2net`, `/sbin/udhcpc`, `/usr/bin/hotplug.sh` (auto-mounts `mmcblk*` -> `/mnt/SDCARD` and `sd*` -> `/mnt/exUDISK`), `/usr/bin/monitor-selfboot.sh`.

---

## 3. Verified Drone Network Services (`172.50.10.1`)

Verified from the Remote V3s across live link captures (`2.1–2.5 ms` ping, `0%` loss, Drone MAC `bc:fd:0c:95:76:26`):

| Protocol / Port | Status | Verified Service & Details |
|---|---|---|
| **`TCP :21`** | **OPEN** | FTP server |
| **`TCP :22`** | Refused | SSH not running |
| **`TCP :23`** | **OPEN** | Telnet login `(none) login:` (sending `root` prompts `Password:`) |
| **`TCP :80`** | **OPEN** | `Cherokee/1.2.103b221205_ (UNIX)` HTTP server displaying `/icons/amba_logo.png` and directory indexes for **`/FL/`** (internal flash symlink — **not yet inspected!**) and `/SD/` |
| **`TCP :554`** | **OPEN** | RTSP live video (`rtsp://172.50.10.1/live`) — `RTSP/1.0 200 OK`, unencrypted **H.264 Main Profile L4.0** (`profile-level-id=4DE028`, `m=video 0 RTP/AVP 96`, `a=rtpmap:96 H264/90000`) |
| **`TCP :7878`** | **OPEN** | **Ambarella JSON-RPC camera control API** (zero login/cloud required) |
| `TCP :8080, :8888, :10005, :14550` | Closed | Connection refused |

### 3.1 Ambarella JSON Protocol (`TCP :7878`) Notes
* Verified session start: sending `{"msg_id":257,"token":0}` returns `{"rval":0,"msg_id":257,"param":1}` (grants `token = 1`).
* **Framing quirk:** Responses have **no trailing newline**, multiple JSON objects can arrive concatenated back-to-back in one TCP chunk, and unsolicited asynchronous event objects (`msg_id == 7`) can arrive between replies.
* Implemented safely in [`faith/ambarella.py`](file:///home/sealion/dev/drone/faith/ambarella.py) using `json.JSONDecoder().raw_decode()` and `_recv_matching_locked` (discards/queues unsolicited `msg_id == 7` events such as `"take_photo"` while waiting on matching replies).
* **Live Drone Compatibility Matrix (Verified 2026-12-04 via `192.168.1.250` -> `172.50.10.1:7878`):**
  * **Working live:** `257` (`start_session`), `1` (`get_setting("video_resolution")` -> `"2716x1524 25P 16:9"`), `5` (`get_space("free"|"total")` -> `{"rval":0,"msg_id":5,"total":0,"free":0,"speed":"high","type":"C"}` with no microSD inserted), and `7` (async `"take_photo"` notification).
  * **Timed out on live Faith Mini:** `3` (`get_all_settings`), `11` (`get_device_info`), and `13` (`get_battery`) — [`faith/web.py`](file:///home/sealion/dev/drone/faith/web.py) treats these as optional with a `1.2s` probe timeout and falls back to `video_resolution`.
  * **Verified with microSD still needed:** `513` (`start_recording`), `514` (`stop_recording`), `769` (`take_photo`), and `2` (`set_setting`) were not tested with a microSD card installed yet.
* **Live RTSP (`TCP :554/live`) UDP Requirement (Verified 2026-12-04):**
  * Drone rejects `-rtsp_transport tcp` (`Nonmatching transport in server reply`).
  * [`faith/stream.py`](file:///home/sealion/dev/drone/faith/stream.py) uses UDP RTP (`SETUP` `client_port=50000-50001`, temporary SDP `c=IN IP4 0.0.0.0`) automatically as fallback (`_iter_udp_rtsp_mjpeg`), and [`downloads/kbuild/go.sh`](file:///home/sealion/dev/drone/downloads/kbuild/go.sh) forwards Remote `172.50.10.254:50000` -> `vivodeb:50000` via `socat`.

---

## 4. Flight Control Link (`E05-MB-V1.9` `/dev/ttyS2` <-> Drone `172.50.10.1:10005` / `:10001`)

* **Verified Live Architecture (2026-12-04):**
  * `/etc/init.d/rc.final` runs `/usr/sbin/datalink -u 1 ...` against non-existent `/dev/ttyS1` (`open uart port err`), so `datalink` exits.
  * Actual Remote mainboard link is **`/dev/ttyS2` at `57600` baud (8N1)**, emitting **50 Hz MAVLink v1** frames (`0xfe 0x16 seq 0xff 0x01 0x45`, `30` B total, `11` little-endian `uint16` values `ch0..ch9` `1100..1900` + `0x01ff` trailer) and custom **`0xae 0x19` (`30` B)** local Remote-MCU frames (stock `/usbproxy/proxyserver` uses these for Remote version, stick-mode switching, and muting the return-to-home buzzer).
  * Remote sends to **`172.50.10.1:10005`** (`UDP`); Drone replies back to **`172.50.10.254:10001`** (`UDP`). Forwarding `:10001` back to `/dev/ttyS2` immediately turns Remote **`LED3` green** (`LED3` + `LED4` green, `LED5` red).
  * Custom static bridge [`downloads/kbuild/tty_bridge.c`](file:///home/sealion/dev/drone/downloads/kbuild/tty_bridge.c) replaces crashing `usb_daemon`+`proxyserver`, bridges `/dev/ttyS2` <-> `:10005`/`:10001`, tees Drone->Remote to `vivodeb:14550`, tees Remote->Drone to `vivodeb:14551`, and exposes MAVLink injection on `:14552`.
* **Drone Flight Controller Identity (Verified 2026-12-04 & 2026-12-05 on `14550`):**
  * **ArduPilot (`ap=3`), Quadrotor (`type=2`), `sysid=7`, `compid=1`** (`SYSID_SW_MREV=120`, `SYSID_PARAM_VE=23042808.0`, `ARMING_CHECK=127`).
  * Emits `HEARTBEAT` (`msgid=0`, `1 Hz`, `base_mode=0x51`, `custom_mode=0`, `sys_status=4`) and **`STATUSTEXT` (`msgid=253`, `2 Hz`, severity `2`)**: `"Barometer not healthy"`.
  * Responds to `PARAM_REQUEST_LIST` (`21`) / `PARAM_REQUEST_READ` (`20`) (`508` of `559` reported params read; `SR0_* = 2.0`, `ATC_RAT_YAW_D = nan`, `INS_ACCSCAL_* = 0.0`) and `COMMAND_ACK` (`77`), while `MAV_CMD_SET_MESSAGE_INTERVAL` (`511`) and `MAV_CMD_REQUEST_MESSAGE` (`512`) return `result=3` (`UNSUPPORTED`). Does not emit `SYS_STATUS`/`RAW_IMU`/`SCALED_PRESSURE`/`ATTITUDE` even after `REQUEST_DATA_STREAM` (`66`) and GCS `HEARTBEAT`.

---

## 5. Router-Free Field Architecture (Deployed on V3s `/root/bridge/`, 2026-12-06)

* **Verified V3s Capacity (2026-12-06):** `/overlay` has **`2.3 MB` free** (`4.0 MB` total) with `faith_httpd` (`454 KB`), `tty_bridge` (`454 KB`), `r8153_cdc.ko` (`3.4 KB`), `index.html` (`16 KB`), `dnsmasq.conf`, and `watch.sh` installed.
* **Dual-Mode Auto-Detection ([`remote/watch.sh`](file:///home/sealion/dev/drone/remote/watch.sh)):**
  * Probes `br0` (`brctl stp br0 off`, `brctl setfd br0 0`) with `udhcpc -i br0 -n -q -t 5 -T 2 -s /bin/true`:
    * **Router/LAN mode:** Sets `br0:1 192.168.1.250`, keeps `dnsmasq` stopped, runs `socat` relays + `tty_bridge` (`127.0.0.1` + `192.168.1.172`) + `faith_httpd` (`:8080` and `172.50.10.254:80`).
    * **Router-free direct point-to-point mode:** Removes `br0:1`, launches `dnsmasq -C /root/bridge/dnsmasq.conf` (`172.50.10.100–150/16`, `dhcp-option=3`/`6` omitted so iOS/Android keep local links cleanly, `faith.local -> 172.50.10.254`), runs `tty_bridge` (tees to `127.0.0.1` + active `/tmp/dnsmasq.leases` IP), and serves `faith_httpd` on `http://172.50.10.254/` and `:8080`.
* **Self-Hosted C Gateway ([`remote/faith_httpd.c`](file:///home/sealion/dev/drone/remote/faith_httpd.c) + [`remote/www/index.html`](file:///home/sealion/dev/drone/remote/www/index.html)):**
  * Serves offline UI, proxies Ambarella `:7878` (`/api/status`) and Cherokee `:80` (`/api/media`, `/api/media/content`, `/api/media/download`), parses read-only UDP `14550`/`14551` telemetry (`/api/telemetry`), blocks unverified capture/settings (`403`), and streams depacketized H.264 RTP (`client_port=50002-50003`) over WebSocket (`/ws/video`) to an in-browser ISO-BMFF fMP4 muxer (`MediaSource` / `ManagedMediaSource` for plain `http://` on Android Chrome, Desktop browsers, and iPhone Safari) plus `WebCodecs` `VideoDecoder` on secure origins, with zero V3s video transcoding. Verified live on both iPhone Safari and laptop browser (`2026-12-06`).
* **Field Connections:**
  * `[Remote OTG] -> [RTL8153] -> [Cat 6] -> [USB-C/Lightning Ethernet on iPhone/Android/Laptop]` (no router), **or** plug into a USB-powered pocket travel Wi-Fi router for wireless access.

---

## 6. Legacy Remote Control Bus (`J3` & `RP2`) Notes

* **Front `J3` `Rx` (`3.31 V`):** Emitted 10 bytes right at power-on (`f8 fc 00 00 00 00 00 00 e0 00` when captured at `115200`, [`logs/j3_rxpin_boot_115200.log`](file:///home/sealion/dev/drone/logs/j3_rxpin_boot_115200.log)), then silent.
* **Back `RP2` `TX` (`3.13 V` morning / `0.00 V` standalone evening check):** Superseded by direct `/dev/ttyS2` + [`tty_bridge.c`](file:///home/sealion/dev/drone/downloads/kbuild/tty_bridge.c) capture on V3s.
