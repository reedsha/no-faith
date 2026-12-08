# Hardware Reference — Remote Controller & Drone

> **Last updated:** 2026-12-04  
> **Rule:** Clearly separate **Verified Observations** (measured with multimeter, inspected in photos, or captured over serial/USB) from **Unverified Hypotheses**.

---

## 1. External Ports & Direct Laptop USB Enumeration

### 1.1 Physical Ports (Verified)
* **Drone:** External **USB Type-C** port (charging/power-only on stock units; media retrieval and FAT32 `.bin` updates use the **microSD card slot**).
* **Remote Controller:**
  * **Top port (`J9`):** Standard rounded **Micro-USB** port — charging only, no PC data interface.
  * **Side port:** **Sharp-cornered rectangular (no corner radius) Micro-AB** socket — operates in **USB 2.0 Host** mode for linking a smartphone (`ipheth` / `usbmuxd` / Android OTG).

### 1.2 Direct PC-to-Device USB Bus Check (Verified 2026-12-01)
When both the Drone and Remote were plugged directly into the laptop:
* All external root hub ports returned `state: not attached`, `over_current_count: 0` (`usb1-port1`..`usb1-port4`, `usb2-port1`..`usb2-port6`).
* No external joysticks (`/sys/class/hidraw` showed only internal touchpad `ELAN1300` `04F3:3057`), no serial ports (`/sys/class/tty` showed only `ttyS0`–`ttyS3`), and no USB storage (`/proc/partitions` showed only `sda`).
* **Why:**
  1. Drone USB-C has no PC data lines active in stock configuration.
  2. Remote side rectangular Micro-AB port is a **USB Host** (`1a40:0101` hub feeding 5V VBUS), and the laptop's Intel xHCI controller is also in **`host`** mode (`/sys/class/usb_role/intel_xhci_usb_sw-role-switch/role` = `host`). Connecting two USB hosts together produces zero enumeration and risks VBUS fighting — **never** plug a laptop USB port directly into the Remote's side Micro-AB socket.

---

## 2. Remote Controller Mainboard (`E05-MB-V1.9`)

* **Board silkscreen markings (front, lower-middle):** **`E05-MB-V1.9`**, **`20221108`**, **`2321`**.
* **Archived photos (`750×1000` JPEG):**
  * Front side: [`remote_front.jpg`](file:///home/sealion/dev/drone/remote_front.jpg)
  * Back side: [`remote_back.jpg`](file:///home/sealion/dev/drone/remote_back.jpg)

### 2.1 Connectors & Sub-Boards
* **`J9` (front left / top edge):** Micro-USB charging socket (metal shell verified `GND`).
* **`J1` (back bottom):** 2-pin white JST Li-ion battery connector.
* **`J7` (back middle-right):** 2×8 (`16-pin`) black female mezzanine socket next to electrolytic capacitor `C41` and `TP16`. Houses the `DF-WIFI V3S V1.6` daughterboard.
* **`J8` (front center-right, below `U5`, right of buzzer `BZ1`):** 4-pin white SMD header connected to key/button sub-board marked **`E05-KB-V0.2`**.
* **`J6` & `E05-RB-V0.4` (top-left finger wheel sub-board, verified 2026-12-04):** Small sensor board with thumb wheel (~0.5 cm travel left/right) plugging into **`J6`**. Found disconnected during teardown; once plugged into `J6`, MAVLink `ch9` shifted from `1565` to centered `1498` and sweeps smoothly across **`1100–1900`**.
* **Front Status LEDs (Verified 2026-12-04):** `LED4` green + `LED5` red when Remote is on without Drone heartbeat; **`LED3` turns green** alongside `LED4` green / `LED5` red once Drone MAVLink replies (`172.50.10.254:10001`) reach `/dev/ttyS2`.
* **Side Phone OTG Harness (back top):** 4-wire harness (red/yellow/white/black) running from the side rectangular Micro-AB socket to a 4-pin white SMD connector right above `J7` (carrying `1a40:0101` hub USB signals + constant 5V VBUS).

### 2.2 Integrated Circuits & Landmarks *(Macro Photos Needed to Read Laser Etchings)*
* **`U8` (front upper-middle):** Square black QFN IC next to silver metal-can crystal and resistor array `RP1` *(Hypothesis: main Remote MCU reading joysticks/buttons)*.
* **`U5` (front center):** 16-pin SOIC IC.
* **Power / Charging ICs:**
  * `U1`: 8-pin SOIC near `4R7` inductor `L3` and `R082` current-sense resistor `R40`.
  * `U2`: 8-pin SOIC near `2R2` inductor `L1`.
  * `U6`: SOT-23 near `4R7` inductor `L2`.
  * `U4`: SOT-23 on back side.
* **Other features:** `BZ1` (piezo buzzer), `S1`/`S2` + edge tactile switches, `LED1`–`LED5`, test points `TP1`–`TP9`, `TP16`–`TP18`.

### 2.3 Verified UART Headers & Multimeter DC Measurements
Measured with **`HABOTEST HT9205A-PRO`** (Remote **ON**, black probe on **`J9` USB shell `GND`**):

| Location | Pin Order (bottom-to-top) | Silkscreen Label | Measured DC Voltage | Observed Behavior & Role |
|---|---|---|---:|---|
| **Front `J3`** *(4 plated through-holes, left edge below `J9`)* | Pin 1 | `GND` | `0.00 V` | Ground |
| Front `J3` | Pin 2 | `Rx` | **`3.31 V`** | Idle HIGH; emits 10 bytes at power-on (`115200` in [`logs/j3_rxpin_boot_115200.log`](file:///home/sealion/dev/drone/logs/j3_rxpin_boot_115200.log)), then silent |
| Front `J3` | Pin 3 | `Tx` | `0.00 V` | `0` bytes captured (`logs/j3_boot_115200.log`; note clip slipped once) |
| Front `J3` | Pin 4 | `3V3` | **`3.33 V`** | Regulated `3.3V` rail |
| **Back `RP2`** *(4 circular copper test pads, lower-middle)* | Pin 1 | `GND` | `0.00 V` | Ground |
| Back `RP2` | Pin 2 | `VCC` | **`3.33 V`** | Regulated `3.3V` rail *(unlabeled on silkscreen — verified safe 3.3V)* |
| Back `RP2` | Pin 3 | `RX` | `0.00 V` | Input candidate (`0.00V` idle) |
| Back `RP2` | Pin 4 | `TX` | **`3.13 V`** | **Active periodic `50 Hz` output** (`0.20V` below `3.33V`; captured `0xfe` every `20 ms` at `115200` -> decode exact baud/protocol in Option B2) |

---

## 3. Remote `J7` Daughterboard (`DF-WIFI V3S V1.6`)

* **Board markings (top side):** **`DF-WIFI V3S V1.6`**, **`20230302`**.
* **Archived photos:**
  * Top side: [`photos/j7_v3s_top.jpg`](file:///home/sealion/dev/drone/photos/j7_v3s_top.jpg)
  * Bottom side: [`photos/j7_v3s_bottom.jpg`](file:///home/sealion/dev/drone/photos/j7_v3s_bottom.jpg)

### 3.1 Major Chips & Components (Verified)
* **Main SoC:** **`ALLWINNER TECH V3s`** (`SUN8I 1681`, 128-pin LQFP ARM Cortex-A7 with **64 MiB integrated DDR2 RAM** and `24.000 MHz` crystal). Runs U-Boot + OpenWrt-based Tina Linux.
* **SPI NOR Flash (bottom):** **Zbit `25VQ128ASIG`** (`Z` logo, `MA2244`, wide-body SOIC-8, 128 Mbit = **16 MiB**, `3.3V`; U-Boot detects `zb25vq128a`).
* **Wi-Fi Transceiver (top):** Soldered dual-antenna shielded module with two glued grey coaxial U.FL cables; identified over USB/driver as **Realtek `RTL8822C`** (`0bda:c812`, driver `rtl88x2cu` / `8812cu.ko`, logs `VID=0x94F0, PID=0xD365`, 2T2R `802.11ac`, MAC `34:7d:e4:6e:c0:96`).
* **USB 2.0 Hub (bottom, QFN-32 + `12.000 MHz` crystal):** Verified in `lsusb`/`dmesg` as **`1a40:0101`** (`Terminus Technology 4-port hub`).
* **PMIC (bottom):** QFN-20 3-channel buck converter surrounded by three `2R2` inductors.
* **Mezzanine Connector (bottom):** 2×8 (`16-pin`) male header mating with `J7` on `E05-MB-V1.9`.

### 3.2 Exposed Debug Pads (Verified Safe `3.3V`)
Right edge beside the `V3s` chip (6 gold rectangular pads): **`5V` | `GND` | `RX0` | `TX0` | `SDA` | `SCK`** *(plus 3 unlabeled plated through-holes on the left edge beside `V3s`)*.
* Measured DC voltages (daughterboard plugged into `J7`, Remote ON, relative to `J9` `GND`): **`RX0 = 3.30 V`**, **`TX0 = 3.30 V`**.
* **`TX0`/`RX0` (`V3s UART0`)** runs at **`115200` baud (8N1)** and drops directly to an **unlocked passwordless Linux root shell** (`root@TinaLinux:/#`).

### 3.3 Verified Internal USB Topology (Verified 2026-12-02 via `lsusb` + `dmesg`)
```text
Allwinner V3s USB Controllers
├── usb1 (1c1a000.usb — EHCI USB 2.0 Host)
│   └── 1-1: 1a40:0101 (Internal 4-Port USB 2.0 Hub)
│       ├── Port 1 (usb 1-1.1) ──▶ External SIDE rectangular Micro-AB phone socket (constant 5V VBUS)
│       └── Port 2 (usb 1-1.2) ──▶ 0bda:c812 Realtek RTL8822C Wi-Fi module
├── usb2 (OHCI USB 1.1)
└── usb3 (1c19000.usb — musb-hdrc.1.auto OTG / g_ether usb0)
    └── NOT wired to external side socket; sees constant VBUS_ERROR in b_idle (98, VALID) even when gpio34 = 0
```

---

## 4. Drone Hardware (Verified Observations 2026-12-04 & 2026-12-05)

* **Archived teardown photos (`1536×2048` / `2048×1536` JPEG):**
  * Top view (GPS + 4-in-1 ESC + gimbal): [`photos/top.jpg`](file:///home/sealion/dev/drone/photos/top.jpg), [`photos/top_close.jpg`](file:///home/sealion/dev/drone/photos/top_close.jpg)
  * Bottom view (`LW-2537G` + sensor cover): [`photos/bottom_close.jpg`](file:///home/sealion/dev/drone/photos/bottom_close.jpg), [`photos/bottom_cover_off.jpg`](file:///home/sealion/dev/drone/photos/bottom_cover_off.jpg), [`photos/bottom_under_cover.jpg`](file:///home/sealion/dev/drone/photos/bottom_under_cover.jpg)
* **Verified Boards, Markings & Connectors:**
  * **Top PCB:** Ceramic GPS patch antenna (on 4 black rubber dampers) + compass IC (`IST8310` on I2C1 `0x30`, `J2`) + `PRO-FPC-V1.2` (`XLT 2339`) ribbon + 4-in-1 ESC (`4×6` MOSFETs, 4 ESC MCUs with `5V / PLV / TDO / GND / TCK / TDI` pads) + **`3.3V / SDIO / CLK / GND` SWD header (verified 2026-12-06 as the main Flight Controller's unlocked `Cortex-M4 r0p1` port: `DBGMCU_IDCODE = 0x8f584511`, `512 KB` flash, `144 KB` SRAM, `FLIGHT-DF816-D-v7.8-2023.5.2`)** + `SPI1/CS / MOSI / RX1` + `RX2 / TX2 / GND` + empty 4-pin white JST socket (`0.00 V, 3.40 V, 3.28 V, 0.00 V`). Anchored by 12 tight soldered motor wires (red/yellow/grey).
  * **Bottom Upper PCB (`LW-2537G(DF816G) V2.0`, `20230330`, `TYX-2328`):** Houses Wi-Fi module **`FT1812CU-2G31D1 V1.0`** (2 glued U.FL coax cables), 8-pin SPI flash, wide camera/gimbal micro-coax FPC, and soldered shield/bridge tabs (`1..15`, `1..16`). Runs Ambarella Linux + `Cherokee/1.2.103b221205_`, RTSP `:554/live`, JSON-RPC `:7878`, and `5.18 GHz` narrow-band AP **`Drone-957626`** (BSSID `bc:fd:0c:95:76:26`).
  * **Bottom Lower PCB (`DF816`, `20230...`):** Houses **`AT32F413CBT7`** (`5C1KR-000`, `2328BT`, ARM Cortex-M4) with 4-wire ultrasonic plug (red/black/white/yellow), latched 20-pin gimbal/camera FPC, inter-board ribbon to `LW-2537G`, `GND / CLK / DIO / 3V3` SWD pads, `Ultrasound 5V / GND / TX / RX` pads, and `GND / V33 / SDA_RX / SCL_TX` pads.
* **Verified Multimeter Measurements (`HABOTEST HT9205A-PRO`, `20V DC`):**
  * Top board: `VBAT = 8.38 V`, `+5V = 5.06 V`, `PLV = 5.06 V`, `3.3V = 3.29 V`, `RX2 = 3.29 V`, `TX2 = 3.29 V`; Top SWD header (`3.3V / SDIO / CLK / GND`, 2026-12-06): `3.3V = 3.28 V`, `SDIO = 3.26 V`, `CLK = 0.00 V`, `GND = 0.00 V` (beeps `~0 Ω` to USB-C shell); Drone USB-C shell continuity-beeps to `GND`.
  * Bottom boards: optical-flow/ultrasound `3V3 = 3.31 V`, `Ultrasound 5V = 4.69 V`; **`LW-2537G`** (`2026-12-06` recheck: earlier `0.54 V` was a probe miss) **`5V` = `4.69 V`** (beeps `1.2 Ω` to `Ultrasound 5V`), **`0` resistor = `5.03 V`**, **`UT` = `3.27 V`**, **`2R2` = `3.37 V`** (`8.31 kΩ` to `GND`), **middle grey inductor = `1.53 V`** (`7.69 kΩ` to `GND`), **bottom grey inductor = `0.93–0.98 V`** (`0.22 kΩ` to `GND`). All accessible top and bottom power rails are healthy; fault is isolated to the hidden inner FC/barometer layer.
* **Observed Fault State (Verified 2026-12-04 & 2026-12-05, Out-of-the-Box):**
  * All reachable connectors and FPCs on the top board, `LW-2537G`, and `DF816` (`AT32F413CBT7`) are cleanly seated.
  * Flight controller (`ArduPilot`, `sysid=7`, `ap=3`, `type=2`, `SYSID_SW_MREV=120`, `SYSID_PARAM_VE=23042808.0`, `508/559` params read) emits `HEARTBEAT` (`base_mode=0x51`, `sys_status=4`) and **`STATUSTEXT (CRITICAL): "Barometer not healthy"`** (`~2 Hz`) despite `SR0_* = 2.0`, `GND_ABS_PRESS = 101856.77`, `COMPASS_DEV_ID = 405513`. Notably, **`ATC_RAT_YAW_D = nan`** (`0xFFFFFFFF` unwritten flash bytes) and **`INS_ACCSCAL_* = 0.0` / `COMPASS_OFS_* = 0.0`**, alongside custom flags (`DRONE_FLY = 0.0`, `DRONE_ACTN = 1.0`, `STOP_FLY = 0.0`). Emits zero `SYS_STATUS`, `RAW_IMU`, `SCALED_PRESSURE`, or `ATTITUDE` packets.
  * At power-on: **only battery capacity LEDs illuminate** — zero motor startup beeps, zero gimbal startup movement/stiffening, zero under-arm LEDs. Inner FC/barometer PCB is sandwiched behind the soldered motor wires and soldered bottom shield tabs.
