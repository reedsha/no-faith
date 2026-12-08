#!/usr/bin/env python3
"""Offline CLI and local Web UI for controlling and viewing the C-Fly Faith Mini."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import shutil
import subprocess
import sys

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from faith import (
    AmbarellaClient,
    AmbarellaError,
    CherokeeMediaClient,
    DroneConfig,
    RTSPStreamer,
    UdpRtspSession,
    create_web_server,
)


def _optional_call(fn):
    try:
        return fn()
    except AmbarellaError as exc:
        return {"error": str(exc)}


def cmd_web(args: argparse.Namespace) -> int:
    """Start the local Faith Mini HTTP dashboard."""
    cfg = DroneConfig(host=args.drone_ip)
    server = create_web_server(
        cfg,
        bind_host=args.host,
        bind_port=args.port,
        mock=args.mock,
        verbose=args.verbose,
    )
    actual_host, actual_port = server.server_address[:2]
    mode = "DEMO (--mock)" if args.mock else f"LIVE ({cfg.host})"
    print(f"Faith Mini Web Console [{mode}] listening on http://{actual_host}:{actual_port}/")
    print(f"Drone RTSP URL: {cfg.rtsp_url}")
    print("Press Ctrl-C to stop.")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nShutting down web console.")
    finally:
        server.server_close()
    return 0


def cmd_status(args: argparse.Namespace) -> int:
    """Fetch only the status requests verified on the live Faith Mini."""
    try:
        with AmbarellaClient(host=args.drone_ip, timeout=1.5) as client:
            summary = {
                "drone_ip": args.drone_ip,
                "token": client.token,
                "free_space": _optional_call(lambda: client.get_space("free")),
                "total_space": _optional_call(lambda: client.get_space("total")),
                "video_resolution": _optional_call(
                    lambda: client.get_setting("video_resolution")
                ),
            }
    except AmbarellaError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1
    print(json.dumps(summary, indent=2))
    return 0


def cmd_control_action(args: argparse.Namespace, action_name: str) -> int:
    """Run a single camera trigger action (take_photo / start_recording / stop_recording)."""
    try:
        with AmbarellaClient(host=args.drone_ip) as client:
            result = getattr(client, action_name)()
    except AmbarellaError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1
    print(json.dumps(result, indent=2))
    return 0


def cmd_media(args: argparse.Namespace) -> int:
    """List remote media files or download all files in a folder."""
    client = CherokeeMediaClient(host=args.drone_ip)
    try:
        entries = client.list_dir(args.path)
    except Exception as exc:
        print(f"Error listing {args.path}: {exc}", file=sys.stderr)
        return 1

    if args.download_all is None:
        for entry in entries:
            kind = "DIR " if entry.is_dir else "FILE"
            print(f"{kind}  {entry.size:>10}  {entry.path}")
        return 0

    files = [entry for entry in entries if not entry.is_dir]
    if not files:
        print(f"No files found in {args.path}")
        return 0

    dest_dir = Path(args.download_all)
    for entry in files:
        saved = client.download_file(entry.path, dest_dir, overwrite=args.overwrite)
        print(f"Saved: {saved}")
    return 0


def cmd_watch(args: argparse.Namespace) -> int:
    """Open live H.264 drone video directly via ffplay."""
    if not shutil.which("ffplay"):
        print("Error: ffplay is not installed on this host.", file=sys.stderr)
        return 1
    cfg = DroneConfig(host=args.drone_ip)
    try:
        with UdpRtspSession(cfg.rtsp_url) as sdp_path:
            cmd = RTSPStreamer.build_sdp_ffplay_cmd(sdp_path)
            return subprocess.run(cmd, check=False).returncode
    except (OSError, RuntimeError) as exc:
        print(f"Error opening RTSP stream: {exc}", file=sys.stderr)
        return 1


def cmd_record_stream(args: argparse.Namespace) -> int:
    """Record live RTSP H.264 stream losslessly to a local file via ffmpeg."""
    if not shutil.which("ffmpeg"):
        print("Error: ffmpeg is not installed on this host.", file=sys.stderr)
        return 1
    cfg = DroneConfig(host=args.drone_ip)
    out_path = Path(args.output)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    try:
        with UdpRtspSession(cfg.rtsp_url) as sdp_path:
            cmd = RTSPStreamer.build_sdp_record_ffmpeg_cmd(sdp_path, out_path)
            return subprocess.run(cmd, check=False).returncode
    except (OSError, RuntimeError) as exc:
        print(f"Error recording RTSP stream: {exc}", file=sys.stderr)
        return 1


def parse_args() -> argparse.Namespace:
    """Build CLI argument parser for faith_app."""
    parser = argparse.ArgumentParser(
        description="Login-free local controller and media tool for the C-Fly Faith Mini."
    )
    sub = parser.add_subparsers(dest="command", required=True)

    def add_drone_ip(subparser: argparse.ArgumentParser) -> None:
        subparser.add_argument(
            "--drone-ip",
            default="172.50.10.1",
            help="Drone IP address (default: 172.50.10.1)",
        )

    p_web = sub.add_parser("web", help="Launch offline local Web UI dashboard")
    add_drone_ip(p_web)
    p_web.add_argument("--host", default="127.0.0.1", help="Bind host (default: 127.0.0.1)")
    p_web.add_argument("--port", type=int, default=8090, help="Bind port (default: 8090)")
    p_web.add_argument("--mock", action="store_true", help="Run with offline mock drone data")
    p_web.add_argument("--verbose", action="store_true", help="Print HTTP access logs")
    p_web.set_defaults(handler=cmd_web)

    p_status = sub.add_parser("status", help="Query verified camera storage and video resolution")
    add_drone_ip(p_status)
    p_status.set_defaults(handler=cmd_status)

    p_photo = sub.add_parser("photo", help="Take a still photograph")
    add_drone_ip(p_photo)
    p_photo.set_defaults(handler=lambda a: cmd_control_action(a, "take_photo"))

    p_rec_start = sub.add_parser("record-start", help="Start SD card video recording")
    add_drone_ip(p_rec_start)
    p_rec_start.set_defaults(handler=lambda a: cmd_control_action(a, "start_recording"))

    p_rec_stop = sub.add_parser("record-stop", help="Stop SD card video recording")
    add_drone_ip(p_rec_stop)
    p_rec_stop.set_defaults(handler=lambda a: cmd_control_action(a, "stop_recording"))

    p_media = sub.add_parser("media", help="List or download files from drone HTTP /SD/")
    add_drone_ip(p_media)
    p_media.add_argument("--path", default="/SD/", help="Remote folder path (default: /SD/)")
    p_media.add_argument("--download-all", type=Path, help="Download all files in folder to directory")
    p_media.add_argument("--overwrite", action="store_true", help="Overwrite existing local files")
    p_media.set_defaults(handler=cmd_media)

    p_watch = sub.add_parser("watch", help="Watch live RTSP stream with ffplay (UDP RTP)")
    add_drone_ip(p_watch)
    p_watch.set_defaults(handler=cmd_watch)

    p_rec_stream = sub.add_parser("record-stream", help="Save RTSP stream losslessly via ffmpeg (UDP RTP)")
    add_drone_ip(p_rec_stream)
    p_rec_stream.add_argument("--output", required=True, help="Output file path (e.g. downloads/flight.mkv)")
    p_rec_stream.set_defaults(handler=cmd_record_stream)

    return parser.parse_args()


def main() -> int:
    """Entry point."""
    args = parse_args()
    return args.handler(args)


if __name__ == "__main__":
    raise SystemExit(main())
