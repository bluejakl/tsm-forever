"""End-to-end check that vendor prices follow game hotfixes without any hand edits.

Runs the real scripts (collector/tsm_saved.py, then collector/dashboard_data.py) in a
throwaway copy of the repo, feeding them TradeSkillMaster.lua files built in TSM's own
item-cache format (base64 + raw deflate + CBOR, 15 fields per item).

The case under test is Blizzard's Dec 2026 vendor nerf on end-game dungeon mats
(https://www.wowhead.com/forever/news/vendor-price-nerfed-on-some-end-game-dungeon-crafting-materials-in-wow-forever-384132):
2g 50s (25000 copper) before, 50s (5000 copper) after, as TSM's tooltip now shows.

    python tests/test_vendor_refresh.py
"""
import base64
import csv
import json
import os
import shutil
import struct
import subprocess
import sys
import tempfile
import zlib
from datetime import datetime, timedelta, timezone

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

NERFED = {  # itemId: name (all crafting reagents, item class 7)
    273125: "Lich's Index Finger",
    273127: "Golem Heart",
    273128: "Maker's Spark",
    273129: "Essence of Anarchy",
    273131: "Bottled Screams",
}
OLD, NEW = 25000, 5000


# ---------- build a TSM file in the same format the game writes ----------

def cbor_head(major, n):
    if n < 24:
        return bytes([major << 5 | n])
    if n < 256:
        return bytes([major << 5 | 24, n])
    if n < 65536:
        return bytes([major << 5 | 25]) + struct.pack(">H", n)
    return bytes([major << 5 | 26]) + struct.pack(">I", n)


def cbor_array(values):
    out = cbor_head(4, len(values))
    for v in values:
        if isinstance(v, str):
            b = v.encode()
            out += cbor_head(3, len(b)) + b
        elif v < 0:
            out += cbor_head(1, -1 - v)
        else:
            out += cbor_head(0, v)
    return out


def tsm_file(vendor_price, saved):
    flat = []
    for iid, name in NERFED.items():
        # itemString, name, itemLevel, minLevel, maxStack, vendorSell, invSlotId, texture,
        # classId, subClassId, quality, ?, isCraftingReagent, ?, -1
        flat += [f"i:{iid}", name, 60, 0, 200, vendor_price, 0, 134000, 7, 11, 2, 0, 1, 0, -1]
    c = zlib.compressobj(9, zlib.DEFLATED, -15)
    data = base64.b64encode(c.compress(cbor_array(flat)) + c.flush()).decode()
    ts = int(saved.timestamp())
    return (f'TradeSkillMasterDB = {{\n\t["_lastModified"] = {ts},\n}}\n'
            f'TSMItemInfoDB = {{\n\t["data"] = "{data}",\n\t["versionStr"] = "20,enUS,1.60.1,71309",\n}}\n')


# ---------- run the real pipeline in a scratch copy ----------

def run(repo, *args):
    r = subprocess.run([sys.executable, *args], cwd=repo, capture_output=True, text=True)
    if r.returncode:
        raise SystemExit(f"{' '.join(args)} failed:\n{r.stdout}{r.stderr}")
    return r.stdout.strip()


def meta_rows(repo):
    with open(os.path.join(repo, "data", "item_meta.csv")) as f:
        return {int(r["itemId"]): r for r in csv.DictReader(f)}


def vendor_flip_ids(repo):
    with open(os.path.join(repo, "dashboard", "vendor_flips.json")) as f:
        return {r["item_id"]: r for r in json.load(f)["rows"]}


def latest_scan(repo):
    sys.path.insert(0, os.path.join(repo, "collector"))
    import analyze
    return analyze.load_snapshots(1)[-1]


def main():
    failures = []

    def check(ok, msg):
        print(("PASS " if ok else "FAIL ") + msg)
        if not ok:
            failures.append(msg)

    with tempfile.TemporaryDirectory() as tmp:
        repo = os.path.join(tmp, "repo")
        shutil.copytree(ROOT, repo, ignore=shutil.ignore_patterns(".git", "site", "tests", "*.skill"))
        scan_time, scan = latest_scan(repo)
        before = {i: scan.get(str(i)) for i in NERFED}

        # 1. A file saved after the hotfix (50s) replaces whatever we had.
        # Saved "now", so it is newer than any real file already in the repo.
        fresh_at = datetime.now(timezone.utc).replace(microsecond=0)
        p = os.path.join(tmp, "fresh.lua")
        open(p, "w").write(tsm_file(NEW, fresh_at))
        print(run(repo, "collector/tsm_saved.py", p, "test"))
        meta = meta_rows(repo)
        stamp = fresh_at.strftime("%Y-%m-%dT%H:%M:%SZ")
        for iid, name in NERFED.items():
            check(meta[iid]["vendorSell"] == str(NEW) and meta[iid]["savedAt"] == stamp,
                  f"fresh file sets {name} to 50s, dated {stamp}")

        # 2. Rebuild the dashboard from the real latest AH scan: none of these sell to a
        #    vendor for more than their AH price any more, so no fake flips.
        run(repo, "collector/dashboard_data.py")
        flips = vendor_flip_ids(repo)
        for iid, name in NERFED.items():
            mb = before[iid][1] if before[iid] else None
            expect_flip = bool(mb) and mb < NEW - 1000  # same 10s minimum profit as config
            check((iid in flips) == expect_flip,
                  f"{name}: AH cheapest {mb / 10000 if mb else '?'}g vs vendor 0.5g -> "
                  f"{'flip' if expect_flip else 'no flip'} on the dashboard")

        # 3. Processing an older file afterwards (say, someone's stale copy) must not undo it.
        p = os.path.join(tmp, "stale.lua")
        open(p, "w").write(tsm_file(OLD, fresh_at - timedelta(days=2)))
        run(repo, "collector/tsm_saved.py", p, "test")
        meta = meta_rows(repo)
        check(all(meta[i]["vendorSell"] == str(NEW) for i in NERFED),
              "an older file processed later does not bring back 2g 50s")

        # 4. Vendor prices past max_vendor_data_age_days are not used at all.
        sys.path.insert(0, os.path.join(repo, "collector"))
        import profit
        cfg = json.load(open(os.path.join(repo, "config.json")))
        limit = cfg["max_vendor_data_age_days"]
        stale = {i: {**m, "vendorSell": OLD} for i, m in profit.load_meta().items()}
        later = scan_time + timedelta(days=limit + 1)
        prices = profit.Prices(scan, {}, stale, later, limit)
        rows = profit.vendor_flip_rows(scan, {}, stale, 1000, prices)
        check(not rows, f"vendor prices older than {limit} days produce no vendor flips")

    print("\nAll checks passed." if not failures else f"\n{len(failures)} check(s) failed.")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
