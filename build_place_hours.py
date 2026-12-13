"""Build bounded, anonymous geographic tiles of regular U.S. business hours.
The directory is All The Places' weekly CC0 public release. No app requests or
user data are involved in generation. Only use a snapshot after a complete read.
"""
from datetime import datetime, timezone
import json
import math
from pathlib import Path
import re
import shutil
import tempfile
from urllib.request import Request, urlopen
import zipfile

ROOT = Path("place-hours")
INDEX = "https://data.alltheplaces.xyz/runs/latest.json"
VERSION = 1

def text(value, limit):
    if not isinstance(value, str) or len(value) > limit or "://" in value:
        return ""
    return " ".join(value.split())

def entry(obj):
    props = obj.get("properties") or {}
    geo = obj.get("geometry") or {}
    if geo.get("type") != "Point" or props.get("addr:country") not in ("US","USA","United States"):
        return None
    x, y = geo["coordinates"][:2]
    if not (18 <= y < 72 and -180 <= x < -64):
        return None
    name = text(props.get("name") or props.get("brand"),100)
    street = text(props.get("addr:street_address"),120)
    if not street:
        street = text(str(props.get("addr:housenumber","")) + " " + str(props.get("addr:street","")),120)
    phone = re.sub("[^0-9]", "", text(props.get("phone") or props.get("contact:phone"),28))
    if len(phone)==11 and phone.startswith("1"):
        phone = phone[1:]
    if len(phone)!=10 or phone.startswith(("800","833","844","855","866","877","888")):
        phone = ""
    hours = text(props.get("opening_hours"),290)
    if not (name and hours and (street or phone)):
        return None
    if not re.search(r"24/7|\d{1,2}:\d{2}", hours) or not re.fullmatch(r"[a-zA-Z0-9:,. +;/\-]+",hours):
        return None
    return (round(y*100000),round(x*100000),name,street,phone,hours)

def keys(lat,lon):
    # Small overlap avoids extra phone requests near the edge of a tile.
    for y in {math.floor((lat+d)/100000) for d in (-400,400)}:
        for x in {math.floor((lon+d)/100000) for d in (-900,900)}:
            yield f"{y}_{x}"

def read(url):
    r = urlopen(Request(url,headers={"User-Agent":"TravIR-place-hours/1.0"}),timeout=90)
    if r.geturl()!=url:
        raise ValueError("Unexpected directory redirect")
    return r

def refresh():
    with read(INDEX) as r:
        meta = json.loads(r.read(5000000))
    key = meta["run_id"]
    day = datetime.strptime(key,"%Y-%m-%d-%H-%M-%S").replace(tzinfo=timezone.utc)
    if not 0 <= (datetime.now(timezone.utc)-day).days <= 30:
        raise ValueError("Directory release outside freshness window")
    url = f"https://alltheplaces-data.openaddresses.io/runs/{key}/output.zip"
    size = int(meta["size_bytes"])
    if meta["output_url"] != url or not 100000000 <= size <= 6500000000:
        raise ValueError("Unexpected archive URL or size")
    last = ROOT / "coverage.json"
    old = json.loads(last.read_text()) if last.is_file() else {}
    if old.get("release")==key and old.get("version")==VERSION:
        print("Already current",key)
        return
    if old.get("release","") > key:
        raise ValueError("Refused a release rollback")
    with tempfile.TemporaryDirectory() as tmp:
        archive = Path(tmp)/"places.zip"
        with read(url) as response, archive.open("wb") as target:
            while data := response.read(1024*1024):
                if target.tell()+len(data)>size:
                    raise ValueError("Oversized archive")
                target.write(data)
        if archive.stat().st_size != size:
            raise ValueError("Incomplete download")
        print("Downloaded verified size",size,flush=True)
        bins = {}
        scanned = 0
        with zipfile.ZipFile(archive) as z:
            if sum(f.file_size for f in z.infolist()) > 75000000000:
                raise ValueError("Unexpected expanded size")
            for f in z.infolist():
                if not f.filename.endswith(".geojson"):
                    continue
                with z.open(f) as lines:
                    for raw in lines:
                        if b'"opening_hours"' not in raw or len(raw)>1000000 or b'"addr:country"' not in raw:
                            continue
                        if b'"US"' not in raw and b'"USA"' not in raw and b'"United States"' not in raw:
                            continue
                        try:
                            row = entry(json.loads(raw.strip().strip(b",")))
                        except (KeyError,ValueError,AttributeError,TypeError,OverflowError):
                            continue
                        if not row:
                            continue
                        scanned += 1
                        for tile in keys(*row[:2]):
                            bins.setdefault(tile,set()).add(row)
        print("Processed",scanned,"US listings in",len(bins),"tiles",flush=True)
        if scanned < max(50000,old.get("records",0)*0.70) or len(bins)<200:
            raise ValueError("Unusually incomplete snapshot, retaining previous tiles")
        out = Path(tmp)/"tiles"
        out.mkdir()
        for tile,rows in bins.items():
            b = json.dumps(sorted(rows),separators=(",",":"),ensure_ascii=False).encode("utf8")
            if len(b) > 4000000:
                raise ValueError("Oversized tile")
            (out/(tile+".json")).write_bytes(b)
        report = dict(version=VERSION,release=key,records=scanned,tiles=len(bins),
                      source="https://alltheplaces.xyz/",license="CC0",coverage="US")
        ROOT.mkdir(exist_ok=True)
        for f in ROOT.glob("*.json"):
            if re.fullmatch(r"[0-9]{2}_-[0-9]{2,3}", f.stem) and f.stem not in bins:
                f.unlink()
        for f in out.iterdir():
            shutil.copyfile(f,ROOT/f.name)
        last.write_text(json.dumps(report,sort_keys=True)+"\n")
        print(report)

if __name__=="__main__":
    refresh()
