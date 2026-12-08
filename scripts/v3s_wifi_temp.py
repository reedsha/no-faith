#!/usr/bin/env python3
"""Bootstrap temporary RAM-only home Wi-Fi and key-only SSH on the V3s board."""

import argparse
from datetime import datetime
import hashlib
import ipaddress
import os
from pathlib import Path
import re
import socket
import subprocess
import sys
import time

import serial


DEFAULT_LOG_PATH = Path("/home/sealion/dev/drone/logs/v3s_wifi_temp.log")
DEFAULT_PSK_FILE = Path("/tmp/v3s_wifi_psk")
DEFAULT_PUBKEY_PATH = Path("/tmp/v3s_session_rsa.pub")
_PSK_HEX_RE = re.compile(r"psk=[0-9a-fA-F]{16,}")


class SafeLogSink:
    """Write serial logs to disk (and optional stdout) while redacting secrets."""

    def __init__(
        self,
        log_file,
        secrets: list[str],
        to_stdout: bool = True,
    ) -> None:
        self._log_file = log_file
        self._secrets = sorted((s for s in secrets if s), key=len, reverse=True)
        self._tail_keep = max((len(s) for s in self._secrets), default=0)
        self._to_stdout = to_stdout
        self._buf = ""

    def _redact(self, text: str) -> str:
        text = _PSK_HEX_RE.sub("psk=<REDACTED_PSK>", text)
        for secret in self._secrets:
            text = text.replace(secret, "<REDACTED_PSK>")
        return text

    def write_meta(self, text: str, force_stdout: bool = False) -> None:
        """Write trusted status/header text immediately."""
        clean = self._redact(text)
        if self._to_stdout or force_stdout:
            print(clean, end="", flush=True)
        self._log_file.write(clean)
        self._log_file.flush()

    def feed(self, text: str) -> None:
        """Buffer serial stream across chunk boundaries before redacting and flushing."""
        self._buf += text
        self._buf = self._redact(self._buf)
        if self._tail_keep == 0:
            emit_now = self._buf
            self._buf = ""
        elif len(self._buf) > self._tail_keep:
            cut = len(self._buf) - self._tail_keep
            emit_now = self._buf[:cut]
            self._buf = self._buf[cut:]
        else:
            emit_now = ""
        if emit_now:
            if self._to_stdout:
                print(emit_now, end="", flush=True)
            self._log_file.write(emit_now)
            self._log_file.flush()

    def flush(self) -> None:
        """Flush any remaining buffered serial output."""
        if not self._buf:
            return
        clean = self._redact(self._buf)
        self._buf = ""
        if self._to_stdout:
            print(clean, end="", flush=True)
        self._log_file.write(clean)
        self._log_file.flush()


def format_text(data: bytes) -> str:
    """Format serial bytes as readable text, dropping CR and escaping control bytes."""
    out: list[str] = []
    for byte_val in data:
        if byte_val == 13:
            continue
        if byte_val in (9, 10) or 32 <= byte_val <= 126:
            out.append(chr(byte_val))
        else:
            out.append(f"<0x{byte_val:02x}>")
    return "".join(out)


def has_prompt(text: str) -> bool:
    """Check whether output ends near the TinaLinux root shell prompt."""
    return "root@TinaLinux:" in text


def format_wpa_ssid(ssid: str) -> str:
    """Format SSID for wpa_supplicant.conf, falling back to hex when needed."""
    if ssid and all(
        32 <= ord(ch) <= 126 and ch not in ('"', "\\", "\n", "\r")
        for ch in ssid
    ):
        return f'"{ssid}"'
    return ssid.encode("utf-8").hex()


def read_psk(psk_file: Path, keep_psk_file: bool) -> str:
    """Load Wi-Fi passphrase from psk_file (deleting it by default) or V3S_WIFI_PSK."""
    if psk_file.exists():
        try:
            psk = psk_file.read_text(encoding="utf-8").strip("\r\n")
        finally:
            if not keep_psk_file:
                psk_file.unlink(missing_ok=True)
        if not psk:
            raise ValueError(f"Wi-Fi password file {psk_file} is empty.")
        return psk

    env_psk = os.environ.get("V3S_WIFI_PSK", "").strip("\r\n")
    if env_psk:
        return env_psk

    raise ValueError(
        f"No Wi-Fi password found ({psk_file} absent and V3S_WIFI_PSK unset). "
        "Pass --open for an open network, create --psk-file, or set V3S_WIFI_PSK."
    )


def build_go_wifi_script(
    ssid: str,
    psk_hex: str | None,
    static_ip: str,
    netmask: str,
    pubkey_line: str,
) -> tuple[str, str]:
    """Construct the strictly in-RAM /tmp/go_wifi.sh payload and its MD5 hex digest."""
    ssid_spec = format_wpa_ssid(ssid)
    if psk_hex is None:
        auth_block = "key_mgmt=NONE"
    else:
        auth_block = f"key_mgmt=WPA-PSK\npsk={psk_hex}"

    for marker in ("WIFIEOF", "KEYEOF", "WPAEOF"):
        if marker in pubkey_line or marker in ssid_spec:
            raise ValueError(f"Unsupported marker {marker!r} in input values.")

    script = (
        "#!/bin/sh\n"
        "set -x\n"
        "killall dnsmasq 2>/dev/null\n"
        "killall wpa_supplicant 2>/dev/null\n"
        "killall hostapd 2>/dev/null\n"
        "sleep 1\n"
        "mkdir -p /tmp/db /tmp/root_home/.ssh\n"
        "cp /etc/dropbear/* /tmp/db/ 2>/dev/null\n"
        "cp -a /root/. /tmp/root_home/ 2>/dev/null\n"
        "cat <<'KEYEOF' > /tmp/db/authorized_keys\n"
        f"{pubkey_line}\n"
        "KEYEOF\n"
        "cp /tmp/db/authorized_keys /tmp/root_home/.ssh/authorized_keys\n"
        "chmod 700 /tmp/db /tmp/root_home /tmp/root_home/.ssh\n"
        "chmod 600 /tmp/db/authorized_keys /tmp/root_home/.ssh/authorized_keys\n"
        "mount -o bind /tmp/db /etc/dropbear\n"
        "mount -o bind /tmp/root_home /root\n"
        "killall dropbear 2>/dev/null\n"
        "sleep 1\n"
        "/usr/sbin/dropbear -s -g -P /tmp/dropbear.pid\n"
        "ifconfig wlan0 down 2>/dev/null\n"
        "brctl delif br0 wlan0 2>/dev/null\n"
        "sleep 1\n"
        "echo 0 > /sys/module/8812cu/parameters/rtw_nb_config\n"
        "echo -n 1-1.2:1.0 > /sys/bus/usb/drivers/rtl88x2cu/unbind\n"
        "sleep 1\n"
        "echo -n 1-1.2:1.0 > /sys/bus/usb/drivers/rtl88x2cu/bind\n"
        "i=0\n"
        "while [ $i -lt 10 ]; do\n"
        "  grep -q wlan0 /proc/net/dev && break\n"
        "  sleep 1\n"
        "  i=$((i+1))\n"
        "done\n"
        "brctl delif br0 wlan0 2>/dev/null\n"
        f"ifconfig wlan0 {static_ip} netmask {netmask} up\n"
        "cat <<'WPAEOF' > /tmp/home_wpa.conf\n"
        "ctrl_interface=/var/run/wpa_supplicant\n"
        "network={\n"
        "scan_ssid=1\n"
        f"ssid={ssid_spec}\n"
        f"{auth_block}\n"
        "}\n"
        "WPAEOF\n"
        "chmod 600 /tmp/home_wpa.conf\n"
        "/usr/sbin/wpa_supplicant -B -Dnl80211 -iwlan0 -c/tmp/home_wpa.conf\n"
        "i=0\n"
        "while [ $i -lt 20 ]; do\n"
        '  wpa_cli -i wlan0 status | grep -q "wpa_state=COMPLETED" && break\n'
        "  sleep 1\n"
        "  i=$((i+1))\n"
        "done\n"
        "wpa_cli -i wlan0 status\n"
        "wpa_cli -i wlan0 scan_results | head -n 20\n"
        "ifconfig wlan0\n"
        'mount | grep -E "dropbear|/root"\n'
        'ps | grep -E "dropbear|wpa_supplicant|dnsmasq"\n'
        "echo GO_WIFI_DONE\n"
    )
    script_bytes = script.encode("ascii")
    md5_hex = hashlib.md5(script_bytes).hexdigest()
    return script, md5_hex


def write_paced(
    ser: serial.Serial,
    text: str,
    sink: SafeLogSink,
    byte_delay: float = 0.003,
    line_delay: float = 0.025,
    countdown: bool = False,
    label: str = "Uploading",
    log_echo: bool = True,
) -> str:
    """Send text byte-by-byte with extra pause after newlines to protect UART RX FIFO."""
    raw = text.encode("ascii")
    total_bytes = len(raw)
    total_lines = raw.count(10)
    sent_bytes = 0
    sent_lines = 0
    last_tick = -1
    drained: list[str] = []

    for byte_val in raw:
        ser.write(bytes([byte_val]))
        ser.flush()
        time.sleep(byte_delay)
        sent_bytes += 1
        if byte_val == 10:
            sent_lines += 1
            time.sleep(line_delay)
            if ser.in_waiting:
                chunk_text = format_text(ser.read(ser.in_waiting))
                if log_echo:
                    sink.feed(chunk_text)
                drained.append(chunk_text)
            if countdown and total_bytes > 80:
                rem_secs = (
                    (total_bytes - sent_bytes) * byte_delay
                    + (total_lines - sent_lines) * line_delay
                )
                rem_int = max(0, int(round(rem_secs)))
                if rem_int != last_tick:
                    print(f">>> {label}... ~{rem_int}s left", flush=True)
                    last_tick = rem_int

    return "".join(drained)


def wait_for_prompt(
    ser: serial.Serial,
    sink: SafeLogSink,
    timeout: float,
    countdown: bool = False,
) -> bool:
    """Ping shell with newlines until TinaLinux prompt appears."""
    wait_start = time.monotonic()
    wait_buf = ""
    last_ping = 0.0
    last_tick = -1
    saw_signal = False

    while (time.monotonic() - wait_start) < timeout:
        now = time.monotonic()
        if countdown:
            remaining = max(0, int(round(timeout - (now - wait_start))))
            if remaining != last_tick:
                print(
                    f">>> Waiting for contact on TX0 & RX0... {remaining}s left",
                    flush=True,
                )
                last_tick = remaining

        if (now - last_ping) >= 0.5:
            ser.write(b"\n")
            ser.flush()
            last_ping = now

        chunk = ser.read(4096)
        if chunk:
            if countdown and not saw_signal:
                print(">>> Signal detected! Hold steady...", flush=True)
                saw_signal = True
            text = format_text(chunk)
            sink.feed(text)
            wait_buf = (wait_buf + text)[-512:]
            if "TinaLinux" in wait_buf or "/#" in wait_buf:
                time.sleep(0.2)
                trailing = ser.read(4096)
                if trailing:
                    sink.feed(format_text(trailing))
                return True
    return False


def read_until_prompt(
    ser: serial.Serial,
    sink: SafeLogSink,
    timeout: float,
    require_token: str | None = None,
    initial_buf: str = "",
    log_echo: bool = True,
) -> tuple[bool, str]:
    """Read serial output until the shell prompt returns (and optional token seen)."""
    buf = initial_buf
    if has_prompt(buf[-128:]) and (require_token is None or require_token in buf):
        return True, buf

    start = time.monotonic()
    while (time.monotonic() - start) < timeout:
        chunk = ser.read(4096)
        if not chunk:
            continue
        text = format_text(chunk)
        if log_echo:
            sink.feed(text)
        buf += text
        if has_prompt(buf[-128:]) and (require_token is None or require_token in buf):
            return True, buf
    return False, buf


def upload_and_verify(
    ser: serial.Serial,
    script: str,
    expected_md5: str,
    sink: SafeLogSink,
    countdown: bool,
) -> bool:
    """Write /tmp/go_wifi.sh over serial and verify its MD5 matches expected_md5."""
    payload = f"cat <<'WIFIEOF' > /tmp/go_wifi.sh\n{script}WIFIEOF\n"
    for attempt in (1, 2):
        if attempt > 1:
            sink.write_meta(
                "\n# MD5 mismatch or timeout on attempt 1; resetting shell and retrying...\n",
                force_stdout=True,
            )
            ser.write(b"\x03\n")
            ser.flush()
            time.sleep(0.3)
            wait_for_prompt(ser, sink, timeout=5.0, countdown=False)

        if countdown:
            est = len(payload) * 0.003 + payload.count("\n") * 0.025 + 1.0
            print(
                f">>> CONNECTED! HOLD BOTH WIRES STEADY! (~{est:.0f}s left)",
                flush=True,
            )
        sink.write_meta(
            f"\n# >>> Uploading /tmp/go_wifi.sh (attempt {attempt}, md5={expected_md5}, upload echo omitted)\n"
        )
        drained = write_paced(
            ser,
            payload,
            sink,
            countdown=countdown,
            label="Uploading /tmp/go_wifi.sh",
            log_echo=False,
        )
        prompt_ok, _ = read_until_prompt(
            ser,
            sink,
            timeout=4.0,
            initial_buf=drained,
            log_echo=False,
        )
        if not prompt_ok:
            continue

        sink.write_meta("\n# >>> md5sum /tmp/go_wifi.sh\n")
        md5_drained = write_paced(ser, "md5sum /tmp/go_wifi.sh\n", sink, countdown=False)
        md5_ok, md5_out = read_until_prompt(
            ser, sink, timeout=4.0, initial_buf=md5_drained
        )
        if md5_ok and expected_md5 in md5_out:
            return True
    return False


def poll_ssh_ready(static_ip: str, wait_net: float, sink: SafeLogSink) -> bool:
    """Poll until TCP port 22 on static_ip accepts connections (plus diagnostic ping)."""
    sink.write_meta(
        f"\n# Polling {static_ip}:22 for up to {wait_net:.0f}s...\n",
        force_stdout=True,
    )
    start = time.monotonic()
    last_status = ""
    while (time.monotonic() - start) < wait_net:
        cycle_start = time.monotonic()
        elapsed = int(cycle_start - start)
        try:
            with socket.create_connection((static_ip, 22), timeout=1.0):
                ping_res = subprocess.run(
                    ["ping", "-c", "1", "-W", "1", static_ip],
                    capture_output=True,
                    text=True,
                    check=False,
                )
                sink.write_meta(
                    f"\n# TCP {static_ip}:22 OPEN at +{elapsed}s (ping rc={ping_res.returncode})\n"
                )
                print(
                    f">>> SUCCESS! Remote SSH is reachable at {static_ip}:22!",
                    flush=True,
                )
                return True
        except ConnectionRefusedError:
            msg = f">>> +{elapsed}s: {static_ip} reachable, waiting for SSH daemon..."
            if msg != last_status:
                print(msg, flush=True)
                last_status = msg
        except OSError:
            if elapsed % 5 == 0:
                msg = f">>> Waiting for {static_ip}:22... ({elapsed}s/{wait_net:.0f}s)"
                if msg != last_status:
                    print(msg, flush=True)
                    last_status = msg
        rem_sleep = 1.0 - (time.monotonic() - cycle_start)
        if rem_sleep > 0:
            time.sleep(rem_sleep)

    ping_diag = subprocess.run(
        ["ping", "-c", "1", "-W", "1", static_ip],
        capture_output=True,
        text=True,
        check=False,
    )
    sink.write_meta(
        f"\n# Timed out waiting for {static_ip}:22 (final ping rc={ping_diag.returncode}).\n",
        force_stdout=True,
    )
    return False


def run_bootstrap(args: argparse.Namespace) -> int:
    """Connect over UART, upload/verify /tmp/go_wifi.sh, launch it, and poll SSH."""
    ipaddress.IPv4Address(args.static_ip)
    ipaddress.IPv4Address(args.netmask)

    if not args.pubkey.exists():
        print(f"Public key not found: {args.pubkey}", file=sys.stderr)
        return 1
    pubkey_line = args.pubkey.read_text(encoding="utf-8").strip()
    if not pubkey_line or "\n" in pubkey_line:
        print(f"Invalid single-line SSH public key in {args.pubkey}", file=sys.stderr)
        return 1

    if args.open:
        psk_plain = None
        psk_hex = None
        secrets: list[str] = []
    else:
        try:
            psk_plain = read_psk(args.psk_file, args.keep_psk_file)
        except ValueError as exc:
            print(f"Error: {exc}", file=sys.stderr)
            return 1
        psk_hex = hashlib.pbkdf2_hmac(
            "sha1",
            psk_plain.encode("utf-8"),
            args.ssid.encode("utf-8"),
            4096,
            32,
        ).hex()
        secrets = [psk_hex, psk_plain]

    script, expected_md5 = build_go_wifi_script(
        ssid=args.ssid,
        psk_hex=psk_hex,
        static_ip=args.static_ip,
        netmask=args.netmask,
        pubkey_line=pubkey_line,
    )

    args.log.parent.mkdir(parents=True, exist_ok=True)
    header = (
        f"# Temporary RAM-only V3s home Wi-Fi bootstrap\n"
        f"# Started: {datetime.now().isoformat(timespec='seconds')}\n"
        f"# Port: {args.port} | Baud: {args.baud} | SSID: {args.ssid} | IP: {args.static_ip}\n"
        f"# Expected script MD5: {expected_md5}\n"
    )

    try:
        ser = serial.Serial(
            port=args.port,
            baudrate=args.baud,
            timeout=0.1,
            rtscts=False,
            dsrdtr=False,
        )
    except serial.SerialException as exc:
        print(f"Error opening {args.port}: {exc}", file=sys.stderr)
        return 1

    with args.log.open("w", encoding="utf-8") as log_file:
        sink = SafeLogSink(log_file, secrets=secrets, to_stdout=not args.countdown)
        sink.write_meta(header)
        sink.write_meta("# Waiting for TinaLinux shell prompt...\n")

        launched = False
        try:
            with ser:
                ser.reset_input_buffer()
                if not wait_for_prompt(ser, sink, args.timeout, args.countdown):
                    sink.flush()
                    sink.write_meta(
                        "\n# Timed out waiting for TinaLinux shell prompt.\n",
                        force_stdout=True,
                    )
                    return 1

                if not upload_and_verify(
                    ser, script, expected_md5, sink, args.countdown
                ):
                    sink.flush()
                    sink.write_meta(
                        "\n# Aborted: /tmp/go_wifi.sh MD5 verification failed twice.\n",
                        force_stdout=True,
                    )
                    return 1

                sink.write_meta(
                    "\n# >>> sh /tmp/go_wifi.sh </dev/null >/tmp/go_wifi.log 2>&1 & echo WIFI_BG_STARTED\n"
                )
                bg_drained = write_paced(
                    ser,
                    "sh /tmp/go_wifi.sh </dev/null >/tmp/go_wifi.log 2>&1 & echo WIFI_BG_STARTED\n",
                    sink,
                    countdown=False,
                )
                bg_ok, bg_out = read_until_prompt(
                    ser,
                    sink,
                    timeout=3.0,
                    require_token="WIFI_BG_STARTED",
                    initial_buf=bg_drained,
                )
                if not bg_ok or "WIFI_BG_STARTED" not in bg_out:
                    sink.flush()
                    sink.write_meta(
                        "\n# Warning: did not confirm WIFI_BG_STARTED before timeout.\n",
                        force_stdout=True,
                    )
                    return 1

                launched = True
                sink.flush()
                print(
                    "================================================\n"
                    ">>> SCRIPT VERIFIED & LAUNCHED! YOU CAN LIFT BOTH WIRES NOW! <<<\n"
                    "================================================",
                    flush=True,
                )
                sink.write_meta(
                    f"\n# Background Wi-Fi setup started. Log saved to: {args.log}\n"
                )
        except KeyboardInterrupt:
            sink.flush()
            sink.write_meta("\n# Stopped by user (Ctrl-C).\n", force_stdout=True)
            return 1

        if launched:
            if poll_ssh_ready(args.static_ip, args.wait_net, sink):
                return 0
            print(
                f"Timed out after {args.wait_net:.0f}s waiting for {args.static_ip}:22. "
                "Next step: inspect /tmp/go_wifi.log over TX0/RX0 to see why Wi-Fi did not associate.",
                flush=True,
            )
            return 2

    return 1


def parse_args() -> argparse.Namespace:
    """Parse CLI options for temporary V3s home Wi-Fi bootstrap."""
    parser = argparse.ArgumentParser(
        description="Temporarily connect TinaLinux V3s (RAM-only) to home Wi-Fi with SSH key auth."
    )
    parser.add_argument(
        "--port",
        default="/dev/ttyUSB0",
        help="Serial device path (default: /dev/ttyUSB0)",
    )
    parser.add_argument(
        "--baud",
        type=int,
        default=115200,
        help="Baud rate (default: 115200)",
    )
    parser.add_argument(
        "--timeout",
        type=float,
        default=60.0,
        help="Max seconds to wait for TinaLinux prompt (default: 60.0)",
    )
    parser.add_argument(
        "--ssid",
        required=True,
        help="Target home Wi-Fi SSID",
    )
    parser.add_argument(
        "--psk-file",
        type=Path,
        default=DEFAULT_PSK_FILE,
        help=f"File holding Wi-Fi password, deleted after reading (default: {DEFAULT_PSK_FILE})",
    )
    parser.add_argument(
        "--keep-psk-file",
        action="store_true",
        help="Do not delete --psk-file after reading",
    )
    parser.add_argument(
        "--open",
        action="store_true",
        help="Connect to an open Wi-Fi network (no PSK)",
    )
    parser.add_argument(
        "--static-ip",
        default="192.168.1.249",
        help="Static IPv4 address on home LAN (default: 192.168.1.249)",
    )
    parser.add_argument(
        "--netmask",
        default="255.255.255.0",
        help="IPv4 subnet mask (default: 255.255.255.0)",
    )
    parser.add_argument(
        "--pubkey",
        type=Path,
        default=DEFAULT_PUBKEY_PATH,
        help=f"SSH public key path (default: {DEFAULT_PUBKEY_PATH})",
    )
    parser.add_argument(
        "--wait-net",
        type=float,
        default=35.0,
        help="Seconds to poll TCP port 22 after launching script (default: 35.0)",
    )
    parser.add_argument(
        "--countdown",
        action="store_true",
        help="Print live remaining seconds on stdout while saving serial logs to --log",
    )
    parser.add_argument(
        "--log",
        type=Path,
        default=DEFAULT_LOG_PATH,
        help=f"Output log path (default: {DEFAULT_LOG_PATH})",
    )
    return parser.parse_args()


def main() -> int:
    """Entry point."""
    args = parse_args()
    return run_bootstrap(args)


if __name__ == "__main__":
    raise SystemExit(main())
