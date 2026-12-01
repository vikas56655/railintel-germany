"""Fetch hourly historical weather for the configured pilot points."""
import argparse
import csv
import hashlib
import json
from datetime import date, datetime, timezone
from pathlib import Path
import requests

FIELDS=("temperature_2m","precipitation","snowfall","wind_speed_10m","wind_gusts_10m")
def fetch(station, start, end, root):
    if date.fromisoformat(start)>date.fromisoformat(end):
        raise ValueError("Start must precede end")
    params=dict(latitude=station["latitude"],longitude=station["longitude"],
        start_date=start,end_date=end,hourly=",".join(FIELDS),timezone="UTC")
    response=requests.get("https://archive-api.open-meteo.com/v1/archive",params=params,timeout=60)
    response.raise_for_status()
    payload=response.json()
    hourly=payload["hourly"]
    times=hourly["time"]
    if not times or any(len(hourly[k])!=len(times) for k in FIELDS):
        raise ValueError("Incomplete hourly arrays")
    stamp=datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
    folder=root / stamp / station["station_name"].replace(" ","_")
    folder.mkdir(parents=True,exist_ok=False)
    (folder/"response.json").write_bytes(response.content)
    (folder/"manifest.json").write_text(json.dumps({"source":"Open-Meteo historical reanalysis",
        "params":params,"retrieved_at":stamp,"sha256":hashlib.sha256(response.content).hexdigest(),
        "units":payload.get("hourly_units",{})},indent=2))
    with (folder/"hourly.csv").open("w",newline="") as f:
        writer=csv.writer(f)
        writer.writerow(["station_name","hour_utc",*FIELDS])
        for i,t in enumerate(times):
            writer.writerow([station["station_name"],t+"Z",*[hourly[k][i] for k in FIELDS]])
    return folder
def main():
    p=argparse.ArgumentParser()
    p.add_argument("start")
    p.add_argument("end")
    p.add_argument("--root",type=Path,default=Path("data/raw/weather"))
    args=p.parse_args()
    with Path("config/pilot_stations.csv").open() as f:
        for station in csv.DictReader(f):
            print(fetch(station,args.start,args.end,args.root))
if __name__=="__main__":
    main()
