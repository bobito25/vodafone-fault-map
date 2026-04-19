#!/usr/bin/env python3

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path
from typing import Any
from urllib import error, request


API_URL = "https://eu3.api.vodafone.com/netassistant/v1/faultinfo"
API_KEY = "zLvy7xI46oZmfXjdzcEqClChiaS3pTcL"


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description=(
            "Query Vodafone netassistant faultinfo for each addressId in a validated addresses JSON file "
            "and write the results to JSON."
        )
    )
    parser.add_argument(
        "input_file",
        nargs="?",
        default="nearby_addresses.validated.json",
        help="Input JSON file created by validate_addresses.py (default: nearby_addresses.validated.json)",
    )
    parser.add_argument(
        "--output",
        help="Output JSON file path. Defaults to <input-stem>.faultinfo.json",
    )
    parser.add_argument(
        "--api-key",
        default=API_KEY,
        help="Vodafone API key. Defaults to the key embedded in the script.",
    )
    parser.add_argument(
        "--timeout",
        type=float,
        default=30.0,
        help="HTTP timeout in seconds.",
    )
    return parser.parse_args()


def format_duration(seconds: float) -> str:
    total_seconds = max(0, int(seconds))
    minutes, secs = divmod(total_seconds, 60)
    hours, minutes = divmod(minutes, 60)
    if hours:
        return f"{hours:d}:{minutes:02d}:{secs:02d}"
    return f"{minutes:02d}:{secs:02d}"


def render_progress(current: int, total: int, started_at: float, width: int = 28) -> str:
    if total <= 0:
        return "[----------------------------] 0/0   0.0%"

    ratio = current / total
    filled = min(width, int(ratio * width))
    bar = "#" * filled + "-" * (width - filled)

    elapsed = max(time.monotonic() - started_at, 1e-9)
    rate = current / elapsed
    eta_seconds = (total - current) / rate if rate > 0 else 0

    return (
        f"[{bar}] {current}/{total} {ratio * 100:5.1f}% "
        f"{rate:5.1f}/s ETA {format_duration(eta_seconds)}"
    )


def load_validated_rows(path: Path) -> list[dict[str, Any]]:
    data = json.loads(path.read_text(encoding="utf-8"))
    if isinstance(data, dict):
        rows = data.get("resolved", data.get("items", data.get("rows", [])))
    elif isinstance(data, list):
        rows = data
    else:
        raise ValueError("Input JSON must be a list or an object with a 'resolved' array")

    if not isinstance(rows, list):
        raise ValueError("Input JSON does not contain a list of addresses")

    return [row for row in rows if isinstance(row, dict)]


def fetch_fault_info(address_id: str, api_key: str, timeout: float) -> list[dict[str, Any]]:
    payload = json.dumps({"addressId": address_id, "nodeEnv": None}).encode("utf-8")
    headers = {
        "accept": "application/json, text/plain, */*",
        "content-type": "application/json",
        "origin": "https://www.vodafone.de",
        "referer": "https://www.vodafone.de/",
        "skip-general-error": "true",
        "disablespinner": "true",
        "user-agent": (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
            "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/147.0.0.0 Safari/537.36"
        ),
        "vf-country-code": "DE",
        "x-apikey": api_key,
    }

    req = request.Request(API_URL, data=payload, headers=headers, method="POST")
    with request.urlopen(req, timeout=timeout) as response:
        body = response.read().decode("utf-8")

    parsed = json.loads(body)
    if isinstance(parsed, dict):
        fault_infos = parsed.get("faultInfos", [])
        if isinstance(fault_infos, list):
            return [item for item in fault_infos if isinstance(item, dict)]
        return []
    raise ValueError("Unexpected API response shape")


def main() -> int:
    args = parse_args()
    if not args.api_key:
        print("Missing API key. Pass --api-key.", file=sys.stderr)
        return 2

    input_path = Path(args.input_file)
    output_path = Path(args.output) if args.output else input_path.with_name(f"{input_path.stem}.faultinfo.json")

    rows = load_validated_rows(input_path)
    total = len(rows)

    if total == 0:
        print("No rows found in input file.", file=sys.stderr)

    statuses: list[dict[str, Any]] = []
    failures: list[dict[str, Any]] = []

    if total:
        print(f"Fetching fault info for {total} addresses...", file=sys.stderr)

    started_at = time.monotonic()
    last_progress_update = 0.0

    for index, row in enumerate(rows, start=1):
        address_id = str(row.get("addressId", "")).strip()
        if not address_id:
            failures.append(
                {
                    "row": index,
                    "error": "Missing addressId",
                    "input": row,
                }
            )
            now = time.monotonic()
            if (now - last_progress_update) >= 0.2 or index == total:
                print(f"\r{render_progress(index, total, started_at)}", end="", file=sys.stderr, flush=True)
                last_progress_update = now
            continue

        try:
            fault_infos = fetch_fault_info(address_id, args.api_key, args.timeout)
            statuses.append(
                {
                    "row": index,
                    "addressId": address_id,
                    "input": row,
                    "faultCount": len(fault_infos),
                    "faultInfos": fault_infos,
                }
            )
        except error.HTTPError as exc:
            failures.append(
                {
                    "row": index,
                    "addressId": address_id,
                    "status": exc.code,
                    "error": exc.read().decode("utf-8", errors="replace"),
                    "input": row,
                }
            )
        except Exception as exc:  # noqa: BLE001
            failures.append(
                {
                    "row": index,
                    "addressId": address_id,
                    "error": str(exc),
                    "input": row,
                }
            )

        now = time.monotonic()
        if (now - last_progress_update) >= 0.2 or index == total:
            print(f"\r{render_progress(index, total, started_at)}", end="", file=sys.stderr, flush=True)
            last_progress_update = now

    if total:
        print(file=sys.stderr)

    output = {
        "source": str(input_path),
        "statusCount": len(statuses),
        "failureCount": len(failures),
        "statuses": statuses,
        "failures": failures,
    }

    output_path.write_text(json.dumps(output, indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"Wrote {len(statuses)} status rows to {output_path}")
    if failures:
        print(f"{len(failures)} rows failed; inspect {output_path} for details", file=sys.stderr)

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
