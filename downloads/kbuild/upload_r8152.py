#!/usr/bin/env python3
"""Resumable chunked uploader for r8152.ko.gz over FT232RL UART0."""

import hashlib
import time
import serial

GZ_PATH = "/home/sealion/dev/drone/downloads/kbuild/r8152.ko.gz"
PORT = "/dev/ttyUSB0"
BAUD = 115200
CHUNK_SIZE = 1024
LINE_BYTES = 48
SAFE_CHARS = set(b"ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz_.,:/+-=")


def encode_printf_b(data: bytes) -> str:
    """Encode bytes for BusyBox printf '%b' argument."""
    out = []
    for b in data:
        if b in SAFE_CHARS:
            out.append(chr(b))
        else:
            out.append(f"\\0{b:03o}")
    return "".join(out)


def pace_write(ser: serial.Serial, payload: bytes) -> None:
    """Write in 32-byte slices to avoid overflowing V3s 64-byte UART FIFO."""
    for off in range(0, len(payload), 32):
        ser.write(payload[off : off + 32])
        ser.flush()
        time.sleep(0.004)


def wait_for_prompt(ser: serial.Serial, timeout_s: float = 60.0) -> bool:
    deadline = time.time() + timeout_s
    buf = b""
    while time.time() < deadline:
        ser.write(b"\x03\n")
        time.sleep(0.4)
        chunk = ser.read(4096)
        if chunk:
            buf += chunk
            if b"root@TinaLinux" in buf or b":/#" in buf:
                time.sleep(0.3)
                ser.read(4096)
                return True
    print("TIMEOUT waiting for V3s prompt; rx_buf=", repr(buf[-120:]))
    return False


def run_cmd(ser: serial.Serial, cmd: str, marker: str, timeout_s: float = 6.0) -> str:
    ser.read(4096)
    pace_write(ser, f"{cmd}; echo {marker}\n".encode("ascii"))
    buf = b""
    deadline = time.time() + timeout_s
    while time.time() < deadline:
        chunk = ser.read(4096)
        if chunk:
            buf += chunk
            if marker.encode("ascii") in buf:
                break
        else:
            time.sleep(0.02)
    return buf.decode("utf-8", errors="replace")


def upload_chunk(ser: serial.Serial, idx: int, ch: bytes) -> str:
    """Send one 1024-byte chunk via short <=220-char lines in a here-doc script."""
    ser.read(4096)
    lines = ["cat > /tmp/k/u.sh << 'EOF_K'", ": > /tmp/k/t"]
    for off in range(0, len(ch), LINE_BYTES):
        enc = encode_printf_b(ch[off : off + LINE_BYTES])
        lines.append(f"printf '%b' '{enc}' >> /tmp/k/t")
    lines.append("EOF_K")
    name = f"/tmp/k/c_{idx:03d}"
    lines.append(f"sh /tmp/k/u.sh && mv /tmp/k/t {name} && md5sum {name}; echo MK_{idx:03d}")
    for ln in lines:
        pace_write(ser, (ln + "\n").encode("ascii"))
        time.sleep(0.005)
    buf = b""
    marker = f"MK_{idx:03d}".encode("ascii")
    deadline = time.time() + 8.0
    while time.time() < deadline:
        chunk = ser.read(4096)
        if chunk:
            buf += chunk
            if marker in buf:
                break
        else:
            time.sleep(0.02)
    return buf.decode("utf-8", errors="replace")


def main() -> int:
    with open(GZ_PATH, "rb") as f:
        data = f.read()
    total_md5 = hashlib.md5(data).hexdigest()
    chunks = [data[i : i + CHUNK_SIZE] for i in range(0, len(data), CHUNK_SIZE)]
    print(f"File: {len(data)} bytes, {len(chunks)} chunks, md5={total_md5}")

    ser = serial.Serial(PORT, BAUD, timeout=0.2)
    print("Waiting up to 60s for V3s prompt...")
    if not wait_for_prompt(ser, 60.0):
        print("TIMEOUT waiting for V3s prompt")
        return 1
    print("Connected to V3s!")

    reboot_chk = run_cmd(
        ser,
        "echo REBOOT_CHK:; ls /tmp/k 2>&1; ps | grep -E 'dnsmasq|PID'; ifconfig br0:1 2>&1",
        "CHK_DONE",
    )
    print(reboot_chk)

    res_b = run_cmd(
        ser,
        "killall dnsmasq 2>/dev/null; mkdir -p /tmp/k; printf '%b' 'A\\0000B' | wc -c",
        "P_BTEST",
    )
    if "\n3\r" not in res_b and "\r\n3\r\n" not in res_b and " 3\r" not in res_b:
        print("printf %b NUL test failed:", repr(res_b))
        return 1

    existing = run_cmd(ser, "md5sum /tmp/k/c_* 2>/dev/null", "EXIST_DONE", timeout_s=4.0)
    done_set = set()
    for idx, ch in enumerate(chunks):
        want = hashlib.md5(ch).hexdigest()
        name = f"/tmp/k/c_{idx:03d}"
        if f"{want}  {name}" in existing:
            done_set.add(idx)
    print(f"Already verified on V3s: {len(done_set)}/{len(chunks)}")

    for idx, ch in enumerate(chunks):
        if idx in done_set:
            continue
        want = hashlib.md5(ch).hexdigest()
        ok = False
        for attempt in range(3):
            out = upload_chunk(ser, idx, ch)
            if want in out:
                ok = True
                break
            print(f"Chunk {idx:03d} retry {attempt+1}: {repr(out[-200:])}")
            ser.write(b"\nEOF_K\n\x03\n")
            time.sleep(0.2)
            ser.read(4096)
        if not ok:
            print(f"FAILED at chunk {idx:03d}/{len(chunks)} — re-run to resume!")
            return 2
        if (idx + 1) % 5 == 0 or idx + 1 == len(chunks):
            print(f"Uploaded {idx + 1}/{len(chunks)}")

    print("All chunks verified! Reassembling, decompressing, and insmod...")
    final_cmd = (
        "cat /tmp/k/c_* > /tmp/r8152.ko.gz && md5sum /tmp/r8152.ko.gz && "
        "gzip -dc /tmp/r8152.ko.gz > /tmp/r8152.ko && insmod /tmp/r8152.ko && "
        "ifconfig br0:1 192.168.1.250 netmask 255.255.255.0 up && "
        "lsmod && ls /sys/class/net/ && dmesg | tail -n 10"
    )
    out = run_cmd(ser, final_cmd, "ALL_DONE", timeout_s=12.0)
    print(out)
    return 0 if total_md5 in out and "ALL_DONE" in out else 1


if __name__ == "__main__":
    raise SystemExit(main())
