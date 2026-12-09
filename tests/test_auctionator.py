"""Check collector/auctionator_saved.py on Auctionator files built in the addon's own format
(CBOR in Lua strings): prices decode, a newer scan wins, an older scan never overwrites.

    python tests/test_auctionator.py
"""
import csv
import os
import shutil
import subprocess
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def head(major, n):
    if n < 24:
        return bytes([major << 5 | n])
    if n < 256:
        return bytes([major << 5 | 24, n])
    return bytes([major << 5 | 25]) + n.to_bytes(2, "big")


def enc(v):
    if isinstance(v, dict):
        return head(5, len(v)) + b"".join(enc(k) + enc(x) for k, x in v.items())
    if isinstance(v, list):
        return head(4, len(v)) + b"".join(enc(x) for x in v)
    if isinstance(v, str):
        return head(2, len(v.encode())) + v.encode()  # Auctionator stores keys as byte strings
    return head(0, v)


def lua(b):
    return '"' + "".join(chr(c) if 32 <= c < 127 and chr(c) not in '"\\' else f"\\{c}" for c in b) + '",'


def addon_file(scan_ts, day, price, listed):
    db = {"273125": {"a": {str(day): listed}, "l": {str(day): price}, "m": price, "h": {str(day): price}},
          "gr:15231:15": {"a": {str(day): 1}, "l": [], "m": 5090, "h": {str(day): 5090}}}
    return ("AUCTIONATOR_SAVEDVARS = {\r\n[\"TimeOfLastBrowseScan\"] = %d,\r\n}\r\n"
            "AUCTIONATOR_PRICE_DATABASE = {\r\n[\"__dbversion\"] = 8,\r\n[\"RP Horde\"] = {\r\n%s\r\n"
            "[\"serialized\"] = true,\r\n},\r\n}\r\n" % (scan_ts, lua(enc(db))))


def latest(repo):
    with open(os.path.join(repo, "data", "auctionator_latest.csv")) as f:
        return {r["key"]: r for r in csv.DictReader(f)}


def main():
    fails = []

    def check(ok, msg):
        print(("PASS " if ok else "FAIL ") + msg)
        fails.append(msg) if not ok else None

    with tempfile.TemporaryDirectory() as tmp:
        repo = os.path.join(tmp, "repo")
        shutil.copytree(ROOT, repo, ignore=shutil.ignore_patterns(".git", "site", "tests", "*.skill", "snapshots"))
        for name in ("auctionator_latest.csv", "auctionator_history.csv.gz"):
            p = os.path.join(repo, "data", name)
            os.path.exists(p) and os.remove(p)

        def load(name, *args):
            p = os.path.join(tmp, name)
            open(p, "w", newline="").write(addon_file(*args))
            r = subprocess.run([sys.executable, "collector/auctionator_saved.py", p, "RP Horde"],
                               cwd=repo, capture_output=True, text=True)
            if r.returncode:
                raise SystemExit(r.stdout + r.stderr)

        load("new.lua", 1796788872, 2533, 12225, 92)  # 2026-12-09 04:01 UTC
        m = latest(repo)
        check(m["273125"]["minBuyout"] == "12225" and m["273125"]["listed"] == "92"
              and m["273125"]["lastSeen"] == "2026-12-08", "decodes price, listings and day")
        check(m["gr:15231:15"]["itemId"] == "15231" and m["gr:15231:15"]["variant"] == "15",
              "gear variant keys split into item and variant")
        load("old.lua", 1796600000, 2531, 30000, 69)
        check(latest(repo)["273125"]["minBuyout"] == "12225", "an older scan does not overwrite a newer one")
        load("newer.lua", 1796875272, 2534, 11000, 80)
        check(latest(repo)["273125"]["minBuyout"] == "11000", "a newer scan replaces the old price")
    print("\nAll checks passed." if not fails else f"\n{len(fails)} check(s) failed.")
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(main())
