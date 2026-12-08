#!/usr/bin/env python3
"""Passive, listen-only UART capture logger for serial debugging."""

import argparse
from datetime import datetime
from pathlib import Path
import sys
import time

import serial


DEFAULT_LOG_DIR = Path("/home/sealion/dev/drone/logs")


def format_ascii(data: bytes) -> str:
    """Return a printable ASCII view, replacing non-printable bytes with '.'."""
    return "".join(chr(b) if 32 <= b <= 126 else "." for b in data)


def format_text_stream(data: bytes) -> str:
    """Format incoming bytes as readable text while escaping non-ASCII bytes."""
    out: list[str] = []
    for b in data:
        if b == 13:  # drop '\r'
            continue
        if b in (9, 10) or 32 <= b <= 126:
            out.append(chr(b))
        else:
            out.append(f"<0x{b:02x}>")
    return "".join(out)


def build_default_log_path(baud: int) -> Path:
    """Generate a timestamped log file path under the workspace logs directory."""
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    return DEFAULT_LOG_DIR / f"uart_{baud}_{stamp}.log"


def listen(
    port: str, baud: int, duration: float, log_path: Path, text_mode: bool = False
) -> int:
    """Open the serial port in receive-only mode and log incoming bytes."""
    log_path.parent.mkdir(parents=True, exist_ok=True)
    total_bytes = 0
    start = time.monotonic()

    header = (
        f"# Passive UART capture (listen-only)\n"
        f"# Started: {datetime.now().isoformat(timespec='seconds')}\n"
        f"# Port: {port} | Baud: {baud} | Mode: {'text' if text_mode else 'hex'} | Duration: "
        f"{'until Ctrl-C' if duration <= 0 else f'{duration:.1f}s'}\n"
    )

    try:
        ser = serial.Serial(
            port=port,
            baudrate=baud,
            timeout=0.2,
            rtscts=False,
            dsrdtr=False,
        )
    except serial.SerialException as exc:
        print(f"Error opening {port}: {exc}", file=sys.stderr)
        return 1

    with ser, log_path.open("w", encoding="utf-8") as log_file:
        ser.reset_input_buffer()
        print(header, end="", flush=True)
        log_file.write(header)
        log_file.flush()

        try:
            while True:
                if duration > 0 and (time.monotonic() - start) >= duration:
                    break
                chunk = ser.read(4096)
                if not chunk:
                    continue
                elapsed = time.monotonic() - start
                total_bytes += len(chunk)
                if text_mode:
                    out = format_text_stream(chunk)
                else:
                    out = f"[+{elapsed:7.3f}s] ({len(chunk):4d}B) HEX: {chunk.hex(' ')} | ASCII: {format_ascii(chunk)}\n"
                print(out, end="", flush=True)
                log_file.write(out)
                log_file.flush()
        except KeyboardInterrupt:
            print("\nStopped by user (Ctrl-C).", flush=True)

        prefix = "\n" if text_mode and total_bytes > 0 else ""
        summary = f"{prefix}# Total bytes: {total_bytes}\n# Log saved to: {log_path}\n"
        print(summary, end="", flush=True)
        log_file.write(summary)
        log_file.flush()

    return 0


def parse_args() -> argparse.Namespace:
    """Parse command-line options for the UART listener."""
    parser = argparse.ArgumentParser(
        description="Passive listen-only UART logger (never transmits data)."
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
        "--duration",
        type=float,
        default=20.0,
        help="Capture duration in seconds; 0 runs until Ctrl-C (default: 20.0)",
    )
    parser.add_argument(
        "--text",
        action="store_true",
        help="Decode stream as readable text (preserving newlines/tabs, escaping non-ASCII)",
    )
    parser.add_argument(
        "--log",
        type=Path,
        default=None,
        help="Optional output log path (default: logs/uart_<baud>_<timestamp>.log)",
    )
    return parser.parse_args()


def main() -> int:
    """Entry point."""
    args = parse_args()
    log_path = args.log if args.log is not None else build_default_log_path(args.baud)
    return listen(args.port, args.baud, args.duration, log_path, text_mode=args.text)


if __name__ == "__main__":
    raise SystemExit(main())
