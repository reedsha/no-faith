# Tools, Hardware Inventory & Debian Host Setup

> **Last updated:** 2026-12-04  
> **Scope:** Every physical inspection tool, planned accessory, software package, Linux permission rule, custom repo script, and safety check used on host `vivodeb` for inspecting the **C-Fly Faith Mini** drone and remote controller.

---

## 1. On Desk — Arrived Hardware Toolkit (All 10 Ordered Items Arrived)

Items 1–6 arrived on **2026-12-02**, and items 7–10 (`CH341A`, `UGREEN` OTG, `COMWORK RTL8153`, `UGREEN Cat 6`) arrived on **2026-12-04**. **Keep `CH341A` sidelined in its box** until Phase 2 safety checks pass.

| # | Tool | Ordered Item, Seller & Variant | Price (List / Paid) | ETA | Status (2026-12-02) | Plain-English What It Does & Key Notes |
|---:|---|---|---:|---|---|---|
| 1 | **USB-to-TTL Serial Adapter** | Blue `FT232RL serial port module USB to TTL serial port small board 5V 3.3V 1.8V` (*GusTron*, local TH stock) | ฿170 / **฿118** | 2026-12-03 | **On desk — Verified** (`0403:6001` -> `/dev/ttyUSB0`) | Small USB stick that lets the laptop listen to or type into chip text consoles (`UART`). Has a **`LEVEL`** jumper cap supporting **`1.8V`, `3.3V`, and `5V`**; includes 4× Female-Female Dupont wires + jumper caps. **Always verify the jumper cap matches the measured pad voltage before connecting.** |
| 2 | **USB Logic Analyzer** | `USB Logic Analyzers 24MHz 8 Channel` (*General4_Group*, local TH stock) | ฿370 / **฿399** | 2026-12-02 | **On desk — Verified** (`0925:3881` -> `fx2lafw` Saleae Logic; local firmware + `1 MHz` capture verified) | Small black box with 8 input pins and a USB cable that passively watches fast electrical `HIGH`/`LOW` pulses on up to 8 wires at once (like a high-speed digital camera for signals). Works with `sigrok-cli` (`fx2lafw`). Includes USB cable + 10-wire Female-Female Dupont ribbon. This clone is labeled `CH1`–`CH7` + `CLK` (no `CH0`). **Passive & safe — never powers the board.** |
| 3 | **SWD Debugger** | `NA376 ST-Link V2 mini STM8 STM32 Programer` (*โอ.อาร์. เทคโนโลยี / O.R. Technology*, local TH stock) | ฿112 / **฿78** | 2026-12-02 | **On desk (Unused so far)** | Red aluminum USB stick with pin labels on its case + 4-pin Female-Female Dupont cable. Connects to `SWD` debug pins on STM32/ARM microcontrollers (`openocd`, `gdb-multiarch`) to inspect registers/RAM or read firmware if Readout Protection (`RDP`) is unlocked. **Never connect its `3.3V`/`5V` power pins to a battery-powered board.** |
| 4 | **SMD Grabber Clips** | `10 PIN Hook ... Gripper Probe Test` (*U.Y.J 22*, local TH stock) — variant **`Gripper Probe - เมีย`** | ฿132 / **฿161** | 2026-12-02 | **On desk — In Use** | Mini spring-loaded micro-hook test clips that grip tiny chip legs, test pads, or board holes without soldering. Ordered **`Gripper Probe - เมีย`** (Female Dupont plugs on the back) so they push straight onto the male pins of the FT232RL, Logic Analyzer, and ST-Link V2. |
| 5 | **Digital Multimeter** | `HABOTEST HT9205A-PRO` (`HT9205A-PRO`, *HABOTEST Official Store* Mall) | ฿299 / **฿207** | 2026-12-02 | **On desk — In Use** | Handheld voltage and continuity meter with black (`COM`) and red (`VΩmA`) probes. Used to find ground (`GND`) pads with power OFF (continuity buzzer) and measure pad voltage (`1.8V` vs `3.3V` vs `5V`) with power ON before attaching any USB tool. |
| 6 | **Precision Screwdriver Set** | `VVnice ชุดไขควงแม่เหล็ก S2` (*VVnice*) — variant **`ไขควง 25in1`** | ฿123 / **฿115** | ~2026-12-02–03 | **On desk — In Use** | Small magnetic bit driver set (`⊕ 1.5 / 2.0 / 2.5 / 3.0`, i.e., `PH000`/`PH00`/`PH0`, Torx `T2–T8`, Hex `H1.5–H2.5`) for opening plastic cases without stripping tiny screws. **No plastic pry tool included** — use an old plastic card or guitar pick to pop housing clips. |

---

## 2. Newly Arrived (2026-12-04) — Pending Hardware Verification

> **Status as of 2026-12-04:** All four items below have arrived on the desk. Keep `CH341A` sidelined in its box until Phase 2; verify `COMWORK RTL8153` (`0bda:8153`) and OTG bridge next.

| # | Tool | Ordered Item & Seller | Price (List / Paid) | Arrived | Status (2026-12-04) | Plain-English Notes & Safety Plan |
|---:|---|---|---:|---|---|---|
| 7 | **SPI Flash Programmer** | `CH341A 24 25 Series EEPROM Flash Read/Write (1 Set)` (*CyberMartTH*, local TH stock) | ฿139 / **฿168** | **2026-12-04** | **On desk — Sidelined (Keep in box)** | Can read/write external 8-pin SPI flash chips (`flashrom` + `binwalk`). Kit contains the classic **black** CH341A USB board + green SOIC8/16 solder adapter PCB + pin headers — **NO SOIC8 spring test clip** and **NO `1.8V` adapter** are included. **Safety rule:** Keep it sidelined in its box until Phase 2; black CH341A boards often output `5V` on data pins, so **always** measure both the target flash chip rail voltage and CH341A data-pin voltages with the multimeter before ever connecting. |
| 8 | **Micro-USB OTG Cable** | `UGREEN Micro USB 2.0 OTG` (short flexible cable, *Shopee Mall*) | ฿69 / **฿49** | **2026-12-04** | **On desk — Ready to test** | Adapts the Remote's sharp-cornered **side** rectangular Micro-AB socket (`usb 1-1.1`) to a USB-A Ethernet dongle without hitting the Remote casing. |
| 9 | **USB-to-Ethernet Adapter (`RTL8153`)** | `COMWORK USB to LAN RJ45 1G 1000Mbps RTL8153` (`USB3 GRAY`) | ฿269–฿279 | **2026-12-04** | **On desk — Ready to verify `0bda:8153`** | Verified compatible (`cdc_ether` built into Remote's `Linux 4.14.212` kernel; `eth1` auto-bridges into `br0`). Enables wired Remote-to-LAN/PC link for [`scripts/faith_app.py`](file:///home/sealion/dev/drone/scripts/faith_app.py). |
| 10 | **Ethernet Patch Cable** | `UGREEN Cat 6 UTP Patch LAN (Black 1m)` (*Shopee Mall*) | ฿80 / **฿69** | **2026-12-04** | **On desk — Ready to test** | Connects the Remote's `RTL8153` adapter to a home router (with Remote `dnsmasq` disabled so it doesn't conflict) or a second `RTL8153` on `vivodeb`. |

---

## 3. Optional / Future Items — NOT Ordered Yet

> **Status as of 2026-12-02:** Core wired-bridge hardware is now ordered (Section 2). The items below remain optional for future phases.

* **Why network bridge hardware is recommended:** The Remote Controller's `DF-WIFI V3S V1.6` board automatically bridges any kernel-supported USB-to-Ethernet adapter (`cdc_ether`) on its **side** rectangular Micro-AB port (`usb 1-1.1`) directly into `br0` (`172.50.10.254` <-> Drone `172.50.10.1`). That gives plug-and-play access to the Drone for [`scripts/faith_app.py`](file:///home/sealion/dev/drone/scripts/faith_app.py) without Apple pairing headaches (`ipheth`).

| Item | Recommended Spec / Variant (Approx. TH Price) | Qty | Status (2026-12-02) | Purpose & Compatibility Notes |
|---|---|---:|---|---|
| **Avoided Incompatible Dongles** *(Reference)* | `HLF1081A` (`SR9700`), `AX88772`, `RTL8156B` (2.5G) | — | **Do Not Buy** | `SR9700` and `AX88772` lack drivers in Remote's `4.14.212` kernel; `RTL8156B` 2.5G is unreliable on older `4.14` kernels. |
| **Soldering Kit** *(Ordered)* | Soldering kit (in transit) | — | **ETA 2026-12-09** | Ordered for opening soldered shield tabs / motor wires on the hidden middle FC layer if non-destructive checks point there. |
| **Pocket Travel Wi-Fi Router** *(Optional)* | Compact portable Wi-Fi router with an Ethernet LAN/WAN port | `1×` | **Optional — Not ordered yet** | Lets both `vivodeb` and an iPhone connect wirelessly outdoors to the Drone (`172.50.10.1`) via the Remote's Ethernet bridge without using home Wi-Fi. |
| **SOIC8 / SOP8 Spring Test Clip** *(Optional, Phase 2)* | Clip-on 8-pin test clip with Dupont leads for `CH341A` | `1×` | **Optional — Not ordered yet** | Non-solder clip for external 8-pin SPI flash chips if we ever read flash with `CH341A` instead of dumping over software from the `V3s` Linux root shell. |
| **`1.8V` Level Adapter for `CH341A`** *(Optional, Phase 2)* | `CH341A 1.8V Adapter` module | `1×` | **Optional — Not ordered yet** | Only needed if a future Drone teardown finds a `1.8V` SPI flash chip (e.g., Ambarella camera board) that we choose to dump via `CH341A`. |
| **Second USB Wi-Fi Dongle (`vivodeb`) OR Pi Zero 2 W / Spare Offline Android** *(Optional Alternatives)* | Linux-compatible USB Wi-Fi adapter OR Linux USB-Gadget SBC / Android phone | `1×` | **Optional — Not ordered yet** | Alternative ways to add a second wireless link on `vivodeb` (without touching `wlp2s0`) or emulate a USB Gadget/AOA device directly on the Remote's side OTG port. |
| **Plastic Pry Tool / Spudger** *(No Need to Buy)* | Old plastic credit/member card or guitar pick | — | **Not needed (Use household item)** | `VVnice 25in1` has no pry tool; a thin plastic card or guitar pick pops housing clips safely. |

---

## 4. Verified Debian Host (`vivodeb`) Environment

* **Workspace path:** [`/home/sealion/dev/drone`](file:///home/sealion/dev/drone) directly on the host filesystem (AI agents no longer run inside Docker). Directory `2775 umm:sealion` permissions are a harmless leftover from the earlier container setup.
* **OS & Kernel:** Debian GNU/Linux 13 (`trixie`, `13.8`), kernel `6.12.117+deb13-amd64` (`x86_64`), hostname `vivodeb`.
* **Host hardware observed in `/sys`:**
  * ASUS laptop/board (`asus-nb-wmi` in `/sys/class/input`)
  * Intel xHCI USB controller (`0000:00:14.0`; `/sys/class/usb_role/intel_xhci_usb_sw-role-switch/role` = `host`)
  * Intel Wi-Fi (`0000:02:00.0`, `iwlwifi`, PCI ID `8086:24FD`, interface `wlp2s0` on `ridasamadi_5G` `192.168.1.172/24`)
  * NVIDIA GPU (`0000:01:00.0`, `nouveau`, PCI ID `10DE:174D`)
  * Built-in USB devices always present in `lsusb`: `13d3:5a07` (`IMC Networks VGA UVC WebCam` / Azurewave `uvcvideo` on `1-6`), `8087:0a2b` (`Intel Corp. Bluetooth wireless interface` / `btusb` on `1-8`), plus internal `ELAN1300` touchpad (`04F3:3057` in `/sys/class/hidraw`).
* **CRITICAL Host Networking Constraint (verified 2026-12-02):**
  * `vivodeb` has **ONLY ONE** physical network interface: `wlp2s0` (there is no Ethernet NIC). It carries both the user's SSH session and AI agent connectivity.
  * **NEVER** switch `wlp2s0` onto `Drone-957626` or shut down `wlp2s0`, or remote/agent access will drop immediately.

### 4.1 Linux User Groups & USB (`udev`) Permissions
* User `sealion` (`uid=1001`, `gid=1001`) has been added in `/etc/group` to:
  * **`sudo`** (`27`, requires password)
  * **`dialout`** (`20`, governs `/dev/ttyUSB*` such as the FT232RL)
  * **`plugdev`** (`46`, governs raw USB hardware tools)
* **Session group note:** Shells started before group changes still display only `uid=1001(sealion) groups=1001(sealion),27(sudo)` in `id`. Until the user fully logs out and back in, prefix serial/USB commands with `sg dialout -c "..."` or `sg plugdev -c "..."`.
* **`dmesg` restriction:** Requires `sudo` (`dmesg` returns `Operation not permitted` for unprivileged `sealion`).
* **Logic Analyzer (`libsigrok`) `udev` rules:** Installing `sigrok-cli` automatically installed:
  * `/lib/udev/rules.d/60-libsigrok.rules`
  * `/lib/udev/rules.d/61-libsigrok-plugdev.rules`
  * `/lib/udev/rules.d/61-libsigrok-uaccess.rules`
* **`/etc/udev/rules.d/`:** Currently empty. If an adapter VID:PID is not covered by `libsigrok`, add `/etc/udev/rules.d/99-drone-hw-tools.rules` (using the exact VID:PIDs verified with `lsusb`) and reload:
  ```udev
  # Verify VID:PIDs with lsusb before enabling
  SUBSYSTEM=="usb", ATTR{idVendor}=="0925", ATTR{idProduct}=="3881", GROUP="plugdev", MODE="0660"
  SUBSYSTEM=="usb", ATTR{idVendor}=="1d50", ATTR{idProduct}=="608c", GROUP="plugdev", MODE="0660"
  SUBSYSTEM=="usb", ATTR{idVendor}=="0483", ATTR{idProduct}=="3748", GROUP="plugdev", MODE="0660"
  SUBSYSTEM=="usb", ATTR{idVendor}=="1a86", ATTR{idProduct}=="5512", GROUP="plugdev", MODE="0660"
  ```
  ```bash
  sudo udevadm control --reload-rules && sudo udevadm trigger
  ```

---

## 5. Host Software & Custom Repo Tooling

### 5.1 Installed & Verified on `vivodeb`
* **`python3` (`3.13.5`) & `pyserial` (`3.5`):** Runs our local serial probes, web dashboard, and tests.
* **`sigrok-cli` (`0.7.2`, installed 2026-12-02, `/usr/bin/sigrok-cli`):** Command-line logic analyzer capture and protocol decoder. The analyzer needs `fx2lafw-saleae-logic.fw`; the official Debian `sigrok-firmware-fx2lafw 0.1.7-3` package (SHA256-verified) is extracted locally under ignored `downloads/sigrok-firmware/pkg/usr/share/sigrok-firmware/`. Prefix commands with `XDG_DATA_HOME=/home/sealion/dev/drone/downloads/sigrok-firmware/pkg/usr/share` (inside `sg plugdev -c "..."`) instead of installing files system-wide. `1 MHz` capture is verified; a `4 MHz` attempt stopped early.
* **`ffmpeg` & `ffplay` (`7.1.5-0+deb13u1`):** Plays and records the Drone's live H.264 RTSP video stream and relays MJPEG frames for the Web UI.
* **System & Git CLI utilities:** `lsusb`, `ip`, `ps`, `stty`, `iw`, `iwlist`, `wpa_cli`, `ssh`, `scp`, `git`, `gh`.

### 5.2 Not Yet Installed (Install Only When Needed in Phase 2)
* `openocd` (SWD debugger server for ST-Link V2), `gdb-multiarch` (ARM debugger), `flashrom` (SPI flash dumper for CH341A), `binwalk` (firmware image unpacker), `minicom` (interactive serial terminal), `nmcli`, `nmap`, `tcpdump`, `rfkill`, `pip3`.
* Install command when needed (Debian 13 `trixie` prefers `apt` packages like `python3-serial` over global `pip`):
  ```bash
  sudo apt-get update && sudo apt-get install -y \
    openocd gdb-multiarch flashrom binwalk minicom python3-serial
  ```

### 5.3 Custom Repo Modules & Scripts
* **Offline Drone Toolkit ([`faith/`](file:///home/sealion/dev/drone/faith/)):** Pure Python 3 stdlib + `ffmpeg`/`ffplay` package ([`DroneConfig`](file:///home/sealion/dev/drone/faith/__init__.py)):
  * [`faith/ambarella.py`](file:///home/sealion/dev/drone/faith/ambarella.py): Thread-safe TCP `:7878` JSON camera control client (`AmbarellaClient`, `MockAmbarellaClient`, handles newline-free & concatenated JSON and skips unsolicited `msg_id=7` notifications).
  * [`faith/media.py`](file:///home/sealion/dev/drone/faith/media.py): HTTP `:80` Cherokee directory parser & file downloader (`CherokeeMediaClient`, `MockMediaClient`, path traversal guard `sanitize_remote_path`).
  * [`faith/stream.py`](file:///home/sealion/dev/drone/faith/stream.py): `RTSPStreamer` for `ffplay` live viewing, `ffmpeg` MJPEG frame extraction, lossless `-c:v copy` recording, and demo JPEG generation.
  * [`faith/web.py`](file:///home/sealion/dev/drone/faith/web.py): Single-file offline dark-mode HTML/JS control & preview Web UI (`FaithWebServer`, `--mock` demo mode supported).
* **CLI Scripts ([`scripts/`](file:///home/sealion/dev/drone/scripts/)):**
  * [`scripts/faith_app.py`](file:///home/sealion/dev/drone/scripts/faith_app.py): Main CLI (`web`, `status`, `photo`, `record-start`, `record-stop`, `media`, `watch`, `record-stream`).
  * [`scripts/uart_listen.py`](file:///home/sealion/dev/drone/scripts/uart_listen.py): Passive listen-only UART capture logger (`0403:6001` FT232RL).
  * [`scripts/v3s_probe.py`](file:///home/sealion/dev/drone/scripts/v3s_probe.py): Automated read-only serial inspector for the `DF-WIFI V3S V1.6` Tina Linux shell (`--preset` passes 1–7 & USB tests).
  * [`scripts/v3s_wifi_temp.py`](file:///home/sealion/dev/drone/scripts/v3s_wifi_temp.py): Archived Way 1 experiment tool (RAM-only Wi-Fi reload diagnostic; kept for reference — **do not run `rmmod`/`unbind`**, as both panic the V3s).
* **Automated Test Suite ([`tests/test_faith.py`](file:///home/sealion/dev/drone/tests/test_faith.py)):** 6 unit + mock-server integration tests (run `python3 -m unittest discover -s /home/sealion/dev/drone/tests -v`).

---

## 6. Step-by-Step Desk Safety Checklist

1. **Remove all 4 propellers** from the drone before powering it on indoors.
2. **Keep power OFF while clipping hooks or touching probes**; turn power ON only after inspecting clips to make sure none touch nearby metal.
3. **Measure voltage with the `HABOTEST HT9205A-PRO` multimeter first:**
   * **Find `GND` (Power OFF):** Set dial to continuity/beeper mode, touch black probe to a metal USB shell (`J9`), touch red probe to candidate pad -> beep / `~0.00V` means `GND`.
   * **Check Logic Voltage (Power ON):** Set dial to DC Volts (`20V` or `2V`), black probe on USB shell `GND`, red probe on candidate pad -> distinguish `1.8V` vs `3.3V` vs `5V`. Steady `1.8V` or `3.3V` (or slightly lower like `3.13V`) indicates an active output/idle line (`TX`).
4. **NEVER connect `VCC` / `3V3` / `5V` power pins** from the FT232RL, Logic Analyzer, or ST-Link V2 onto a battery-powered board.
5. **Listen-only first on UART:** Verify the FT232RL `LEVEL` cap matches the measured voltage (`1.8V` or `3.3V`), and connect **`GND` -> `GND`** and **FT232RL `RX` -> board `TX`** only until an interactive console is verified.
6. **Keep `CH341A` sidelined (still in transit as of 2026-12-02)** until it arrives AND chip rail voltage plus CH341A pin voltages are both measured and verified safe.
