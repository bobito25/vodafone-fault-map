#!/usr/bin/env python3

from __future__ import annotations

import argparse
import csv
import difflib
import html
import json
import re
import threading
import unicodedata
from dataclasses import dataclass
from http import HTTPStatus
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description=(
            "Run a minimal web dashboard for nearby_addresses.faultinfo.json with an interactive map "
            "and live updates when source files change."
        )
    )
    parser.add_argument(
        "--fault-file",
        default="nearby_addresses.faultinfo.json",
        help="Path to fault info JSON file (default: nearby_addresses.faultinfo.json)",
    )
    parser.add_argument(
        "--addresses-file",
        default="nearby_addresses.csv",
        help="Path to nearby addresses CSV file with lat/lon (default: nearby_addresses.csv)",
    )
    parser.add_argument("--host", default="127.0.0.1", help="Host to bind (default: 127.0.0.1)")
    parser.add_argument("--port", type=int, default=8000, help="Port to bind (default: 8000)")
    return parser.parse_args()


def normalize_text(value: str) -> str:
    text = unicodedata.normalize("NFKD", value or "")
    text = text.encode("ascii", "ignore").decode("ascii")
    text = text.lower()
    text = text.replace("strasse", "str")
    text = text.replace("str.", "str")
    text = text.replace("str ", "str")
    text = re.sub(r"[^a-z0-9]+", " ", text)
    return re.sub(r"\s+", " ", text).strip()


def normalize_number(value: str) -> str:
    return normalize_text(value).replace(" ", "")


def address_key(zip_code: str, city: str, street: str, house_number: str) -> tuple[str, str, str, str]:
    return (
        normalize_text(zip_code),
        normalize_text(city),
        normalize_text(street),
        normalize_number(house_number),
    )


def loose_address_key(zip_code: str, city: str, house_number: str) -> tuple[str, str, str]:
    return (
        normalize_text(zip_code),
        normalize_text(city),
        normalize_number(house_number),
    )


def strip_html(value: str) -> str:
    without_tags = re.sub(r"<[^>]+>", "", value or "")
    return html.unescape(without_tags).strip()


@dataclass
class DataSnapshot:
    version: str
    items: list[dict[str, Any]]
    stats: dict[str, Any]


class DataStore:
    def __init__(self, fault_file: Path, addresses_file: Path, updater_status_file: Path):
        self.fault_file = fault_file
        self.addresses_file = addresses_file
        self.updater_status_file = updater_status_file
        self._lock = threading.Lock()
        self._snapshot = DataSnapshot(version="", items=[], stats={"total": 0, "withFault": 0, "withoutFault": 0, "unmapped": 0})

    def get_snapshot(self) -> DataSnapshot:
        with self._lock:
            mtime_fault = self._mtime(self.fault_file)
            mtime_addr = self._mtime(self.addresses_file)
            version = f"{mtime_fault}:{mtime_addr}"
            if version != self._snapshot.version:
                self._snapshot = self._load(version)
            return self._snapshot

    @staticmethod
    def _mtime(path: Path) -> int:
        try:
            return int(path.stat().st_mtime_ns)
        except FileNotFoundError:
            return 0

    def _load(self, version: str) -> DataSnapshot:
        fault_data = self._load_faults()
        strict_coords, loose_coords = self._load_coordinates()

        statuses = fault_data.get("statuses", []) if isinstance(fault_data, dict) else []
        items: list[dict[str, Any]] = []
        seen: set[tuple[str, str, str, str, str]] = set()
        unmapped = 0

        for status in statuses:
            if not isinstance(status, dict):
                continue
            row_input = status.get("input", {})
            if not isinstance(row_input, dict):
                continue

            key = address_key(
                str(row_input.get("zip", "")),
                str(row_input.get("city", "")),
                str(row_input.get("street", "")),
                str(row_input.get("streetNumber", "")),
            )
            loose_key = loose_address_key(
                str(row_input.get("zip", "")),
                str(row_input.get("city", "")),
                str(row_input.get("streetNumber", "")),
            )
            coord = self._pick_coordinate(
                strict_coords,
                loose_coords,
                key,
                loose_key,
                normalize_text(str(row_input.get("street", ""))),
            )
            if not coord:
                unmapped += 1
                continue

            address_id = str(status.get("addressId", ""))
            dedupe = (address_id, key[0], key[1], key[2], key[3])
            if dedupe in seen:
                continue
            seen.add(dedupe)

            fault_infos = status.get("faultInfos", [])
            if not isinstance(fault_infos, list):
                fault_infos = []

            faults: list[dict[str, str]] = []
            for fault in fault_infos:
                if not isinstance(fault, dict):
                    continue
                faults.append(
                    {
                        "faultId": str(fault.get("faultId", "")),
                        "category": str(fault.get("category", "")),
                        "serviceType": str(fault.get("serviceType", "")),
                        "affectedServices": str(fault.get("affectedServices", "")),
                        "description": strip_html(str(fault.get("description", ""))),
                        "text": strip_html(str(fault.get("text", ""))),
                    }
                )

            fault_count = len(faults)
            items.append(
                {
                    "addressId": address_id,
                    "label": f"{row_input.get('street', '')} {row_input.get('streetNumber', '')}, {row_input.get('zip', '')} {row_input.get('city', '')}".strip(),
                    "street": str(row_input.get("street", "")),
                    "streetNumber": str(row_input.get("streetNumber", "")),
                    "zip": str(row_input.get("zip", "")),
                    "city": str(row_input.get("city", "")),
                    "lat": coord["lat"],
                    "lon": coord["lon"],
                    "faultCount": fault_count,
                    "faults": faults,
                }
            )

        with_fault = sum(1 for item in items if item["faultCount"] > 0)
        stats = {
            "total": len(items),
            "withFault": with_fault,
            "withoutFault": len(items) - with_fault,
            "unmapped": unmapped,
        }

        return DataSnapshot(version=version, items=items, stats=stats)

    def _load_faults(self) -> dict[str, Any]:
        if not self.fault_file.exists():
            return {"statuses": []}
        try:
            return json.loads(self.fault_file.read_text(encoding="utf-8"))
        except Exception:
            return {"statuses": []}

    def get_health(self) -> dict[str, Any]:
        status = self._load_updater_status()
        return {
            "faultFile": str(self.fault_file),
            "addressesFile": str(self.addresses_file),
            "updaterStatusFile": str(self.updater_status_file),
            "faultFileMtimeNs": self._mtime(self.fault_file),
            "addressesFileMtimeNs": self._mtime(self.addresses_file),
            "updater": status,
        }

    def _load_updater_status(self) -> dict[str, Any]:
        if not self.updater_status_file.exists():
            return {
                "ok": None,
                "message": "No updater status file yet. Wait for first updater run.",
            }
        try:
            parsed = json.loads(self.updater_status_file.read_text(encoding="utf-8"))
            if isinstance(parsed, dict):
                return parsed
        except Exception as exc:  # noqa: BLE001
            return {
                "ok": False,
                "message": f"Failed to parse updater status file: {exc}",
            }
        return {
            "ok": False,
            "message": "Unexpected updater status file shape.",
        }

    @staticmethod
    def _pick_coordinate(
        strict_coords: dict[tuple[str, str, str, str], dict[str, float]],
        loose_coords: dict[tuple[str, str, str], list[dict[str, Any]]],
        strict_key: tuple[str, str, str, str],
        fallback_key: tuple[str, str, str],
        target_street: str,
    ) -> dict[str, float] | None:
        exact = strict_coords.get(strict_key)
        if exact:
            return exact

        candidates = loose_coords.get(fallback_key, [])
        if not candidates:
            return None

        best: dict[str, Any] | None = None
        best_score = -1.0
        for candidate in candidates:
            score = difflib.SequenceMatcher(None, target_street, candidate["street"]).ratio()
            if score > best_score:
                best = candidate
                best_score = score

        if not best:
            return None
        return {"lat": float(best["lat"]), "lon": float(best["lon"]), "distance": float(best["distance"])}

    def _load_coordinates(
        self,
    ) -> tuple[
        dict[tuple[str, str, str, str], dict[str, float]],
        dict[tuple[str, str, str], list[dict[str, Any]]],
    ]:
        if not self.addresses_file.exists():
            return {}, {}

        strict_points: dict[tuple[str, str, str, str], dict[str, float]] = {}
        loose_points: dict[tuple[str, str, str], list[dict[str, Any]]] = {}
        with self.addresses_file.open("r", encoding="utf-8", newline="") as handle:
            reader = csv.DictReader(handle)
            for row in reader:
                try:
                    lat = float(row.get("lat", ""))
                    lon = float(row.get("lon", ""))
                    distance = float(row.get("distance_m", "nan"))
                except ValueError:
                    continue

                key = address_key(
                    str(row.get("postcode", "")),
                    str(row.get("city", "")),
                    str(row.get("street", "")),
                    str(row.get("housenumber", "")),
                )
                existing = strict_points.get(key)
                if existing is None or distance < existing["distance"]:
                    strict_points[key] = {"lat": lat, "lon": lon, "distance": distance}

                lk = loose_address_key(
                    str(row.get("postcode", "")),
                    str(row.get("city", "")),
                    str(row.get("housenumber", "")),
                )
                candidate = {
                    "lat": lat,
                    "lon": lon,
                    "distance": distance,
                    "street": normalize_text(str(row.get("street", ""))),
                }
                loose_points.setdefault(lk, []).append(candidate)

        for key, candidates in loose_points.items():
            candidates.sort(key=lambda item: item["distance"])
            unique: list[dict[str, Any]] = []
            seen_street: set[str] = set()
            for candidate in candidates:
                street = candidate["street"]
                if street in seen_street:
                    continue
                seen_street.add(street)
                unique.append(candidate)
            loose_points[key] = unique

        return strict_points, loose_points


class DashboardHandler(SimpleHTTPRequestHandler):
    store: DataStore

    def __init__(self, *args: Any, directory: str | None = None, **kwargs: Any):
        super().__init__(*args, directory=directory, **kwargs)

    def do_GET(self) -> None:  # noqa: N802
        if self.path == "/api/data":
            snapshot = self.store.get_snapshot()
            payload = {
                "version": snapshot.version,
                "items": snapshot.items,
                "stats": snapshot.stats,
            }
            body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            self.send_response(HTTPStatus.OK)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return

        if self.path == "/api/health":
            payload = self.store.get_health()
            body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            self.send_response(HTTPStatus.OK)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return

        if self.path in ("/", "/index.html"):
            self.path = "/index.html"

        return super().do_GET()


def main() -> int:
    args = parse_args()
    root = Path(__file__).resolve().parent
    web_dir = root / "web"

    store = DataStore(
        fault_file=(root / args.fault_file).resolve(),
        addresses_file=(root / args.addresses_file).resolve(),
        updater_status_file=(root / "nearby_addresses.faultupdater.status.json").resolve(),
    )

    handler_class = DashboardHandler
    handler_class.store = store

    server = ThreadingHTTPServer((args.host, args.port), lambda *a, **kw: handler_class(*a, directory=str(web_dir), **kw))

    print(f"Dashboard running at http://{args.host}:{args.port}")
    print(f"Watching fault file: {store.fault_file}")
    print(f"Watching addresses file: {store.addresses_file}")

    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nShutting down...")
    finally:
        server.server_close()

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
