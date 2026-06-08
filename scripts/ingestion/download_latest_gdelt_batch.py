import hashlib
import json
import os
import re
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlparse

import requests


GDELT_LASTUPDATE_URL = os.getenv(
    "GDELT_LASTUPDATE_URL",
    "http://data.gdeltproject.org/gdeltv2/lastupdate.txt",
)

RAW_ROOT = Path(os.getenv("RAW_ROOT", "data/raw/gdelt_v2"))
MANIFEST_PATH = Path(os.getenv("MANIFEST_PATH", "manifests/raw_file_manifest.jsonl"))
REQUEST_TIMEOUT_SECONDS = int(os.getenv("REQUEST_TIMEOUT_SECONDS", "60"))


def detect_source_name(filename: str) -> str:
    if filename.endswith(".export.CSV.zip"):
        return "events"
    if filename.endswith(".mentions.CSV.zip"):
        return "mentions"
    if filename.endswith(".gkg.csv.zip"):
        return "gkg"
    return "unknown"


def extract_batch_ts(filename: str) -> datetime:
    match = re.match(r"^(\d{14})\.", filename)
    if not match:
        raise ValueError(f"Cannot extract batch timestamp from filename: {filename}")

    return datetime.strptime(match.group(1), "%Y%m%d%H%M%S").replace(tzinfo=timezone.utc)


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def download_file(url: str, target_path: Path) -> dict:
    target_path.parent.mkdir(parents=True, exist_ok=True)

    response = requests.get(url, timeout=REQUEST_TIMEOUT_SECONDS)
    response.raise_for_status()

    tmp_path = target_path.with_suffix(target_path.suffix + ".tmp")
    tmp_path.write_bytes(response.content)
    tmp_path.replace(target_path)

    return {
        "file_size_bytes": target_path.stat().st_size,
        "sha256": sha256_file(target_path),
    }


def main() -> None:
    run_started_at = datetime.now(timezone.utc).isoformat()

    print(f"Reading GDELT last update list: {GDELT_LASTUPDATE_URL}")
    response = requests.get(GDELT_LASTUPDATE_URL, timeout=REQUEST_TIMEOUT_SECONDS)
    response.raise_for_status()

    lines = [line.strip() for line in response.text.splitlines() if line.strip()]
    if not lines:
        raise RuntimeError("GDELT lastupdate.txt is empty")

    MANIFEST_PATH.parent.mkdir(parents=True, exist_ok=True)

    manifest_records = []

    for line in lines:
        parts = line.split()
        source_url = parts[-1]

        filename = Path(urlparse(source_url).path).name
        source_name = detect_source_name(filename)

        if source_name == "unknown":
            print(f"Skipping unknown GDELT file type: {filename}")
            continue

        batch_ts = extract_batch_ts(filename)

        target_path = (
            RAW_ROOT
            / f"source={source_name}"
            / f"source_date={batch_ts:%Y-%m-%d}"
            / f"source_hour={batch_ts:%H}"
            / filename
        )

        if target_path.exists():
            print(f"Already exists, skipping download: {target_path}")
            file_meta = {
                "file_size_bytes": target_path.stat().st_size,
                "sha256": sha256_file(target_path),
            }
            status = "already_exists"
        else:
            print(f"Downloading {source_name}: {source_url}")
            file_meta = download_file(source_url, target_path)
            status = "downloaded"

        record = {
            "run_started_at": run_started_at,
            "source_system": "gdelt",
            "source_name": source_name,
            "batch_ts_utc": batch_ts.isoformat(),
            "source_url": source_url,
            "raw_path": str(target_path),
            "file_name": filename,
            "file_size_bytes": file_meta["file_size_bytes"],
            "sha256": file_meta["sha256"],
            "status": status,
            "loaded_at": datetime.now(timezone.utc).isoformat(),
        }

        manifest_records.append(record)

    with MANIFEST_PATH.open("a", encoding="utf-8") as f:
        for record in manifest_records:
            f.write(json.dumps(record, ensure_ascii=False) + "\n")

    print()
    print("Downloaded/registered files:")
    for record in manifest_records:
        print(
            f"- {record['source_name']}: "
            f"{record['raw_path']} "
            f"({record['file_size_bytes']} bytes, {record['status']})"
        )

    print()
    print(f"Manifest appended: {MANIFEST_PATH}")


if __name__ == "__main__":
    main()