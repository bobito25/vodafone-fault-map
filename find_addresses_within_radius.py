#!/usr/bin/env python3

from __future__ import annotations

import argparse
import csv
import sys
import time
from math import cos, radians, sqrt
from dataclasses import dataclass, asdict
from pathlib import Path
from typing import Any
from urllib.error import HTTPError
from urllib.request import Request, urlopen

import overpy


@dataclass
class AddressRow:
    osm_id: str
    osm_type: str
    lat: float
    lon: float
    name: str
    housenumber: str
    street: str
    city: str
    postcode: str
    country: str
    distance_m: float
    tags: dict[str, Any]

    def to_csv_row(self) -> dict[str, Any]:
        data = asdict(self)
        data["tags"] = _stringify_tags(self.tags)
        return data


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Find address-tagged OpenStreetMap features within a radius of a coordinate and write them to CSV."
    )
    parser.add_argument("latitude", type=float, help="Center latitude")
    parser.add_argument("longitude", type=float, help="Center longitude")
    parser.add_argument("radius_m", type=int, help="Search radius in meters")
    parser.add_argument(
        "--output",
        default="addresses_within_radius.csv",
        help="Output CSV file path",
    )
    parser.add_argument(
        "--country",
        default="DE",
        help="Optional country filter written to the CSV output (default: DE)",
    )
    return parser.parse_args()


def build_query(lat: float, lon: float, radius_m: int) -> str:
    return f"""
[out:json][timeout:60];
(
    nwr(around:{radius_m},{lat},{lon})["addr:housenumber"];
    nwr(around:{radius_m},{lat},{lon})["addr:street"];
);
out center tags;
""".strip()


def _stringify_tags(tags: dict[str, Any]) -> str:
    return "; ".join(f"{key}={value}" for key, value in sorted(tags.items()))


def _pick_center(element: Any) -> tuple[float, float]:
    if getattr(element, "center_lat", None) is not None and getattr(element, "center_lon", None) is not None:
        return float(element.center_lat), float(element.center_lon)
    return float(element.lat), float(element.lon)


def _pick_name(tags: dict[str, str]) -> str:
    for key in ("addr:housename", "name", "official_name"):
        value = tags.get(key)
        if value:
            return value
    return ""


def _pick_tag(tags: dict[str, str], *keys: str) -> str:
    for key in keys:
        value = tags.get(key)
        if value:
            return value
    return ""


def _query_overpass(query: str) -> overpy.Result:
    endpoints = [
        "https://overpass-api.de/api/interpreter",
        "https://overpass.kumi.systems/api/interpreter",
        "https://overpass.openstreetmap.ru/api/interpreter",
    ]
    payload = query.encode("utf-8")
    errors: list[str] = []

    for endpoint in endpoints:
        api = overpy.Overpass(url=endpoint)
        for attempt in range(2):
            request = Request(
                endpoint,
                data=payload,
                method="POST",
                headers={
                    "Accept": "application/json, text/plain, */*",
                    "Content-Type": "text/plain; charset=utf-8",
                    "User-Agent": "vodafone_map/1.0",
                },
            )
            try:
                with urlopen(request, timeout=90) as response:
                    body = response.read()
                return api.parse_json(body)
            except HTTPError as exc:
                details = exc.read(200).decode("utf-8", errors="replace").replace("\n", " ").strip()
                if exc.code in (429, 504) and attempt == 0:
                    time.sleep(1.5)
                    continue
                errors.append(f"{endpoint} -> HTTP {exc.code}: {details}")
                break
            except Exception as exc:  # noqa: BLE001
                errors.append(f"{endpoint} -> {exc}")
                break

    joined = "\n".join(f"- {error}" for error in errors)
    raise RuntimeError(f"All Overpass endpoints failed:\n{joined}")


def _result_elements(result: overpy.Result) -> list[Any]:
    return list(result.nodes) + list(result.ways) + list(result.relations)


def _offset_lat_lon(lat: float, lon: float, dx_m: float, dy_m: float) -> tuple[float, float]:
    meters_per_degree_lat = 111_320.0
    lat_out = lat + (dy_m / meters_per_degree_lat)
    lon_scale = meters_per_degree_lat * max(cos(radians(lat)), 1e-6)
    lon_out = lon + (dx_m / lon_scale)
    return lat_out, lon_out


def _query_overpass_chunked(lat: float, lon: float, radius_m: int, chunk_radius_m: int = 100) -> list[Any]:
    spacing = int(chunk_radius_m * sqrt(2))
    if spacing <= 0:
        spacing = chunk_radius_m

    unique: dict[tuple[str, int], Any] = {}
    failures = 0
    total = 0

    for dx in range(-radius_m, radius_m + 1, spacing):
        for dy in range(-radius_m, radius_m + 1, spacing):
            if (dx * dx + dy * dy) > (radius_m + chunk_radius_m) ** 2:
                continue

            query_lat, query_lon = _offset_lat_lon(lat, lon, dx, dy)
            total += 1
            try:
                result = _query_overpass(build_query(query_lat, query_lon, chunk_radius_m))
            except RuntimeError:
                failures += 1
                continue

            for element in _result_elements(result):
                key = (element.__class__.__name__, int(element.id))
                unique[key] = element

    if not unique:
        raise RuntimeError(f"Chunked Overpass fallback failed ({failures}/{total} subqueries failed)")
    return list(unique.values())


def fetch_addresses(lat: float, lon: float, radius_m: int, country: str) -> list[AddressRow]:
    elements: list[Any]
    try:
        result = _query_overpass(build_query(lat, lon, radius_m))
        elements = _result_elements(result)
    except RuntimeError:
        if radius_m <= 100:
            raise
        elements = _query_overpass_chunked(lat, lon, radius_m, chunk_radius_m=100)

    rows: list[AddressRow] = []

    for element in elements:
        tags = element.tags or {}
        if not (tags.get("addr:housenumber") or tags.get("addr:street")):
            continue

        center_lat, center_lon = _pick_center(element)
        distance_m = _haversine_m(lat, lon, center_lat, center_lon)
        if distance_m > radius_m:
            continue
        rows.append(
            AddressRow(
                osm_id=str(element.id),
                osm_type=element.__class__.__name__.replace("Result", "").lower(),
                lat=center_lat,
                lon=center_lon,
                name=_pick_name(tags),
                housenumber=_pick_tag(tags, "addr:housenumber"),
                street=_pick_tag(tags, "addr:street"),
                city=_pick_tag(tags, "addr:city", "addr:suburb", "addr:hamlet", "addr:town"),
                postcode=_pick_tag(tags, "addr:postcode"),
                country=country,
                distance_m=round(distance_m, 1),
                tags=tags,
            )
        )

    rows.sort(key=lambda row: (row.distance_m, row.street, row.housenumber, row.osm_type, row.osm_id))
    return rows


def _haversine_m(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    from math import asin, cos, radians, sin, sqrt

    earth_radius_m = 6_371_000.0
    d_lat = radians(lat2 - lat1)
    d_lon = radians(lon2 - lon1)
    lat1_rad = radians(lat1)
    lat2_rad = radians(lat2)
    a = sin(d_lat / 2) ** 2 + cos(lat1_rad) * cos(lat2_rad) * sin(d_lon / 2) ** 2
    return 2 * earth_radius_m * asin(sqrt(a))


def write_csv(path: Path, rows: list[AddressRow]) -> None:
    fieldnames = [
        "osm_id",
        "osm_type",
        "lat",
        "lon",
        "name",
        "housenumber",
        "street",
        "city",
        "postcode",
        "country",
        "distance_m",
        "tags",
    ]
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=fieldnames)
        writer.writeheader()
        for row in rows:
            writer.writerow(row.to_csv_row())


def main() -> int:
    args = parse_args()
    try:
        rows = fetch_addresses(args.latitude, args.longitude, args.radius_m, args.country)
    except Exception as exc:  # noqa: BLE001
        print(f"Failed to fetch addresses: {exc}", file=sys.stderr)
        return 1

    output_path = Path(args.output)
    write_csv(output_path, rows)
    print(f"Wrote {len(rows)} addresses to {output_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
