"""Fetch DB timetable XML snapshots using explicitly configured credentials."""

import argparse
import hashlib
import json
import os
from datetime import UTC, datetime
from pathlib import Path

import requests


def snapshot(eva: str, root: Path) -> Path:
    if not eva.isdigit():
        raise ValueError("EVA station ID must be numeric")
    base = os.environ["DB_TIMETABLES_BASE_URL"].rstrip("/")
    if not base.startswith("https://"):
        raise ValueError("HTTPS required")
    response = requests.get(
        f"{base}/fchg/{eva}",
        headers={
            "DB-Client-Id": os.environ["DB_CLIENT_ID"],
            "DB-Api-Key": os.environ["DB_API_KEY"],
            "Accept": "application/xml",
        },
        timeout=30,
    )
    response.raise_for_status()
    now = datetime.now(UTC)
    folder = root / eva
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / (now.strftime("%Y%m%dT%H%M%S%fZ") + ".xml")
    path.write_bytes(response.content)
    path.with_suffix(".json").write_text(
        json.dumps(
            {
                "station_eva": eva,
                "observed_at": now.isoformat(),
                "sha256": hashlib.sha256(response.content).hexdigest(),
                "source": "DB timetable changes",
                "endpoint": "fchg",
            },
            indent=2,
        )
    )
    return path


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("eva")
    parser.add_argument("--root", type=Path, default=Path("data/raw"))
    args = parser.parse_args()
    print(snapshot(args.eva, args.root))
