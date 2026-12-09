"""Read saved snapshots, find deals and price moves, write a report and send new alerts to Discord."""
import csv
import glob
import gzip
import json
import os
import statistics
import urllib.request
from datetime import datetime, timedelta, timezone

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA = os.path.join(ROOT, "data")
REPORTS = os.path.join(ROOT, "reports")
ALERT_STATE = os.path.join(DATA, "alert_state.json")
WOWHEAD = "https://www.wowhead.com/forever/item={}"


def gold(copper):
    copper = int(round(copper))
    g, rem = divmod(copper, 10000)
    s, c = divmod(rem, 100)
    if g:
        return f"{g}g {s:02d}s"
    if s:
        return f"{s}s {c:02d}c"
    return f"{c}c"


def parse_ts(name):
    return datetime.strptime(os.path.basename(name)[:16], "%Y-%m-%dT%H%MZ").replace(tzinfo=timezone.utc)


def load_snapshots(days):
    files = sorted(glob.glob(os.path.join(DATA, "snapshots", "*", "*.csv.gz")))
    if not files:
        return []
    newest = parse_ts(files[-1])
    out = []
    for p in files:
        ts = parse_ts(p)
        if ts < newest - timedelta(days=days):
            continue
        with gzip.open(p, "rt") as f:
            rows = {r["itemId"]: (int(r["marketValue"]), int(r["minBuyout"]), int(r["historical"]))
                    for r in csv.DictReader(f)}
        out.append((ts, rows))
    return out


def load_region():
    path = os.path.join(DATA, "region_latest.csv")
    if not os.path.exists(path):
        return {}
    with open(path) as f:
        return {r["itemId"]: (float(r["soldPerDay"] or 0), float(r["saleRate"] or 0)) for r in csv.DictReader(f)}


def load_auctionator(as_of, max_age_hours):
    """Your own Auctionator scan: {itemId: (lowest copper, listed, scanned at)}, only items seen in the
    newest scan day and only if that scan is within max_age_hours of as_of."""
    path = os.path.join(DATA, "auctionator_latest.csv")
    if not os.path.exists(path):
        return {}
    with open(path) as f:
        rows = list(csv.DictReader(f))
    if not rows:
        return {}
    saved = max(r["savedAt"] for r in rows)
    at = datetime.strptime(saved, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
    if max_age_hours is not None and abs((as_of - at).total_seconds()) > max_age_hours * 3600:
        return {}
    newest_day = max(r["lastSeen"] for r in rows if r["savedAt"] == saved)
    out = {}
    for r in rows:
        if r["savedAt"] != saved or r["lastSeen"] != newest_day or not r["minBuyout"]:
            continue
        price, listed = int(float(r["minBuyout"])), int(r["listed"] or 0)
        cur = out.get(r["itemId"])
        if r["variant"] == "" or cur is None or price < cur[0]:
            if cur and r["variant"] != "" and cur[3] == "":
                continue  # prefer the plain item entry over gear variants
            out[r["itemId"]] = (price, listed, saved, r["variant"])
    return {k: v[:3] for k, v in out.items()}


def load_names():
    path = os.path.join(DATA, "items.csv")
    if not os.path.exists(path):
        return {}
    with open(path) as f:
        return {r["itemId"]: r["name"] for r in csv.DictReader(f)}


def find_signals(cfg, snaps, region, names):
    ts_now, now = snaps[-1]
    past = snaps[:-1]
    max_price = cfg["max_price_gold"] * 10000
    min_profit = cfg.get("min_profit_silver", 0) * 100
    watch = {str(i) for i in cfg.get("watchlist", [])}

    # Snapshot closest to 24h before now (at least 20h old) for the rising check.
    day_ago = None
    for ts, rows in reversed(past):
        if ts <= ts_now - timedelta(hours=20):
            day_ago = rows
            break
    prev = past[-1][1] if past else None

    deals, rising, moves = [], [], []
    for item, (mv, mb, hist) in now.items():
        sold, rate = region.get(item, (0.0, 0.0))
        liquid = sold >= cfg["min_region_sold_per_day"] and rate >= cfg["min_region_sale_rate"]
        if not liquid and item not in watch:
            continue
        history = [rows[item][0] for _, rows in past if item in rows and rows[item][0] > 0]
        if len(history) >= cfg["min_snapshots_for_norm"]:
            norm, basis = statistics.median(history), "our history"
        else:
            # Early on, TSM's historical value still carries launch-month prices, so use
            # whichever of historical and current market value is lower.
            norm, basis = (min(hist, mv), "TSM market/historical") if hist and mv else (hist or mv, "TSM")
        name = names.get(item, f"Item {item}")
        base = {"id": item, "name": name, "norm": norm, "basis": basis, "sold": sold, "rate": rate}

        # Dip: cheapest listing well under normal, worth buying.
        if mb > 0 and norm > 0 and mb <= max_price:
            off = 1 - mb / norm
            if off * 100 >= cfg["dip_pct"] and norm - mb >= min_profit:
                deals.append({**base, "kind": "dip", "price": mb, "pct": off * 100, "profit": norm - mb})

        if mv <= 0 or mv > max_price:
            continue
        # Rising: market value up over ~24h and above normal.
        if day_ago and item in day_ago and day_ago[item][0] > 0:
            chg = (mv / day_ago[item][0] - 1) * 100
            if chg >= cfg["rise_pct_24h"] and mv > norm:
                rising.append({**base, "kind": "rise", "price": mv, "pct": chg})
        # Spike or crash since the previous scan.
        if prev and item in prev and prev[item][0] > 0:
            chg = (mv / prev[item][0] - 1) * 100
            if abs(chg) >= cfg["spike_pct"]:
                moves.append({**base, "kind": "spike" if chg > 0 else "crash", "price": mv,
                              "was": prev[item][0], "pct": chg})

    deals.sort(key=lambda d: d["profit"] * min(d["sold"], 50), reverse=True)
    rising.sort(key=lambda d: d["pct"] * min(d["sold"], 50), reverse=True)
    moves.sort(key=lambda d: abs(d["pct"]) * min(d["sold"], 50), reverse=True)
    return ts_now, deals, rising, moves


def line(d):
    link = f"[{d['name']}](<{WOWHEAD.format(d['id'])}>)"
    if d["kind"] == "deflip":
        return (f"✨ {link}: {gold(d['price_g'] * 10000)} on the AH, disenchants for about "
                f"{gold(d['de_value_g'] * 10000)} (+{gold(d['profit_g'] * 10000)}, {d['quality']} {d['type']}, estimate)")
    if d["kind"] == "vendorflip":
        return (f"🪙 {link}: {gold(d['price_g'] * 10000)} on the AH, vendors for {gold(d['vendor_g'] * 10000)} "
                f"(+{gold(d['profit_g'] * 10000)} each; vendor price as of {(d.get('vendor_price_from') or '?')[:10]})")
    liq = f"~{d['sold']:.0f}/day region"
    if d["kind"] == "dip":
        return (f"🔻 {link}: {gold(d['price'])}, {d['pct']:.0f}% under normal {gold(d['norm'])} "
                f"(+{gold(d['profit'])} each, {liq})")
    if d["kind"] == "rise":
        return f"📈 {link}: {gold(d['price'])}, up {d['pct']:.0f}% in ~24h ({liq})"
    arrow = "💥" if d["kind"] == "spike" else "📉"
    return f"{arrow} {link}: {gold(d['was'])} → {gold(d['price'])} ({d['pct']:+.0f}%, {liq})"


def send_discord(text):
    hook = os.environ.get("DISCORD_WEBHOOK", "").strip()
    if not hook:
        print("No DISCORD_WEBHOOK set; skipping Discord.")
        return
    chunks, cur = [], ""
    for ln in text.split("\n"):
        if len(cur) + len(ln) + 1 > 1900:
            chunks.append(cur)
            cur = ""
        cur += ln + "\n"
    if cur.strip():
        chunks.append(cur)
    for c in chunks:
        body = json.dumps({"content": c, "allowed_mentions": {"parse": []}}).encode()
        req = urllib.request.Request(hook, data=body, headers={
            "Content-Type": "application/json", "User-Agent": "tsm-forever-collector/1.0"})
        urllib.request.urlopen(req, timeout=30).read()


def run():
    with open(os.path.join(ROOT, "config.json")) as f:
        cfg = json.load(f)
    snaps = load_snapshots(cfg["history_days"])
    if not snaps:
        print("No snapshots yet.")
        return
    region, names = load_region(), load_names()
    ts, deals, rising, moves = find_signals(cfg, snaps, region, names)
    import profit
    meta = profit.load_meta()
    flip_min = cfg.get("min_flip_profit_silver", 10) * 100
    prices = profit.Prices(snaps[-1][1], names, meta, ts, cfg.get("max_vendor_data_age_days"))
    de_flips = [{**d, "kind": "deflip", "id": str(d["item_id"]), "name": d["item"]}
                for d in profit.de_flip_rows(snaps[-1][1], names, meta, prices, flip_min)]
    vendor_flips = [{**d, "kind": "vendorflip", "id": str(d["item_id"]), "name": d["item"]}
                    for d in profit.vendor_flip_rows(snaps[-1][1], names, meta, flip_min, prices)]
    n = cfg["max_alerts_per_section"]
    stamp = ts.strftime("%Y-%m-%d %H:%M UTC")

    # Full report, always rewritten.
    os.makedirs(REPORTS, exist_ok=True)
    rep = [f"# TSM Forever report: RP Horde, scan {stamp}", "",
           f"{len(snaps)} snapshots in the last {cfg['history_days']} days. "
           f"Filters: under {cfg['max_price_gold']}g, dip ≥{cfg['dip_pct']}%, "
           f"≥{cfg['min_region_sold_per_day']} sold/day in region.", ""]
    for title, items in (("Deals (buy)", deals), ("Rising (sell into it)", rising), ("Big moves since last scan", moves),
                         ("Disenchant flips (buy and disenchant)", de_flips), ("Vendor flips (buy and vendor)", vendor_flips)):
        rep.append(f"## {title} ({len(items)})")
        rep += [f"- {line(d)} _[normal from {d['basis']}]_" if d["kind"] == "dip" else f"- {line(d)}" for d in items[:50]]
        rep.append("")
    with open(os.path.join(REPORTS, "latest.md"), "w") as f:
        f.write("\n".join(rep))

    # Discord: only signals that weren't already active last scan.
    try:
        with open(ALERT_STATE) as f:
            active_before = set(json.load(f))
    except FileNotFoundError:
        active_before = set()
    active_now = {f"{d['kind']}:{d['id']}" for d in deals + rising + moves + de_flips + vendor_flips}
    fresh = lambda items: [d for d in items if f"{d['kind']}:{d['id']}" not in active_before][:n]
    sections = [("**Deals: buy these**", fresh(deals)), ("**Rising: sell into it**", fresh(rising)),
                ("**Big moves**", fresh(moves)), ("**Disenchant flips: buy, then disenchant**", fresh(de_flips)),
                ("**Vendor flips: buy, then vendor**", fresh(vendor_flips))]
    if any(items for _, items in sections):
        msg = [f"**TSM Forever: RP Horde scan {stamp}**"]
        for title, items in sections:
            if items:
                msg.append(title)
                msg += [line(d) for d in items]
        send_discord("\n".join(msg))
        print(f"Alerted: {sum(len(i) for _, i in sections)} new signals.")
    else:
        print("No new signals.")
    with open(ALERT_STATE, "w") as f:
        json.dump(sorted(active_now), f, indent=0)


if __name__ == "__main__":
    run()
