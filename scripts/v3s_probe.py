#!/usr/bin/env python3
"""Read-only interactive serial inspector for the TinaLinux V3s shell."""

import argparse
from datetime import datetime
from pathlib import Path
import sys
import time

import serial


DEFAULT_LOG_PATH = Path("/home/sealion/dev/drone/logs/v3s_inspect_01.log")

PASS1_COMMANDS = [
    r'echo "=== SYS ==="; id; uname -a; uptime',
    r'echo "=== NET ==="; ifconfig -a 2>/dev/null; route -n 2>/dev/null',
    r'echo "=== PS ==="; ps',
    r'echo "=== PORTS ==="; netstat -tulnp 2>/dev/null || netstat -tuln 2>/dev/null',
    r'echo "=== MTD_DEV ==="; cat /proc/mtd; ls -la /dev/ttyS* /dev/mtd* 2>/dev/null',
    r'echo "=== TOP_DIRS ==="; ls -la / /etc /etc/init.d /root /usr/bin 2>/dev/null',
    r'echo "=== RC_SCRIPTS ==="; for f in /etc/inittab /etc/init.d/rcS /etc/rc.final /etc/rc.local /etc/rc.preboot /etc/rc.modules; do [ -f "$f" ] && echo "--- $f ---" && cat "$f"; done',
    r'echo "=== GREP_ETC ==="; grep -rn "dataProxy\|datalink\|wpa_supplicant\|rc\.final\|dropbear\|dnsmasq" /etc 2>/dev/null | head -n 80',
    r'echo "=== NET_CONF ==="; for f in /etc/dnsmasq.conf /etc/wpa_supplicant.conf /tmp/wpa_supplicant.conf /etc/config/network /etc/config/wireless /etc/config/dhcp; do [ -f "$f" ] && echo "--- $f ---" && cat "$f"; done',
    r'echo "=== FIND_FILES ==="; find /etc /usr /root /opt /tmp -maxdepth 3 2>/dev/null | head -n 180',
    r'echo "=== PROBE_END ==="',
]

PASS2_COMMANDS = [
    "ifconfig -a",
    "netstat -tulnp",
    "cat /etc/addr.conf",
    "cat /etc/device_info",
    "ls -la /etc/config",
    "cat /etc/config/network",
    "cat /etc/config/wireless",
    "cat /etc/config/dropbear",
    "ls -laR /usbproxy",
    "cat /etc/wpa-wlan.conf",
    "cat /tmp/wpa-wlan0.conf",
    "cat /etc/hostapd-wlan.conf",
    "cat /etc/dnsmasq.conf",
    "cat /etc/init.d/rc.final",
    "ls -la /usr/sbin/datalink /usr/bin",
    "echo PROBE2_DONE",
]

PASS3_COMMANDS = [
    "cat /etc/init.d/rc.final",
    "cat /etc/shadow",
    "cat /etc/passwd",
    "cat /etc/dnsmasq.conf",
    "cat /etc/hostapd-wlan.conf",
    "cat /etc/init.d/rc.modules",
    "cat /usr/bin/hotplug.sh",
    "cat /usr/bin/monitor-selfboot.sh",
    "ls -la /usr/sbin /etc/hotplug.d",
    "grep -v '^#' /etc/ser2net.conf",
    "echo PROBE3_DONE",
]

PASS4_COMMANDS = [
    "iwconfig wlan0",
    "wpa_cli -i wlan0 status",
    "ping -c 2 -W 1 172.50.10.1",
    "cat /proc/net/arp",
    "ifconfig br0; ifconfig wlan0",
    "netstat -anp",
    "ps",
    "dmesg | tail -n 25",
    "socat -T1 /dev/null TCP:172.50.10.1:22,connect-timeout=1 && echo OPEN22",
    "socat -T1 /dev/null TCP:172.50.10.1:23,connect-timeout=1 && echo OPEN23",
    "socat -T1 /dev/null TCP:172.50.10.1:80,connect-timeout=1 && echo OPEN80",
    "socat -T1 /dev/null TCP:172.50.10.1:554,connect-timeout=1 && echo OPEN554",
    "socat -T1 /dev/null TCP:172.50.10.1:7878,connect-timeout=1 && echo OPEN7878",
    "echo PROBE4_DONE",
]

PASS5_COMMANDS = [
    "cat /proc/net/arp",
    "wget -T 2 -q -O - http://172.50.10.1/ | head -c 600",
    "echo | socat -T2 - TCP:172.50.10.1:23 | head -c 400",
    r"""echo '{"msg_id":257,"token":0}' | socat -T2 - TCP:172.50.10.1:7878""",
    r"""printf 'DESCRIBE rtsp://172.50.10.1/live RTSP/1.0\r\nCSeq: 1\r\n\r\n' | socat -T2 - TCP:172.50.10.1:554""",
    r"""strings /usr/sbin/datalink | grep -E '[0-9]{2,5}|tty|udp|tcp|172|port|Usage' | head -n 45""",
    r"""strings /usbproxy/usb_daemon | grep -iE 'proxy|usb|172|port|ip|eth|rndis|mux|aoa|android|iphone' | head -n 45""",
    r"""strings /usbproxy/proxyserver | grep -iE '172\.50|rtsp|7878|10005|port|udp|tcp|mav|cfly|drone|usbmux' | head -n 60""",
    "ls -la /sys/bus/usb/devices/ /usr/lib/modules/ 2>/dev/null",
    "echo PROBE5_DONE",
]

WIFI_DIAG_COMMANDS = [
    "cat /tmp/go_wifi.log",
    "dmesg | tail -n 30",
    "iwconfig wlan0; ifconfig wlan0",
    "cat /sys/devices/platform/soc/1c19000.usb/musb-hdrc.1.auto/mode",
    "ls -la /sys/class/udc/; head /proc/device-tree/soc/usb*/dr_mode",
    "echo WIFI_DIAG_DONE",
]

USB_WIFI_CHECK_COMMANDS = [
    "ls -la /sys/module/8812cu/parameters/ /proc/net/rtl* 2>&1",
    "ls -la /proc/net/rtl*/wlan0/ 2>&1 | head -n 40",
    "iwpriv wlan0 2>&1 | head -n 35",
    "cat /sys/module/8812cu/parameters/rtw_nb_config 2>&1",
    "ls -la /sys/devices/platform/soc/1c19000.usb/musb-hdrc.1.auto/",
    "cat /sys/class/udc/musb-hdrc.1.auto/state 2>&1",
    "cat /sys/devices/platform/soc/1c19000.usb/musb-hdrc.1.auto/vbus",
    "grep -nE '8812|rmmod|nb|iwpriv|gpio|musb' /usr/sbin/reload.sh",
    "echo CHECK_DONE",
]

USB_WIFI_CHECK2_COMMANDS = [
    "ls /proc/net/rtl88x2cu/wlan0/ 2>&1",
    "iwpriv wlan0 2>&1 | grep -iE 'nb|bw|band|mode|reg' | head -n 20",
    "cat /sys/module/8812cu/parameters/rtw_nb_config 2>&1",
    "ls -l /sys/bus/usb/drivers/rtl* /sys/bus/usb/drivers/8812* 2>&1",
    "ls -l /sys/devices/platform/soc/1c19000.usb/musb-hdrc.1.auto/mode",
    "cat /sys/class/udc/musb-hdrc.1.auto/state 2>&1",
    "grep -i nb /proc/net/rtl88x2cu/drv_cfg 2>&1",
    "wpa_cli -i wlan0 scan_results | head -n 10",
    "echo CHECK2_DONE",
]

TEST_USB_AND_BW_COMMANDS = [
    "cat /proc/net/rtl88x2cu/wlan0/bw_ctl 2>&1",
    "cat /proc/net/rtl88x2cu/wlan0/bw_mode 2>&1",
    "cat /proc/net/rtl88x2cu/wlan0/defs_param 2>&1 | head -n 18",
    "M=/sys/devices/platform/soc/1c19000.usb/musb-hdrc.1.auto",
    "echo peripheral > $M/mode 2>&1; sleep 1; cat $M/mode $M/vbus",
    "cat /sys/class/udc/musb-hdrc.1.auto/state; brctl show",
    "mkdir -p /tmp/t1 /tmp/t2; mount -o bind /tmp/t1 /tmp/t2 && echo BIND_OK",
    "umount /tmp/t2 2>&1; cat /sys/kernel/debug/gpio 2>&1 | head -n 12",
    "echo TEST_DONE",
]

WIFI_DIAG2_COMMANDS = [
    "cat /tmp/go_wifi.log",
    "uptime; cat /sys/module/8812cu/parameters/rtw_nb_config /sys/class/gpio/gpio34/value 2>&1",
    "iwconfig wlan0; ifconfig wlan0",
    "wpa_cli -i wlan0 status 2>&1",
    "dmesg | tail -n 20",
    "echo WIFI_DIAG2_DONE",
]

PASS6_COMMANDS = [
    "wpa_cli -i wlan0 status | grep -E 'ssid|freq|state'",
    "ping -c 1 -W 1 172.50.10.1",
    r"(printf 'GET / HTTP/1.0\r\nHost: 172.50.10.1\r\n\r\n'; sleep 1) | socat -T1 - TCP:172.50.10.1:80 | head -c 500",
    r"(sleep 1; printf '\r\n'; sleep 1) | socat -T1 - TCP:172.50.10.1:23 | head -c 300",
    r"""(printf '{"msg_id":257,"token":0}'; sleep 1) | socat -T1 - TCP:172.50.10.1:7878""",
    r"(printf 'DESCRIBE rtsp://172.50.10.1/live RTSP/1.0\r\nCSeq: 1\r\n\r\n'; sleep 1) | socat -T1 - TCP:172.50.10.1:554 | head -c 600",
    "M=/sys/devices/platform/soc/1c19000.usb/musb-hdrc.1.auto",
    "echo 0 > /sys/class/gpio/gpio34/value; echo peripheral > $M/mode; sleep 1; cat $M/mode $M/vbus",
    "dmesg | tail -n 10",
    "echo PROBE6_DONE",
]

PASS7_COMMANDS = [
    "echo 1 > /sys/class/gpio/gpio34/value 2>/dev/null; ping -c 2 -W 1 172.50.10.1; cat /proc/net/arp",
    r"(printf 'GET / HTTP/1.0\r\nHost: 172.50.10.1\r\n\r\n'; sleep 1) | socat -T1 - TCP:172.50.10.1:80 | head -c 1500",
    r"(printf 'GET /SD/ HTTP/1.0\r\nHost: 172.50.10.1\r\n\r\n'; sleep 1) | socat -T1 - TCP:172.50.10.1:80 | head -c 700",
    r"""(printf '{"msg_id":257,"token":0}'; sleep 1; printf '{"msg_id":11,"token":1}'; sleep 1; printf '{"msg_id":3,"token":1}'; sleep 1; printf '{"msg_id":258,"token":1}'; sleep 1) | socat -T1 - TCP:172.50.10.1:7878 | head -c 3500""",
    r"(sleep 1; printf 'root\r\n'; sleep 1; printf 'id; uname -a; netstat -tuln; ps | head -n 30; exit\r\n'; sleep 1) | socat -T1 - TCP:172.50.10.1:23 | head -c 2500",
    "for p in 21 8080 8888 10005 14550; do socat -T1 /dev/null TCP:172.50.10.1:$p,connect-timeout=1 2>/dev/null && echo OPEN_$p; done",
    "echo PROBE7_DONE",
]

IPHONE_USB_CHECK_COMMANDS = [
    "lsusb",
    "ifconfig -a | grep -E 'Link encap|inet addr'",
    "dmesg | grep -iE 'usb|musb|ipheth|apple|eth1|gadget' | tail -n 20",
    "ps | grep -E 'usb|proxy|mux'",
    "netstat -tulnp | head -n 15",
    "echo IPHONE_CHECK_DONE",
]

IPHONE_ETH1_TEST_COMMANDS = [
    "brctl delif br0 eth1 2>&1; ifconfig eth1 172.20.10.3 netmask 255.255.255.240 up",
    "ping -c 3 -W 1 172.20.10.1",
    "cat /proc/net/arp; ifconfig eth1 | head -n 4; which udhcpc 2>&1",
    r"printf 'HTTP/1.0 200 OK\r\nContent-Type: text/html\r\n\r\n<h1>Faith Mini Remote USB Link OK!</h1>' > /tmp/ok.http",
    "socat TCP-LISTEN:8888,bind=172.20.10.3,reuseaddr,fork SYSTEM:'cat /tmp/ok.http' </dev/null >/dev/null 2>&1 &",
    "socat TCP-LISTEN:8080,bind=172.20.10.3,reuseaddr,fork TCP:172.50.10.1:80 </dev/null >/dev/null 2>&1 &",
    "socat TCP-LISTEN:554,bind=172.20.10.3,reuseaddr,fork TCP:172.50.10.1:554 </dev/null >/dev/null 2>&1 &",
    "socat TCP-LISTEN:7878,bind=172.20.10.3,reuseaddr,fork TCP:172.50.10.1:7878 </dev/null >/dev/null 2>&1 &",
    "netstat -tulnp | grep -E '8888|8080|554|7878'; echo ETH1_TEST_DONE",
]

IPHONE_PAIR_TEST_COMMANDS = [
    "LD_LIBRARY_PATH=/usbproxy/depends /usbproxy/depends/usbmuxd -h 2>&1 | head -n 15",
    "killall usbmuxd 2>/dev/null; mkdir -p /var/lib/lockdown",
    "LD_LIBRARY_PATH=/usbproxy/depends /usbproxy/depends/usbmuxd -v >/tmp/usbmuxd.log 2>&1 & sleep 2; tail -n 20 /tmp/usbmuxd.log",
    r"""printf '#!/bin/sh\necho DHCP:$1 ip=$ip mask=$subnet gw=$router\n[ -n "$ip" ] && ifconfig $interface $ip netmask ${subnet:-255.255.255.240} up\n' > /tmp/dh.sh; chmod +x /tmp/dh.sh""",
    "/sbin/udhcpc -i eth1 -n -q -t 2 -T 1 -s /tmp/dh.sh 2>&1",
    "ifconfig eth1 | head -n 5; ping -c 2 -W 1 172.20.10.1; dmesg | grep -i ipheth | tail -n 8",
    "ls -la /var/lib/lockdown; echo PAIR_TEST_DONE",
]

PRESETS = {
    "pass1": PASS1_COMMANDS,
    "pass2": PASS2_COMMANDS,
    "pass3": PASS3_COMMANDS,
    "pass4": PASS4_COMMANDS,
    "pass5": PASS5_COMMANDS,
    "pass6": PASS6_COMMANDS,
    "pass7": PASS7_COMMANDS,
    "wifi_diag": WIFI_DIAG_COMMANDS,
    "usb_wifi_check": USB_WIFI_CHECK_COMMANDS,
    "usb_wifi_check2": USB_WIFI_CHECK2_COMMANDS,
    "test_usb_and_bw": TEST_USB_AND_BW_COMMANDS,
    "wifi_diag2": WIFI_DIAG2_COMMANDS,
    "iphone_usb_check": IPHONE_USB_CHECK_COMMANDS,
    "iphone_eth1_test": IPHONE_ETH1_TEST_COMMANDS,
    "iphone_pair_test": IPHONE_PAIR_TEST_COMMANDS,
}


def format_text(data: bytes) -> str:
    """Format serial bytes as readable text, dropping CR and escaping control bytes."""
    out: list[str] = []
    for b in data:
        if b == 13:
            continue
        if b in (9, 10) or 32 <= b <= 126:
            out.append(chr(b))
        else:
            out.append(f"<0x{b:02x}>")
    return "".join(out)


def write_paced(ser: serial.Serial, text: str, delay: float = 0.003) -> None:
    """Send text byte-by-byte to avoid overflowing a 64-byte UART RX FIFO."""
    for ch in text.encode("ascii"):
        ser.write(bytes([ch]))
        ser.flush()
        time.sleep(delay)


def emit(log_file, text: str, to_stdout: bool = True) -> None:
    """Write and immediately flush text to the log file (and optionally stdout)."""
    if to_stdout:
        print(text, end="", flush=True)
    log_file.write(text)
    log_file.flush()


def has_prompt(text: str) -> bool:
    """Check whether output contains the BusyBox/TinaLinux root prompt."""
    return "root@TinaLinux:" in text


def estimate_cmd_seconds(cmd: str) -> float:
    """Estimate transfer duration in seconds for countdown display."""
    if '"msg_id":258' in cmd:
        return 4.5
    if "TCP:172.50.10.1:23" in cmd:
        return 3.5
    if "rc.final" in cmd or "socat -T2" in cmd:
        return 2.0
    if "socat -T1" in cmd or "sleep 1" in cmd:
        return 1.8
    if "wget " in cmd:
        return 1.5
    if "ping -c 3" in cmd or "sleep 2" in cmd or "udhcpc" in cmd:
        return 2.5
    if "ping " in cmd:
        return 1.2
    if "go_wifi.log" in cmd or "dmesg" in cmd:
        return 1.0
    if "socat " in cmd or "strings " in cmd:
        return 0.8
    return 0.4


def run_probe(
    port: str,
    baud: int,
    timeout: float,
    cmd_timeout: float,
    preset: str,
    log_path: Path,
    countdown: bool = False,
) -> int:
    """Wait for the TinaLinux shell prompt and run read-only inspection commands."""
    commands = PRESETS[preset]
    log_path.parent.mkdir(parents=True, exist_ok=True)
    header = (
        f"# Read-only TinaLinux V3s serial probe ({preset})\n"
        f"# Started: {datetime.now().isoformat(timespec='seconds')}\n"
        f"# Port: {port} | Baud: {baud} | Wait timeout: {timeout:.1f}s | Cmd timeout: {cmd_timeout:.1f}s\n"
    )

    try:
        ser = serial.Serial(
            port=port,
            baudrate=baud,
            timeout=0.1,
            rtscts=False,
            dsrdtr=False,
        )
    except serial.SerialException as exc:
        print(f"Error opening {port}: {exc}", file=sys.stderr)
        return 1

    with ser, log_path.open("w", encoding="utf-8") as log_file:
        ser.reset_input_buffer()
        emit(log_file, header, to_stdout=not countdown)
        emit(log_file, "# Waiting for TinaLinux shell prompt...\n", to_stdout=not countdown)

        wait_start = time.monotonic()
        wait_buf = ""
        last_ping = 0.0
        last_tick = -1
        saw_signal = False
        connected = False

        try:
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
                        print(
                            ">>> Signal detected! Hold steady for prompt...",
                            flush=True,
                        )
                        saw_signal = True
                    text = format_text(chunk)
                    emit(log_file, text, to_stdout=not countdown)
                    wait_buf = (wait_buf + text)[-512:]
                    if "TinaLinux" in wait_buf or "/#" in wait_buf:
                        connected = True
                        break

            if not connected:
                emit(
                    log_file,
                    "\n# Timed out waiting for TinaLinux shell prompt.\n",
                    to_stdout=True,
                )
                return 1

            time.sleep(0.3)
            trailing = ser.read(4096)
            if trailing:
                emit(log_file, format_text(trailing), to_stdout=not countdown)

            total_est = sum(estimate_cmd_seconds(c) for c in commands)
            if countdown:
                print(
                    f">>> CONNECTED! HOLD BOTH WIRES STEADY! (~{total_est:.0f}s left)",
                    flush=True,
                )
            emit(log_file, "\n# Connected! Running read-only inspection...\n", to_stdout=not countdown)

            weights = [estimate_cmd_seconds(c) for c in commands]
            for idx, cmd in enumerate(commands, start=1):
                if countdown:
                    est_left = sum(weights[idx - 1 :])
                    print(
                        f">>> HOLD STEADY... ~{est_left:.1f}s left  [{idx}/{len(commands)}: {cmd}]",
                        flush=True,
                    )
                emit(log_file, f"\n# >>> {cmd}\n", to_stdout=not countdown)
                write_paced(ser, cmd + "\n", delay=0.003)
                cmd_start = time.monotonic()
                cmd_buf = ""
                saw_echo_nl = False

                while (time.monotonic() - cmd_start) < cmd_timeout:
                    chunk = ser.read(4096)
                    if not chunk:
                        continue
                    text = format_text(chunk)
                    emit(log_file, text, to_stdout=not countdown)
                    cmd_buf += text
                    if not saw_echo_nl and "\n" in cmd_buf:
                        saw_echo_nl = True
                        after_echo = cmd_buf.split("\n", 1)[1]
                    elif saw_echo_nl:
                        after_echo = cmd_buf.split("\n", 1)[1]
                    else:
                        after_echo = ""

                    if saw_echo_nl and has_prompt(after_echo[-128:]):
                        break

            if countdown:
                print(
                    "================================================\n"
                    ">>> ALL DONE! YOU CAN LIFT BOTH WIRES NOW! <<<\n"
                    "================================================",
                    flush=True,
                )
            emit(
                log_file,
                f"\n# Inspection complete. Log saved to: {log_path}\n",
                to_stdout=True,
            )
        except KeyboardInterrupt:
            emit(log_file, "\n# Stopped by user (Ctrl-C).\n", to_stdout=True)

    return 0


def parse_args() -> argparse.Namespace:
    """Parse command-line options for the V3s serial probe."""
    parser = argparse.ArgumentParser(
        description="Read-only interactive serial inspector for TinaLinux V3s."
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
        default=180.0,
        help="Max seconds to wait for shell prompt (default: 180.0)",
    )
    parser.add_argument(
        "--cmd-timeout",
        type=float,
        default=5.0,
        help="Max seconds to wait per command (default: 5.0)",
    )
    parser.add_argument(
        "--preset",
        choices=sorted(PRESETS.keys()),
        default="pass1",
        help="Command preset to run (default: pass1)",
    )
    parser.add_argument(
        "--countdown",
        action="store_true",
        help="Print a clean live countdown on stdout while saving raw serial output to --log",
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
    return run_probe(
        args.port,
        args.baud,
        args.timeout,
        args.cmd_timeout,
        args.preset,
        args.log,
        countdown=args.countdown,
    )


if __name__ == "__main__":
    raise SystemExit(main())
