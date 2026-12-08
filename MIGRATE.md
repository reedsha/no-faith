# Host Migration Guide (`vivodeb` -> New Machine)

> **Purpose:** Complete recipe to recreate the exact `vivodeb` development and hardware-hacking workbench on a new Debian/Linux machine after cloning `reedsha/no-faith`.

---

## 1. Source Host Snapshot (`vivodeb`)

* **OS:** Debian GNU/Linux 13 (`trixie`, `13.8`), `x86_64`
* **Workspace Path:** `/home/sealion/dev/drone`
* **Shell User:** `sealion` (member of `sudo`, `dialout`, `plugdev`)
* **GitHub Remote:** `https://github.com/reedsha/no-faith.git` (Private)

---

## 2. Clone & Authenticate

```bash
sudo apt-get update && sudo apt-get install -y git gh
gh auth login
mkdir -p ~/dev
git clone https://github.com/reedsha/no-faith.git ~/dev/drone
cd ~/dev/drone
```

If using a different username/path than `/home/sealion/dev/drone`, either create a symlink or update the hardcoded `/home/sealion/dev/drone` defaults in:
* `scripts/uart_listen.py`
* `scripts/v3s_probe.py`
* `scripts/v3s_wifi_temp.py`
* `downloads/kbuild/upload_r8152.py`

---

## 3. Install System Packages

Install the verified `vivodeb` toolchain (Debian 13 `trixie` / Ubuntu equivalent):

```bash
sudo apt-get update && sudo apt-get install -y \
  python3 python3-serial \
  sigrok-cli \
  ffmpeg \
  openocd gdb-multiarch \
  build-essential gcc-arm-linux-gnueabihf bc flex bison libssl-dev \
  git gh curl wget ripgrep usbutils \
  iproute2 iputils-ping openssh-client wireless-tools wpasupplicant iw \
  netcat-traditional inetutils-telnet tmux lsof
```

Optional Phase 2 tools (not yet installed on `vivodeb`, only needed for SPI flash / interactive serial):

```bash
sudo apt-get install -y flashrom binwalk minicom
```

---

## 4. User Groups & USB (`udev`) Permissions

Add your user to `dialout` (FT232RL `/dev/ttyUSB*`) and `plugdev` (Logic Analyzer `0925:3881`, ST-Link V2 `0483:3748`):

```bash
sudo usermod -aG dialout,plugdev "$USER"
```

Log out and back in for groups to apply (or prefix commands with `sg dialout -c "..."` / `sg plugdev -c "..."` in existing shells).

`sigrok-cli` and `openocd` automatically install:
* `/lib/udev/rules.d/60-libsigrok.rules`
* `/lib/udev/rules.d/61-libsigrok-plugdev.rules`
* `/lib/udev/rules.d/61-libsigrok-uaccess.rules`
* `/lib/udev/rules.d/60-openocd.rules`

(`/etc/udev/rules.d/` was empty on `vivodeb`.)

### Logic Analyzer Firmware (`fx2lafw`)

The `fx2lafw` firmware is already tracked inside the repo at `downloads/sigrok-firmware/pkg/usr/share/sigrok-firmware/`. Run `sigrok-cli` with:

```bash
XDG_DATA_HOME="$PWD/downloads/sigrok-firmware/pkg/usr/share" sg plugdev -c "sigrok-cli --scan"
```

---

## 5. Restore Vanilla Linux `4.14.212` Kernel Tree (Only If Rebuilding V3s `.ko` Modules)

The prebuilt V3s module (`downloads/kbuild/cdc_mod/r8153_cdc.ko`) and saved kernel config (`downloads/kbuild/linux-4.14.212.config`) are already tracked in Git. Only run this if you need to compile new kernel modules for the Remote's V3s (`Linux 4.14.212`):

```bash
cd downloads/kbuild
wget https://cdn.kernel.org/pub/linux/kernel/v4.x/linux-4.14.212.tar.xz
echo "0e1bc32c4842c3bbee3a15454408f528acd4d3c5e83312b93008d5ee2e9a0c79  linux-4.14.212.tar.xz" | sha256sum -c -
tar -xf linux-4.14.212.tar.xz
cp linux-4.14.212.config linux-4.14.212/.config
make -C linux-4.14.212 ARCH=arm CROSS_COMPILE=arm-linux-gnueabihf- olddefconfig modules_prepare
```

---

## 6. Host IP & Network Notes

* **Router LAN dev mode (`remote/watch.sh`):** `HOST_IP` is currently set to `192.168.1.172` (for `tty_bridge` and UDP `50000` relay when the Remote's RTL8153 is plugged into a home router). Update `HOST_IP` in `remote/watch.sh` if the new machine has a different LAN IP and you use router-bridged dev mode.
* **Direct point-to-point mode:** Uses `172.50.10.254` DHCP on the Remote and needs no host IP configuration.
* **Safety rule:** Never switch a single-NIC machine's primary Wi-Fi onto `Drone-957626` if SSH/AI access relies on it.

---

## 7. Post-Migration Verification Checklist

Run these from the repo root on the new machine to confirm everything matches `vivodeb`:

```bash
# 1. Python test suite (expect 34/34 OK)
python3 -m unittest discover -s tests -v

# 2. Cross-compile & host-compile Remote binaries
make -C remote && make -C remote host

# 3. Verify hardware tools are installed
python3 -c "import serial; print('pyserial', serial.__version__)"
ffmpeg -version | head -n 1
openocd --version 2>&1 | head -n 1
gdb-multiarch --version | head -n 1
arm-linux-gnueabihf-gcc --version | head -n 1
XDG_DATA_HOME="$PWD/downloads/sigrok-firmware/pkg/usr/share" sigrok-cli --version | head -n 2
```
