"""Pull TSM's public WoW Forever price files, save a snapshot when the scan is new,
then run the analyzer. Standard library only, so the GitHub Action needs no installs."""
import csv
import gzip
import io
import json
import os
import sys
import urllib.request
import uuid
from datetime import datetime, timezone

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA = os.path.join(ROOT, "data")
STATE = os.path.join(DATA, "state.json")
UA = {"User-Agent": "tsm-forever-collector/1.0"}


def load_json(path, default):
    try:
        with open(path) as f:
            return json.load(f)
    except FileNotFoundError:
        return default


def save_json(path, obj):
    with open(path, "w") as f:
        json.dump(obj, f, indent=1, sort_keys=True)
        f.write("\n")


def fetch_csv(url):
    req = urllib.request.Request(url, headers=UA)
    with urllib.request.urlopen(req, timeout=60) as r:
        text = r.read().decode("utf-8")
    rows = list(csv.DictReader(io.StringIO(text)))
    if not rows or "itemId" not in rows[0]:
        raise RuntimeError(f"Unexpected data from {url}")
    return rows, text


def post_raw_csv(filename, text, note):
    """Upload the untouched CSV to the raw-data Discord channel, if that webhook is set."""
    hook = os.environ.get("DISCORD_RAW_WEBHOOK", "").strip()
    if not hook:
        print("No DISCORD_RAW_WEBHOOK set; skipping raw CSV upload.")
        return
    boundary = "tsmforever" + uuid.uuid4().hex
    payload = json.dumps({"content": note, "allowed_mentions": {"parse": []}})
    body = (
        f"--{boundary}\r\nContent-Disposition: form-data; name=\"payload_json\"\r\n"
        f"Content-Type: application/json\r\n\r\n{payload}\r\n"
        f"--{boundary}\r\nContent-Disposition: form-data; name=\"files[0]\"; filename=\"{filename}\"\r\n"
        f"Content-Type: text/csv\r\n\r\n"
    ).encode() + text.encode() + f"\r\n--{boundary}--\r\n".encode()
    req = urllib.request.Request(hook, data=body, headers={
        "Content-Type": f"multipart/form-data; boundary={boundary}", **UA})
    urllib.request.urlopen(req, timeout=60).read()
    print(f"Uploaded {filename} to the raw-data channel.")


def stamp(scan):
    return scan.replace(":", "").replace("-", "")[:13] + "Z"


def main():
    cfg = load_json(os.path.join(ROOT, "config.json"), {})
    state = load_json(STATE, {})
    os.makedirs(DATA, exist_ok=True)

    if os.environ.get("TEST_PING") == "true":
        sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
        import analyze
        analyze.send_discord("✅ TSM Forever alerts are connected. Deals, rising prices and big moves "
                             "for RP Horde will post here when TSM publishes a new scan.")
        print("Sent test ping.")

    realm, realm_text = fetch_csv(cfg["realm_url"])
    scan = realm[0]["updatedAt"]
    new_realm = scan != state.get("last_realm_scan")

    # Region file (sale rates) changes about daily; refresh it when its scan time moves.
    region, region_text = fetch_csv(cfg["region_url"])
    rscan = region[0]["updatedAt"]
    if rscan != state.get("last_region_scan"):
        with open(os.path.join(DATA, "region_latest.csv"), "w", newline="") as f:
            w = csv.writer(f)
            w.writerow(["itemId", "marketValue", "historical", "avgSalePrice", "saleRate", "soldPerDay"])
            for r in region:
                w.writerow([r["itemId"], r["marketValue"], r["historical"], r["avgSalePrice"], r["saleRate"], r["soldPerDay"]])
        state["last_region_scan"] = rscan
        post_raw_csv(f"forever-us-region_{stamp(rscan)}.csv", region_text,
                     f"📄 US region data (sale rates), scan {rscan}")
        print(f"Region data updated: {rscan}")

    if os.environ.get("TEST_PING") == "true":
        post_raw_csv(f"forever-rp-horde_{stamp(scan)}.csv", realm_text,
                     f"📄 RP Horde realm prices, scan {scan} (manual upload)")
        post_raw_csv(f"forever-us-region_{stamp(rscan)}.csv", region_text,
                     f"📄 US region data (sale rates), scan {rscan} (manual upload)")

    if not new_realm:
        print(f"No new realm scan (still {scan}).")
        save_json(STATE, state)
        return 0

    # Item names, kept in one small lookup file instead of every snapshot.
    names_path = os.path.join(DATA, "items.csv")
    names = {}
    if os.path.exists(names_path):
        with open(names_path) as f:
            names = {r["itemId"]: r["name"] for r in csv.DictReader(f)}
    for r in realm + region:
        names[r["itemId"]] = r["name"]
    with open(names_path, "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["itemId", "name"])
        for k in sorted(names, key=int):
            w.writerow([k, names[k]])

    # Snapshot: copper prices, only items with any price.
    ts = datetime.strptime(scan, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
    folder = os.path.join(DATA, "snapshots", ts.strftime("%Y-%m"))
    os.makedirs(folder, exist_ok=True)
    path = os.path.join(folder, ts.strftime("%Y-%m-%dT%H%MZ") + ".csv.gz")
    with gzip.open(path, "wt", newline="") as f:
        w = csv.writer(f)
        w.writerow(["itemId", "marketValue", "minBuyout", "historical"])
        for r in realm:
            if r["marketValue"] == "0" and r["minBuyout"] == "0":
                continue
            w.writerow([r["itemId"], r["marketValue"], r["minBuyout"], r["historical"]])
    state["last_realm_scan"] = scan
    save_json(STATE, state)
    post_raw_csv(f"forever-rp-horde_{stamp(scan)}.csv", realm_text,
                 f"📄 RP Horde realm prices, scan {scan}")
    print(f"Saved new realm snapshot {scan} -> {os.path.relpath(path, ROOT)}")

    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    import analyze
    analyze.run()
    import dashboard_data
    dashboard_data.main()
    out = os.environ.get("GITHUB_OUTPUT")
    if out:
        with open(out, "a") as f:
            f.write("new_scan=true\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
