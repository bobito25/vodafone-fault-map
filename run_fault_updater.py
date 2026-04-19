#!/usr/bin/env python3

from __future__ import annotations

import argparse
import json
import os
import signal
import subprocess
import sys
import time
from pathlib import Path


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Periodically refresh nearby_addresses.faultinfo.json by invoking fetch_fault_info.py."
    )
    parser.add_argument(
        "--input",
        default="nearby_addresses.validated.json",
        help="Input JSON for fetch_fault_info.py (default: nearby_addresses.validated.json)",
    )
    parser.add_argument(
        "--output",
        default="nearby_addresses.faultinfo.json",
        help="Output JSON path (default: nearby_addresses.faultinfo.json)",
    )
    parser.add_argument(
        "--interval",
        type=int,
        default=300,
        help="Refresh interval in seconds (default: 300)",
    )
    parser.add_argument(
        "--timeout",
        type=float,
        default=30.0,
        help="HTTP timeout passed to fetch_fault_info.py (default: 30.0)",
    )
    parser.add_argument(
        "--status-file",
        default="nearby_addresses.faultupdater.status.json",
        help="Path to updater status JSON (default: nearby_addresses.faultupdater.status.json)",
    )
    return parser.parse_args()


stop_requested = False


def _handle_signal(_signum: int, _frame: object) -> None:
    global stop_requested
    stop_requested = True


def _write_status(path: Path, payload: dict[str, object]) -> None:
    tmp_path = path.with_suffix(path.suffix + ".tmp")
    tmp_path.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
    tmp_path.replace(path)


def _run_once(input_file: str, output_file: str, timeout: float, status_file: Path) -> int:
    cmd = [
        sys.executable,
        "fetch_fault_info.py",
        input_file,
        "--output",
        output_file,
        "--timeout",
        str(timeout),
    ]

    api_key = os.getenv("VODAFONE_API_KEY", "").strip()
    if api_key:
        cmd.extend(["--api-key", api_key])

    started_at = time.time()
    started_at_iso = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(started_at))
    print(f"[{time.strftime('%Y-%m-%d %H:%M:%S')}] Running fault info refresh...", flush=True)
    completed = subprocess.run(cmd, check=False)
    finished_at = time.time()
    finished_at_iso = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(finished_at))
    duration_seconds = round(finished_at - started_at, 3)

    if completed.returncode == 0:
        print(f"[{time.strftime('%Y-%m-%d %H:%M:%S')}] Refresh complete.", flush=True)
        _write_status(
            status_file,
            {
                "ok": True,
                "startedAt": started_at_iso,
                "finishedAt": finished_at_iso,
                "durationSeconds": duration_seconds,
                "exitCode": completed.returncode,
                "input": input_file,
                "output": output_file,
            },
        )
    else:
        print(
            f"[{time.strftime('%Y-%m-%d %H:%M:%S')}] Refresh failed with exit code {completed.returncode}.",
            flush=True,
        )
        _write_status(
            status_file,
            {
                "ok": False,
                "startedAt": started_at_iso,
                "finishedAt": finished_at_iso,
                "durationSeconds": duration_seconds,
                "exitCode": completed.returncode,
                "input": input_file,
                "output": output_file,
            },
        )
    return completed.returncode


def main() -> int:
    global stop_requested
    args = parse_args()

    if args.interval < 10:
        print("Interval must be at least 10 seconds.", file=sys.stderr)
        return 2

    input_path = Path(args.input)
    if not input_path.exists():
        print(f"Input file not found: {input_path}", file=sys.stderr)
        return 2

    signal.signal(signal.SIGINT, _handle_signal)
    signal.signal(signal.SIGTERM, _handle_signal)

    status_file = Path(args.status_file)

    while not stop_requested:
        _run_once(args.input, args.output, args.timeout, status_file)
        if stop_requested:
            break

        deadline = time.monotonic() + args.interval
        while not stop_requested and time.monotonic() < deadline:
            time.sleep(1)

    print("Updater stopped.", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
