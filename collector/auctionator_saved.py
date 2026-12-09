"""Pull auction prices from an Auctionator addon file into the repo.

Usage:
    python collector/auctionator_saved.py <path to Auctionator.lua> [realm]

The file lives at World of Warcraft\\_forever_\\WTF\\Account\\<ACCOUNT>\\SavedVariables\\Auctionator.lua.
Scan in game, then /reload so the game writes it. Realm defaults to "auctionator_realm" in config.json.

Only AUCTIONATOR_PRICE_DATABASE is read. Shopping lists, posting history, recent searches and
settings are ignored, and nothing about characters is kept.

The price database is CBOR stored in Lua strings. Each item key ("12359", or "gr:<itemId>:<n>"
for gear variants) maps to:
    m  lowest price seen in the most recent scan of that item (copper)
    l  {day: lowest price that day}     h  {day: highest lowest-price seen that day}
    a  {day: number listed}
Days count from 2020-01-01 (day 2533 = 2026-12-08), worked out from this file's newest day
lining up with its last scan time. Treat the dates as the game's local day.

Writes (merged with what is already there; a newer file wins):
  data/auctionator_latest.csv     one row per item: your most recent lowest price and listings
  data/auctionator_history.csv.gz one row per item per day: low, high, listed
"""
import csv
import gzip
import json
import os
import re
import struct
import sys
from datetime import date, datetime, timedelta, timezone

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA = os.path.join(ROOT, "data")
DAY0 = date(2020, 1, 1)
LATEST_FIELDS = ["key", "itemId", "variant", "minBuyout", "listed", "lastSeen", "savedAt"]
HIST_FIELDS = ["key", "itemId", "date", "low", "high", "listed", "savedAt"]


def lua_string(raw):
    """Decode one Lua string literal (bytes, quotes included) to bytes."""
    s, out, i = raw[1:-1], bytearray(), 0
    esc = {ord("n"): 10, ord("t"): 9, ord("r"): 13, ord("a"): 7, ord("b"): 8, ord("f"): 12, ord("v"): 11}
    while i < len(s):
        c = s[i]
        if c != 92:
            out.append(c); i += 1; continue
        n = s[i + 1]
        if 48 <= n <= 57:
            j = i + 1
            while j < len(s) and j < i + 4 and 48 <= s[j] <= 57:
                j += 1
            out.append(int(s[i + 1:j])); i = j
        else:
            out.append(esc.get(n, n)); i += 2
    return bytes(out)


def cbor(buf, pos=0):
    b = buf[pos]; pos += 1
    major, info = b >> 5, b & 31
    if info < 24:
        arg = info
    elif info in (24, 25, 26, 27):
        size = {24: 1, 25: 2, 26: 4, 27: 8}[info]
        arg = int.from_bytes(buf[pos:pos + size], "big"); pos += size
    else:
        raise ValueError(f"unsupported CBOR byte {b:#x}")
    if major == 0:
        return arg, pos
    if major == 1:
        return -1 - arg, pos
    if major in (2, 3):
        return buf[pos:pos + arg].decode("utf-8", "replace"), pos + arg
    if major == 4:
        out = []
        for _ in range(arg):
            v, pos = cbor(buf, pos); out.append(v)
        return out, pos
    if major == 5:
        out = {}
        for _ in range(arg):
            k, pos = cbor(buf, pos); v, pos = cbor(buf, pos); out[k] = v
        return out, pos
    if major == 7:
        if info == 26:
            return struct.unpack(">f", arg.to_bytes(4, "big"))[0], pos
        if info == 27:
            return struct.unpack(">d", arg.to_bytes(8, "big"))[0], pos
        return {20: False, 21: True, 22: None}.get(info), pos
    raise ValueError(f"unsupported CBOR major type {major}")


def price_db(raw, realm):
    """Return {item key: entry} for one realm from the file's bytes."""
    start = raw.index(b"AUCTIONATOR_PRICE_DATABASE = {")
    m = re.compile(rb'\n\["' + re.escape(realm.encode()) + rb'"\] = \{\r?\n').search(raw, start)
    if not m:
        realms = re.findall(rb'\n\["([^"]+)"\] = \{', raw[start:start + 2000])
        raise SystemExit(f"realm {realm!r} not in this file; it has {[r.decode() for r in realms]}")
    db, pos = {}, m.end()
    for line in raw[pos:].split(b"\n"):
        line = line.rstrip(b"\r")
        if not line.startswith(b'"'):
            break
        buf = lua_string(line.rstrip(b","))
        chunk, end = cbor(buf)
        if end != len(buf):
            raise ValueError("price database chunk did not decode cleanly")
        db.update(chunk)
    return {k: v for k, v in db.items() if isinstance(v, dict)}


def saved_at(raw):
    m = re.search(rb'\["TimeOfLastBrowseScan"\] = (\d+)', raw)
    if not m:
        raise SystemExit("no TimeOfLastBrowseScan in this file: run a scan in game, /reload, and upload again")
    return datetime.fromtimestamp(int(m.group(1)), timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def day_str(day):
    return (DAY0 + timedelta(days=int(day))).isoformat()


def split_key(key):
    parts = key.split(":")
    if parts[0] == "gr" and len(parts) >= 2:
        return parts[1], ":".join(parts[2:])
    return parts[0], ""


def main():
    if len(sys.argv) not in (2, 3):
        print(__doc__)
        return 2
    with open(os.path.join(ROOT, "config.json")) as f:
        realm = sys.argv[2] if len(sys.argv) == 3 else json.load(f).get("auctionator_realm", "RP Horde")
    with open(sys.argv[1], "rb") as f:
        raw = f.read()
    stamp = saved_at(raw)
    db = price_db(raw, realm)

    latest_path = os.path.join(DATA, "auctionator_latest.csv")
    latest = {}
    if os.path.exists(latest_path):
        with open(latest_path) as f:
            latest = {r["key"]: r for r in csv.DictReader(f)}
    hist_path = os.path.join(DATA, "auctionator_history.csv.gz")
    hist = {}
    if os.path.exists(hist_path):
        with gzip.open(hist_path, "rt") as f:
            hist = {(r["key"], r["date"]): r for r in csv.DictReader(f)}

    kept = skipped = 0
    for key, e in db.items():
        iid, variant = split_key(key)
        if not iid.isdigit():
            continue
        # an empty table is stored as an empty CBOR array, so normalize to dicts
        e = {f: (e.get(f) if isinstance(e.get(f), dict) else {}) for f in "lha"} | {"m": e.get("m", "")}
        days = set(e["l"]) | set(e["h"]) | set(e["a"])
        for d in days:
            k = (key, day_str(d))
            if k in hist and hist[k]["savedAt"] > stamp:
                continue
            hist[k] = {"key": key, "itemId": iid, "date": k[1], "low": e["l"].get(d, ""),
                       "high": e["h"].get(d, ""), "listed": e["a"].get(d, ""), "savedAt": stamp}
        old = latest.get(key)
        if old and old["savedAt"] > stamp:
            skipped += 1
            continue
        last = max(days, key=int) if days else None
        latest[key] = {"key": key, "itemId": iid, "variant": variant, "minBuyout": e["m"],
                       "listed": e["a"].get(last, "") if last else "",
                       "lastSeen": day_str(last) if last else "", "savedAt": stamp}
        kept += 1

    os.makedirs(DATA, exist_ok=True)
    with open(latest_path, "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=LATEST_FIELDS)
        w.writeheader()
        for k in sorted(latest, key=lambda k: (int(latest[k]["itemId"]), k)):
            w.writerow(latest[k])
    with gzip.open(hist_path, "wt", newline="") as f:
        w = csv.DictWriter(f, fieldnames=HIST_FIELDS)
        w.writeheader()
        for k in sorted(hist, key=lambda k: (int(hist[k]["itemId"]), k)):
            w.writerow(hist[k])
    newest_day = max((r["lastSeen"] for r in latest.values() if r["savedAt"] == stamp), default="?")
    print(f"{realm}: scan saved {stamp} (newest day {newest_day}); {kept} items updated, "
          f"{skipped} kept from a newer file; {len(latest)} items, {len(hist)} item-days on file")
    return 0


if __name__ == "__main__":
    sys.exit(main())
