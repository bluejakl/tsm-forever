"""Build the dashboard's data files from the saved snapshots.

Writes dashboard/status.json, deals.json, materials.json and history.json, each as
{rows, meta}, where meta carries this script's own text so readers can check it."""
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import analyze  # noqa: E402
import profit  # noqa: E402

ROOT = analyze.ROOT
OUT = os.path.join(ROOT, "dashboard")

# Profession materials we track for Jakl (Blacksmithing/Mining) and Morwyn (Tailoring/Enchanting).
MATERIALS = [
    ("Blacksmithing", "Jakl", [12359, 3860, 3859, 6037, 12360, 12655, 251290, 251291, 18567, 12811, 3575]),
    ("Mining", "Jakl", [10620, 3858, 12365, 7912]),
    ("Tailoring", "Morwyn", [14047, 14048, 14342, 14256, 4338, 4339, 4306, 14341, 14227]),
    ("Enchanting", "Morwyn", [16204, 11176, 11137, 16203, 16202, 11175, 14344, 14343]),
    ("Gems and elementals", "Both", [12363, 12364, 7910, 12799, 12361, 12800, 7076, 7078, 7080, 7082, 12808, 12803]),
]


def g(copper):
    return round(copper / 10000, 4)


def write(name, rows, inputs):
    with open(os.path.abspath(__file__)) as f:
        code = f.read()
    meta = [
        {"label": os.path.basename(__file__), "value": code, "type": "code", "lang": "python"},
        {"label": "Input", "value": inputs},
    ]
    with open(os.path.join(OUT, name), "w") as f:
        json.dump({"rows": rows, "meta": meta}, f, separators=(",", ":"))


def main():
    os.makedirs(OUT, exist_ok=True)
    with open(os.path.join(ROOT, "config.json")) as f:
        cfg = json.load(f)
    with open(os.path.join(analyze.DATA, "state.json")) as f:
        state = json.load(f)
    snaps = analyze.load_snapshots(cfg["history_days"])
    region, names = analyze.load_region(), analyze.load_names()
    ts, deals, rising, moves = analyze.find_signals(cfg, snaps, region, names)
    src = "TSM public data: forever/us/realm/roleplay-horde/items.csv and forever/us/region/items.csv, as saved in bluejakl/tsm-forever"

    write("status.json", [{
        "realm_scan": state["last_realm_scan"],
        "region_scan": state["last_region_scan"],
        "snapshots": len(snaps),
        "items_priced": len(snaps[-1][1]),
        "deals": len(deals),
        "rising": len(rising),
        "big_moves": len(moves),
        "dip_pct": cfg["dip_pct"],
        "max_price_gold": cfg["max_price_gold"],
        "min_region_sold_per_day": cfg["min_region_sold_per_day"],
    }], src)

    auc = analyze.load_auctionator(ts, cfg.get("max_auctionator_age_hours"))

    def yours(k):
        a = auc.get(str(k))
        return {"your_scan_g": g(a[0]) if a else None, "your_listed": a[1] if a else None,
                "your_scan_at": a[2] if a else None}

    write("deals.json", [{
        "item_id": int(d["id"]),
        "item": d["name"],
        "price_g": g(d["price"]),
        "normal_g": g(d["norm"]),
        "pct_under": round(d["pct"], 1),
        "profit_g": g(d["profit"]),
        "region_sold_per_day": round(d["sold"], 1),
        "normal_from": d["basis"],
        "wowhead": analyze.WOWHEAD.format(d["id"]),
        **yours(d["id"]),
    } for d in deals[:150]], src + "; your_scan_* from your Auctionator scan (collector/auctionator_saved.py)")

    latest = snaps[-1][1]
    mats, hist = [], []
    for group, who, ids in MATERIALS:
        for i in ids:
            k = str(i)
            if k not in latest:
                continue
            mv, mb, h = latest[k]
            sold, rate = region.get(k, (0.0, 0.0))
            mats.append({
                "item_id": i, "item": names.get(k, k), "profession": group, "for": who,
                "market_g": g(mv), "cheapest_g": g(mb) if mb else None, "historical_g": g(h),
                "vs_historical_pct": round((mv / h - 1) * 100, 1) if h else None,
                "region_sold_per_day": round(sold, 1),
                **yours(i),
            })
            for t, rows in snaps:
                if k in rows:
                    hist.append({"scan": t.strftime("%Y-%m-%dT%H:%M:%SZ"), "item": names.get(k, k),
                                 "profession": group, "market_g": g(rows[k][0]),
                                 "cheapest_g": g(rows[k][1]) if rows[k][1] else None})
    write("materials.json", mats, src)

    meta = profit.load_meta()
    prices = profit.Prices(latest, names, meta, snaps[-1][0], cfg.get("max_vendor_data_age_days"))
    flip_min = cfg.get("min_flip_profit_silver", 10) * 100
    src2 = src + "; recipes and item details from TSM SavedVariables (collector/tsm_saved.py); disenchant table from https://www.wow-professions.com/forever/disenchanting-guide"
    write("crafting.json", profit.crafting_rows(prices, meta, region), src2)
    write("de_flips.json", profit.de_flip_rows(latest, names, meta, prices, flip_min)[:150], src2)
    write("vendor_flips.json", profit.vendor_flip_rows(latest, names, meta, flip_min, prices)[:150], src2)
    write("history.json", hist, src)
    print(f"Wrote dashboard data: {len(deals)} deals, {len(mats)} materials, {len(hist)} history points.")


if __name__ == "__main__":
    main()
