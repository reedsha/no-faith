# Faith Mini Drone & Remote Controller — Hardware Inspection Project (`AGENTS.md`)

> **Purpose of this file:** Any AI agent session starting in `/home/sealion/dev/drone` should read this file first. It captures the complete project context, verified host environment details, hardware investigation findings, ordered equipment, Debian host USB/udev setup instructions, safety rules, and step-by-step roadmap as of **2026-12-01**.
>
> **Living-document rule:** Keep this file updated whenever new hardware arrives, photos are uploaded, chips/pinouts/voltages/baud rates are confirmed, or firmware/protocol findings change. Clearly distinguish **verified observations** from **hypotheses to test**.

---

## 1. Project Overview & Goal

* **Target Hardware:** **C-Fly Faith Mini** drone and its dedicated **Remote Controller**.
* **Repository:** https://github.com/reedsha/no-faith (public GitHub repo for project notes and any future custom software/tooling).
* **Origin Problem:**
  * The user uses an **iPhone**, where the official **Cfly Go** companion app is missing/unavailable in their App Store (searching only surfaces unrelated apps such as *Fly Go 4*).
  * Scanning the QR code in the printed manual redirects to a third-party white-label rebrand app named **Razor X** (associated with *Drone-Clone Xperts*) that requires account sign-in. The user refuses to sign into an unrelated account-gated app for security/privacy reasons.
* **Ultimate Goal:**
  * Give AI agents running directly on the user's Debian host (`vivodeb`) **board-level visibility and control** (reading serial/bus activity, inspecting chips/settings/code, and potentially building a clean, login-free custom control/telemetry interface or hardware modification).
* **User Profile & Communication Style:**
  * The user is **very new to electronics and hardware hacking**.
  * Always explain hardware concepts in plain English, give step-by-step guidance (which probe goes where, what dial setting to use on the multimeter), and **enforce electrical and mechanical safety checks before any physical connection**.

---

## 2. Verified Host Environment (2026-12-01)

* **Workspace path:** `/home/sealion/dev/drone` (direct host filesystem; AI agents no longer run inside Docker).
* **User, Groups & Permissions:**
  * Running directly as host user `sealion` (`uid=1001`, `gid=1001`, groups: `sealion`, `sudo`).
  * `dialout` (`20`) and `plugdev` (`46`) exist on the host, though `sealion` is not yet in either group; `/etc/udev/rules.d/` is currently empty.
  * Directory `/home/sealion/dev/drone` carries `2775 umm:sealion` permissions as a harmless leftover from the earlier container setup; `AGENTS.md` is `664 sealion:sealion`.
* **Runtime environment:** Debian GNU/Linux 13 (`trixie`, `13.8`), kernel `6.12.117+deb13-amd64` (`x86_64`), hostname `vivodeb`.
* **Host hardware observed in `/sys`:**
  * ASUS laptop/board (`asus-nb-wmi` in `/sys/class/input`)
  * Intel xHCI USB controller (`0000:00:14.0`; `/sys/class/usb_role/intel_xhci_usb_sw-role-switch/role` = `host`)
  * Intel Wi-Fi (`0000:02:00.0`, `iwlwifi`, PCI ID `8086:24FD`)
  * NVIDIA GPU (`0000:01:00.0`, `nouveau`, PCI ID `10DE:174D`)
* **Direct USB & tool status (as of 2026-12-01):**
  * **Native USB access:** `/dev/bus/usb` is available directly on the host (no Docker USB passthrough needed). `lsusb` works directly and shows only USB 2.0/3.0 root hubs plus internal `13d3:5a07` (`IMC Networks VGA UVC WebCam`) and `8087:0a2b` (`Intel Corp. Bluetooth wireless interface`). No `/dev/ttyUSB*` or `/dev/ttyACM*` ports are attached yet.
  * **Already installed:** `lsusb`, `ip`, `ps`, `python3` (`3.13.5`), `dmesg` (restricted to `sudo`; returns `Operation not permitted` as non-root `sealion`).
  * **Not yet installed:** `sigrok-cli`, `openocd`, `gdb-multiarch`, `flashrom`, `binwalk`, `minicom`, `python3-serial` (`pyserial`), and `pip3`.

---

## 3. Hardware & USB Inspection Findings

### 3.1 Physical External Ports (User-Verified)
* **Drone:** External **USB Type-C** port.
* **Remote Controller:**
  * Top port: standard **Micro-USB** port (charging).
  * Phone link port: **rectangular, sharp-cornered (no corner radius) Micro-AB** socket (the OTG smartphone data port used by C-Fly / DJI Mini style remotes).

### 3.2 Host USB Bus Check (Verified While Drone & Remote Were Plugged Into Laptop)
* Checked all external root hub ports on `usb1` (USB 2.0) and `usb2` (USB 3.0):
  * `usb1-port1` through `usb1-port4` (`connect_type: hotplug`): **`state: not attached`**, `over_current_count: 0`.
  * `usb2-port1` through `usb2-port6`: **`state: not attached`**.
* Only two hardwired internal devices were present on the USB bus:
  * `1-6`: Azurewave `USB2.0 VGA UVC WebCam` (`13d3:5a07`, `uvcvideo`)
  * `1-8`: Intel Bluetooth (`8087:0a2b`, `btusb`)
* No external HID controllers/joysticks (`/sys/class/hidraw` showed only the `ELAN1300` touchpad `04F3:3057`), no serial ports (`/sys/class/tty` showed only `ttyS0`–`ttyS3`), and no USB storage (`/proc/partitions` showed only `sda`).

### 3.3 Why Direct PC USB Connection Does Not Enumerate
1. **Drone USB-C port:** Charging/power-only on stock Faith Mini units — does **not** act as USB mass storage or a Betaflight/ArduPilot serial port. Media retrieval and `.bin` firmware updates happen via the drone's **microSD card slot**.
2. **Remote Controller ports:**
   * The charging Micro-USB port has no PC data interface.
   * The rectangular Micro-AB phone OTG port operates in **USB Host** mode (designed to connect to an Android phone via Android Open Accessory / USB bulk, or an iPhone via Apple MFi `ExternalAccessory`). Because the laptop's USB controller is **also** in `host` mode (`/sys/class/usb_role/intel_xhci_usb_sw-role-switch/role` = `host`), plugging two USB hosts together results in zero enumeration.

### 3.4 Expected Architecture (Research Notes — Verify Against Physical PCBs!)
> **Status:** Unverified on this specific unit until physical teardown photos are inspected.
* **Camera / Video SoC:** Web teardown references point to **Ambarella A12** (camera/video SoCs of this class frequently use **1.8V** UART logic — never assume 3.3V without measuring).
* **Flight Controller / Remote MCU:** Typically an ARM Cortex-M / STM32-class MCU (`3.3V` UART/SWD) running customized/proprietary firmware (older C-Fly platforms show ArduPilot/MAVLink lineage, though heavily wrapped/locked).
* **RF / Digital FPV Link:** 2.4 GHz / 5 GHz proprietary digital link (references mention Artosyn / Coolchip-style baseband architectures).
* **Official Android App:** `Cfly Go` (package ID `com.cfly.go`, Shenzhen C-Fly Intelligent Technology). Manual updates typically use `.bin` files placed in the root of a FAT32 microSD card.

---

## 4. Ordered Hardware Tooling Kit (Shopee Thailand Local Stock)

All 7 items below were confirmed ordered on **2026-12-01** (verified via Shopee order screenshots). Total paid: **฿1,246** after vouchers/shipping; estimated delivery **2026-12-02 to 2026-12-03**.

| Tool | Ordered Item, Seller & Variant | Price (List / Paid) | ETA | Purpose on Debian Host | Key Notes / Caveats |
|---|---|---:|---|---|---|
| **1. USB-to-TTL Serial Adapter** | Blue `FT232RL serial port module USB to TTL serial port small board 5V 3.3V 1.8V` (*GusTron*, local TH stock) | ฿170 / **฿118** | 2026-12-03 | Read UART boot logs & interact with serial consoles (`/dev/ttyUSB0`, `pyserial`, `minicom`) | Explicitly supports **1.8V, 3.3V, and 5V** via `LEVEL` jumper; USB-A plug; includes 4× F-F Dupont wires + jumper caps. **Verify jumper matches measured pad voltage before connecting.** |
| **2. USB Logic Analyzer** | `USB Logic Analyzers 24MHz 8 Channel` (*General4_Group*, local TH stock) | ฿370 / **฿399** | 2026-12-02 | Passively sniff up to 8 unlabeled pads at once via `sigrok-cli` (`fx2lafw`), find UART/SPI/I2C & auto-detect baud rates | Includes USB cable + 10-wire F-F Dupont ribbon. Safe passive inspection tool. |
| **3. SWD Debugger** | `NA376 ST-Link V2 mini STM8 STM32 Programer` (*โอ.อาร์. เทคโนโลยี / O.R. Technology*, local TH stock) | ฿112 / **฿78** | 2026-12-02 | Probe ARM/STM32 chips via SWD (`openocd`, `gdb-multiarch`), inspect registers/RAM, read/flash if unlocked | Red aluminum USB stick with pin labels on body + 4-pin F-F Dupont cable. Consumer MCUs may have RDP readout protection enabled. |
| **4. SMD Grabber Clips** | `10 PIN Hook ... Gripper Probe Test` (*U.Y.J 22*, local TH stock) — variant **`Gripper Probe - เมีย`** | ฿132 / **฿161** | 2026-12-02 | Non-solder clipping onto tiny IC legs, vias, and test pads | Verified **`Gripper Probe - เมีย`** (Female Dupont ends) so it plugs straight onto the male pins of the FT232RL, Logic Analyzer, and ST-Link V2. |
| **5. Digital Multimeter** | `HABOTEST HT9205A-PRO` (`HT9205A-PRO`, *HABOTEST Official Store* Mall) | ฿299 / **฿207** | 2026-12-02 | Check continuity (`GND`) and measure pad voltages (`1.8V` vs `3.3V` vs `5V`) before attaching USB tools | Has `2V` / `20V` DC voltage ranges and continuity buzzer. **Verify whether a 9V battery is included upon arrival.** |
| **6. Precision Screwdriver Set** | `VVnice ชุดไขควงแม่เหล็ก S2` (*VVnice*) — variant **`ไขควง 25in1`** | ฿123 / **฿115** | ~2026-12-02–03 *(date clipped)* | Open the remote and drone enclosures without stripping small screws | Includes `⊕ 1.5 / 2.0 / 2.5 / 3.0` (`PH000`/`PH00`/`PH0`), Torx `T2–T8`, Hex `H1.5–H2.5`. **No plastic pry tool included** — use an old plastic credit/member card or guitar pick to pop housing clips. |
| **7. SPI Flash Programmer *(Phase 2 — Ordered, Hold Until PCB Inspection)*** | `CH341A 24 25 Series EEPROM Flash Read/Write (1 Set)` (*CyberMartTH*, local TH stock) | ฿139 / **฿168** | 2026-12-02 | Dump external 8-pin SOIC8/SOP8 SPI flash chips (`flashrom` + `binwalk`) if present and safe | **Keep sidelined until PCB photos confirm an 8-pin SPI flash chip and multimeter confirms voltages!** Verified listing contents from thumbnail: classic **black** CH341A USB board + green SOIC8/16 solder adapter PCB + pin headers — **no SOIC8 spring test clip** and **no 1.8V adapter** included. Never attach an unverified black CH341A (can output 5V on data pins) onto a 1.8V or 3.3V chip without confirming both chip rail voltage and CH341A data-line voltage first. |

---

## 5. Mandatory Hardware Safety Rules (Read Before Every Bench Session)

1. **Remove all 4 propellers** from the drone before powering the drone on a desk.
2. **Start with the Remote Controller first, NOT the drone.** The remote has no motors and no fragile camera gimbal ribbon cables.
3. **Measure voltage with the multimeter before connecting any USB tool:**
   * Set the `HABOTEST HT9205A-PRO` to DC Volts (`20V` or `2V` range).
   * Hold the **black** probe on a solid ground (e.g., USB connector metal shield or battery `-` pad).
   * Touch the **red** probe to each candidate test pad while powered on:
     * `0.00V` (and beeps on continuity mode to USB shield with power OFF) → `GND`
     * Steady `1.8V` or `3.3V` that flickers/dips briefly right at power-on → strong candidate for UART `TX`
4. **NEVER connect the FT232RL `VCC` pin** (or ST-Link `3.3V`/`5V` power pins) to a battery-powered board. Two power sources fighting each other can damage the board or host USB port.
5. **Always start UART probing in listen-only mode:**
   * Set the FT232RL `LEVEL` jumper to the **exact voltage measured** (`1.8V` or `3.3V` — never guess!).
   * Connect **`GND` → `GND`** and **FT232RL `RX` → board `TX`** only. Do not connect `TX` until listening succeeds and an interactive prompt is confirmed.
6. **Check CH341A pin voltages before clipping onto any flash chip:** Never attach a black CH341A directly to a `1.8V` chip (requires a `1.8V-Adapter`) or an unverified `3.3V` chip without confirming data-line voltage on the multimeter first.

---

## 6. Debian Host USB Permissions & Tooling Setup

Once the USB hardware tools arrive and are plugged into the Debian host (`vivodeb`), USB devices appear directly on the host without Docker passthrough. Configure non-root access for `sealion` and install the Linux hardware utilities:

### 6.1 Host Serial & Raw USB Permissions (Non-Root Access for `sealion`)
* **Add `sealion` to `dialout` and `plugdev`:**
  ```bash
  sudo usermod -aG dialout,plugdev sealion
  ```
  *(Log out/back in — or start a fresh shell with `newgrp` — so new group memberships take effect.)*
* **Optional `udev` rules for raw `libusb` tools:**
  * The FT232RL (`0403:6001`) creates `/dev/ttyUSB*`, which is governed by `dialout`.
  * Installing `openocd` / `sigrok-cli` (`libsigrok`) may ship default `udev` rules, or you can add `/etc/udev/rules.d/99-drone-hw-tools.rules` with `GROUP="plugdev", MODE="0660"` for the raw `libusb` adapters (`0925:3881` / `1d50:608c` Logic Analyzer, `0483:3748` ST-Link V2, `1a86:5512` CH341A — verify exact VID:PIDs with `lsusb` once plugged in):
    ```udev
    SUBSYSTEM=="usb", ATTR{idVendor}=="0925", ATTR{idProduct}=="3881", GROUP="plugdev", MODE="0660"
    SUBSYSTEM=="usb", ATTR{idVendor}=="1d50", ATTR{idProduct}=="608c", GROUP="plugdev", MODE="0660"
    SUBSYSTEM=="usb", ATTR{idVendor}=="0483", ATTR{idProduct}=="3748", GROUP="plugdev", MODE="0660"
    SUBSYSTEM=="usb", ATTR{idVendor}=="1a86", ATTR{idProduct}=="5512", GROUP="plugdev", MODE="0660"
    ```
  * Reload and trigger rules after saving:
    ```bash
    sudo udevadm control --reload-rules && sudo udevadm trigger
    ```

### 6.2 Linux Tools to Install on Debian Host (Once Hardware Is Attached)
```bash
sudo apt-get update && sudo apt-get install -y \
  sigrok-cli openocd gdb-multiarch flashrom binwalk minicom python3-serial
```
*(Debian 13 `trixie` prefers `python3-serial` via `apt` over global `pip` installs; `usbutils` / `lsusb` is already installed.)*

Quick verification once tools are plugged in:
* `lsusb` shows the connected adapters
* `ls -la /dev/ttyUSB*` shows the FT232RL when plugged in
* `sigrok-cli --scan` detects the `fx2lafw` 8CH logic analyzer

---

## 7. Step-by-Step Investigation Roadmap

### Phase 1 — Remote Controller Teardown & Chip Identification *(Immediate Next Step)*
1. Carefully open the **Remote Controller** shell using the `VVnice` screwdriver set and a plastic card/guitar pick (watch for internal battery leads or antenna coax wires before pulling halves apart).
2. Take **sharp, bright, close-up photos of both sides of the remote PCB** (angled slightly if needed so laser-etched chip markings are readable) and upload them or save them into `photos/`.
3. Agent inspects photos to:
   * Identify every IC marking (MCU, RF transceiver/baseband, USB bridge/power IC, any 8-pin SPI flash).
   * Locate candidate test point clusters (rows of 3–5 bare copper pads for UART/SWD/JTAG).

### Phase 2 — Safe Electrical Mapping & Host Tooling Setup
1. Use the `HABOTEST HT9205A-PRO` multimeter (power **OFF**, continuity mode) to map `GND` pads.
2. Measure idle/boot voltages (power **ON**, DC Volts) on candidate pads to classify `1.8V` vs `3.3V` vs `5V` rails and identify active `TX` lines.
3. Plug the USB tools into the Debian host, add `sealion` to `dialout`/`plugdev` (plus `udev` rules as needed), and install `sigrok-cli`, `openocd`, `gdb-multiarch`, `flashrom`, `binwalk`, `minicom`, and `python3-serial`.

### Phase 3 — Passive Signal Sniffing & Boot Console Capture
1. Clip `Gripper Probe - เมีย` hooks onto `GND` + candidate pads and connect to the **24MHz 8CH Logic Analyzer**.
2. Run `sigrok-cli` on the host to capture power-on traffic across up to 8 pads simultaneously, find which pads carry UART/SPI/I2C, and determine exact UART baud rates (`115200`, `57600`, `921600`, etc.).
3. Set the **FT232RL `LEVEL` jumper** to match the measured voltage (`1.8V` or `3.3V`), wire **`GND` + `RX` only** (listen-only), and log full power-on / pairing output into `logs/`.

### Phase 4 — Deep Firmware / Bus / Control Investigation
* **If an interactive UART shell or MAVLink/telemetry stream appears:** Document commands, test safe read-only queries, and evaluate sending control/calibration commands from Python on the host.
* **If an STM32/ARM SWD header is accessible:** Test `openocd` connection via **ST-Link V2** (note: check whether Readout Protection `RDP` is locked before attempting memory dumps).
* **If an 8-pin SOIC8 flash chip is present:** Confirm its voltage (`3.3V` vs `1.8V`) first, then decide on CH341A (+ `1.8V-Adapter` if needed) to dump and inspect with `flashrom` + `binwalk`.
* **Repeat Phases 1–4 for the Drone PCB** once the remote workflow is proven (always with propellers removed).

### Parallel Non-Invasive Software Path (No Soldering Needed)
* **Decompile `com.cfly.go` (Cfly Go Android APK) or Faith Mini `.bin` firmware:**
  * Placing the official `com.cfly.go` APK (or firmware `.bin`) into `firmware/` allows static analysis (`jadx`, `apktool`, `ghidra`, `binwalk`) to extract the exact USB OTG/AOA handshake, telemetry packets, calibration triggers, and H.264 video framing.
* **Talk directly to the remote's external rectangular Micro-AB port:**
  * Because the remote's OTG port acts as a USB Host, a **Linux SBC supporting USB Gadget (`device`) mode** (such as a ~$15 Raspberry Pi Zero 2 W / Pi 4 / Pi 5) or a **spare offline Android device** can emulate a phone/AOA device directly and run a clean, open-source, zero-login controller/FPV viewer.
  * *(Note for iPhone users: iOS restricts raw `ExternalAccessory` / MFi communication to Apple-certified apps, making Android or a Linux USB-Gadget bridge much more practical for custom iOS-free control.)*

---

## 8. Recommended Workspace Layout

Create and use these folders under `/home/sealion/dev/drone` as data is collected:

* `/home/sealion/dev/drone/AGENTS.md` — This master project guide and status log.
* `/home/sealion/dev/drone/.gitignore` — Excludes proprietary/large binaries (`firmware/*.apk`, `firmware/*.bin`, `logs/*.sr`) and Python cache/venv files from the public repository.
* `/home/sealion/dev/drone/photos/` — Teardown PCB photos (remote front/back, drone front/back, chip close-ups).
* `/home/sealion/dev/drone/logs/` — Raw UART captures, `sigrok` `.sr` logic traces, and `openocd` outputs.
* `/home/sealion/dev/drone/firmware/` — Dumped `.bin` flash images, official firmware updates, or APKs (`com.cfly.go`).
* `/home/sealion/dev/drone/scripts/` — Python scripts (`pyserial`, protocol decoders, custom telemetry/control tools).

---

## 9. Current Status Log

* **2026-12-01:**
  * Initial inspection (originally run inside a Docker container) checked `/sys/bus/usb/devices`; confirmed neither drone nor remote enumerates over direct PC-to-device USB (all external hotplug ports `not attached`).
  * Diagnosed iOS app issue (`Fly Go 4` unrelated, `Razor X` login-gated white-label, `Cfly Go` missing in user's App Store region).
  * Selected and vetted beginner hardware inspection kit on Shopee Thailand (FT232RL `1.8V/3.3V/5V`, 24MHz 8CH Logic Analyzer, ST-Link V2 Mini, `Gripper Probe - เมีย` clips, HABOTEST HT9205A-PRO multimeter, VVnice 25-in-1 screwdriver set; holding off on CH341A until PCB inspection).
  * Created `AGENTS.md` (earlier container `/workspace` permissions were configured and the project now lives directly on the host at `/home/sealion/dev/drone/AGENTS.md`).
  * Confirmed all 7 Shopee Thailand orders placed (฿1,246 total paid across 7 orders; ETA 2026-12-02 to 2026-12-03), verified the `Gripper Probe - เมีย` female variant on the grabber clips, and noted the `CyberMartTH` black CH341A kit includes only a solder adapter (no SOIC8 spring test clip and no 1.8V adapter) so it will remain sidelined until Phase 2 PCB + multimeter verification.
  * Transitioned AI agent execution off Docker onto the native Debian 13 (`trixie`) host `vivodeb` as `sealion`; verified direct `/dev/bus/usb`, `lsusb`, `ip`, `ps`, and `python3` (`3.13.5`) availability (`dialout`/`plugdev` group membership and hardware CLI packages `sigrok-cli`, `openocd`, `gdb-multiarch`, `flashrom`, `binwalk`, `minicom`, `python3-serial` remain pending setup).
  * Initialized `/home/sealion/dev/drone` as a Git repository tracking `https://github.com/reedsha/no-faith` (`main`), added `.gitignore`, and pushed `AGENTS.md` via `gh`.
  * **Next action:** Waiting for parcels to arrive (ETA Dec 2–3, 2026) → open **Remote Controller** → take & upload close-up PCB photos (front and back).
