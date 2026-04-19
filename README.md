# Vodafone Address Validator

This script reads a file of addresses, sends each address to Vodafone's `validateAddress` endpoint, and writes the returned matches to a JSON file.

## Input formats

The script accepts:

* CSV or TSV with either a header row or positional columns
* JSON containing an array of address objects
* JSONL with one address object per line

Each address must provide:

* `zip`
* `city`
* `street`
* `streetNumber`

Optional:

* `nodeEnv`

## Usage

Run the validator:

```powershell
python .\validate_addresses.py .\addresses.csv
```

The script writes `addresses.validated.json` next to the input file unless you pass `--output`.

## Fault Status Lookup

Use the validated output to query Vodafone's `faultinfo` endpoint for each `addressId`.

```powershell
python .\fetch_fault_info.py .\nearby_addresses.validated.json --output .\nearby_addresses.faultinfo.json
```

The output JSON contains:

* `statuses`: one entry per input row with `faultInfos` (possibly empty)
* `failures`: rows where `addressId` is missing or the API call failed

## Output

The output JSON contains:

* `resolved`: flattened matches, including the original input fields plus `addressId`
* `failures`: rows that returned an error or no match

# Nearby Address Search

This project also includes a second script that finds OpenStreetMap addresses within a radius of a coordinate and writes them to CSV.

## Install with uv

Install the dependency set into the local `.venv`:

```powershell
uv sync
```

## Usage

Run the radius search with latitude, longitude, and radius in meters:

```powershell
uv run python .\find_addresses_within_radius.py 43.133154 14.576124 1000 --output nearby_addresses.csv
```

The output CSV includes the OSM element id, coordinates, address tags, and the distance from the center point.

## Web Dashboard

Run a minimal dashboard with an interactive map that colors addresses by fault count and shows fault details on click.

```powershell
python .\dashboard.py --fault-file .\nearby_addresses.faultinfo.json --addresses-file .\nearby_addresses.csv --port 8000
```

Then open `http://127.0.0.1:8000` in your browser.

Notes:

* The backend watches file modification times and reloads data automatically.
* The frontend polls the backend every few seconds, so updates in `nearby_addresses.faultinfo.json` are reflected without restarting.