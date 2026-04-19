#!/usr/bin/env python3

from __future__ import annotations

import argparse
import csv
import json
import sys
import time
from dataclasses import dataclass, asdict
from pathlib import Path
from typing import Any
from urllib import error, request


API_URL = "https://eu3.api.vodafone.com/netassistant/v1/validateAddress"
API_KEY = "zLvy7xI46oZmfXjdzcEqClChiaS3pTcL"


@dataclass
class AddressInput:
    zip: str
    city: str
    street: str
    streetNumber: str
    nodeEnv: Any = None

    def to_payload(self) -> dict[str, Any]:
        return asdict(self)


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Validate addresses against the Vodafone netassistant API and save the results to a JSON file."
    )
    parser.add_argument("input_file", help="CSV, JSON, or JSONL file containing addresses")
    parser.add_argument(
        "--output",
        help="Output JSON file path. Defaults to <input-stem>.validated.json",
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


def normalize_key(value: str) -> str:
    return value.strip().lower().replace("_", "").replace(" ", "")


def read_addresses(path: Path) -> list[AddressInput]:
    suffix = path.suffix.lower()
    if suffix == ".json":
        return read_json_addresses(path)
    if suffix == ".jsonl":
        return read_jsonl_addresses(path)
    return read_delimited_addresses(path)


def read_json_addresses(path: Path) -> list[AddressInput]:
    data = json.loads(path.read_text(encoding="utf-8"))
    if isinstance(data, dict):
        data = data.get("addresses", data.get("items", data.get("rows", [])))
    if not isinstance(data, list):
        raise ValueError("JSON input must be a list of address objects or an object with an addresses array")
    addresses: list[AddressInput] = []
    for index, item in enumerate(data, start=1):
        try:
            addresses.append(coerce_address(item, index))
        except ValueError as exc:
            print(f"Skipping invalid row {index}: {exc}", file=sys.stderr)
    return addresses


def read_jsonl_addresses(path: Path) -> list[AddressInput]:
    addresses: list[AddressInput] = []
    for index, line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
        line = line.strip()
        if not line:
            continue
        try:
            addresses.append(coerce_address(json.loads(line), index))
        except ValueError as exc:
            print(f"Skipping invalid row {index}: {exc}", file=sys.stderr)
    return addresses


def read_delimited_addresses(path: Path) -> list[AddressInput]:
    raw_text = path.read_text(encoding="utf-8-sig")
    sample = raw_text[:4096]
    try:
        dialect = csv.Sniffer().sniff(sample, delimiters=",;\t|")
    except csv.Error:
        dialect = csv.get_dialect("excel")

    rows = [row for row in csv.reader(raw_text.splitlines(), dialect) if any(cell.strip() for cell in row)]
    if not rows:
        return []

    if looks_like_header(rows[0]):
        header_map = {normalize_key(name): index for index, name in enumerate(rows[0])}
        addresses: list[AddressInput] = []
        for row_index, row in enumerate(rows[1:], start=2):
            if not any(cell.strip() for cell in row):
                continue
            payload = {
                "zip": value_from_row(row, header_map, ["zip", "postalcode", "postcode", "post code", "plz"]),
                "city": value_from_row(row, header_map, ["city", "town"]),
                "street": value_from_row(row, header_map, ["street", "road", "address"]),
                "streetNumber": value_from_row(row, header_map, ["streetnumber", "housenumber", "number"]),
                "nodeEnv": value_from_row(row, header_map, ["nodeenv", "node_env"]),
            }
            try:
                addresses.append(coerce_address(payload, row_index))
            except ValueError as exc:
                print(f"Skipping invalid row {row_index}: {exc}", file=sys.stderr)
        return addresses

    addresses = []
    for row_index, row in enumerate(rows, start=1):
        if len(row) < 4:
            raise ValueError(
                f"Row {row_index} in {path.name} must contain at least zip, city, street, and streetNumber"
            )
        payload = {
            "zip": row[0],
            "city": row[1],
            "street": row[2],
            "streetNumber": row[3],
            "nodeEnv": row[4] if len(row) > 4 else None,
        }
        try:
            addresses.append(coerce_address(payload, row_index))
        except ValueError as exc:
            print(f"Skipping invalid row {row_index}: {exc}", file=sys.stderr)
    return addresses


def looks_like_header(row: list[str]) -> bool:
    normalized = {normalize_key(cell) for cell in row}
    required_matches = {"zip", "city", "street", "streetnumber"}
    return len(normalized & required_matches) >= 2


def value_from_row(row: list[str], header_map: dict[str, int], aliases: list[str]) -> str | None:
    for alias in aliases:
        index = header_map.get(alias)
        if index is not None and index < len(row):
            value = row[index].strip()
            return value if value else None
    return None


def coerce_address(item: Any, row_index: int) -> AddressInput:
    if not isinstance(item, dict):
        raise ValueError(f"Row {row_index} must be a JSON object or delimited record")

    normalized = {normalize_key(str(key)): value for key, value in item.items()}
    zip_value = (
        normalized.get("zip")
        or normalized.get("postalcode")
        or normalized.get("postcode")
        or normalized.get("post code")
        or normalized.get("plz")
    )
    city_value = normalized.get("city") or normalized.get("town")
    street_value = normalized.get("street") or normalized.get("road") or normalized.get("address")
    street_number_value = (
        normalized.get("streetnumber") or normalized.get("housenumber") or normalized.get("number")
    )
    node_env_value = normalized.get("nodeenv") or normalized.get("node_env")

    missing = [
        name
        for name, value in (
            ("zip", zip_value),
            ("city", city_value),
            ("street", street_value),
            ("streetNumber", street_number_value),
        )
        if value in (None, "")
    ]
    if missing:
        raise ValueError(f"Row {row_index} is missing required fields: {', '.join(missing)}")

    return AddressInput(
        zip=str(zip_value).strip(),
        city=str(city_value).strip(),
        street=str(street_value).strip(),
        streetNumber=str(street_number_value).strip(),
        nodeEnv=node_env_value,
    )


def validate_address(address: AddressInput, api_key: str, timeout: float) -> list[dict[str, Any]]:
    payload = json.dumps(address.to_payload()).encode("utf-8")
    headers = {
        "accept": "application/json, text/plain, */*",
        "content-type": "application/json",
        "origin": "https://www.vodafone.de",
        "referer": "https://www.vodafone.de/",
        "skip-general-error": "true",
        "user-agent": (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
            "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/147.0.0.0 Safari/537.36"
        ),
        "vf-country-code": "DE",
        "x-apikey": api_key,
    }
    req = request.Request(API_URL, data=payload, headers=headers, method="POST")
    with request.urlopen(req, timeout=timeout) as response:
        data = response.read().decode("utf-8")
    parsed = json.loads(data)
    if isinstance(parsed, list):
        return parsed
    if isinstance(parsed, dict):
        return [parsed]
    raise ValueError("Unexpected API response shape")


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


def main() -> int:
    args = parse_args()
    if not args.api_key:
        print("Missing API key. Pass --api-key or set VF_API_KEY.", file=sys.stderr)
        return 2

    input_path = Path(args.input_file)
    output_path = Path(args.output) if args.output else input_path.with_name(f"{input_path.stem}.validated.json")

    addresses = read_addresses(input_path)
    resolved: list[dict[str, Any]] = []
    failures: list[dict[str, Any]] = []
    total_addresses = len(addresses)

    if total_addresses == 0:
        print("No valid addresses found in input.", file=sys.stderr)
    else:
        print(f"Validating {total_addresses} addresses...", file=sys.stderr)

    started_at = time.monotonic()
    last_progress_update = 0.0

    for index, address in enumerate(addresses, start=1):
        try:
            matches = validate_address(address, args.api_key, args.timeout)
        except error.HTTPError as exc:
            failures.append(
                {
                    "row": index,
                    "input": address.to_payload(),
                    "status": exc.code,
                    "error": exc.read().decode("utf-8", errors="replace"),
                }
            )
            continue
        except Exception as exc:  # noqa: BLE001
            failures.append(
                {
                    "row": index,
                    "input": address.to_payload(),
                    "error": str(exc),
                }
            )
            continue

        if not matches:
            failures.append({"row": index, "input": address.to_payload(), "error": "No address match returned"})
            continue

        for match in matches:
            if isinstance(match, dict):
                resolved.append({**address.to_payload(), **match})
            else:
                resolved.append({**address.to_payload(), "result": match})

        now = time.monotonic()
        if (now - last_progress_update) >= 0.2 or index == total_addresses:
            print(f"\r{render_progress(index, total_addresses, started_at)}", end="", file=sys.stderr, flush=True)
            last_progress_update = now

    if total_addresses:
        print(file=sys.stderr)

    output = {
        "source": str(input_path),
        "resolvedCount": len(resolved),
        "failureCount": len(failures),
        "resolved": resolved,
        "failures": failures,
    }
    output_path.write_text(json.dumps(output, indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"Wrote {len(resolved)} resolved addresses to {output_path}")
    if failures:
        print(f"{len(failures)} rows failed; inspect {output_path} for details", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())