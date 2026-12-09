"""Crafting profit, disenchant value and vendor flips from the latest scan.

Disenchant results follow the WoW Forever table at
https://www.wow-professions.com/forever/disenchanting-guide , which is keyed by the item's
required level. The chances (armor: 75% dust / 20% essence / 5% shard; weapons: 20% dust /
75% essence / 5% shard; blue: a shard) and the midpoint of each quantity range are
estimates, so every disenchant value here is an expected value, not a promise."""
import csv
import glob
import json
import os
from datetime import datetime, timezone

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA = os.path.join(ROOT, "data")
AH_CUT = 0.05

# (max required level, dust, dust qty, essence, essence qty, shard)
DE_TABLE = [
    (10, "Strange Dust", 1.5, "Lesser Magic Essence", 1.5, None),
    (15, "Strange Dust", 2.5, "Greater Magic Essence", 1.5, "Small Glimmering Shard"),
    (20, "Strange Dust", 5.0, "Lesser Astral Essence", 1.5, "Small Glimmering Shard"),
    (25, "Soul Dust", 1.5, "Greater Astral Essence", 1.5, "Large Glimmering Shard"),
    (30, "Soul Dust", 3.5, "Lesser Mystic Essence", 1.5, "Small Glowing Shard"),
    (35, "Vision Dust", 1.5, "Greater Mystic Essence", 1.5, "Large Glowing Shard"),
    (40, "Vision Dust", 3.5, "Lesser Nether Essence", 1.5, "Small Radiant Shard"),
    (45, "Dream Dust", 1.5, "Greater Nether Essence", 1.5, "Large Radiant Shard"),
    (50, "Dream Dust", 3.5, "Lesser Eternal Essence", 1.5, "Small Brilliant Shard"),
    (55, "Illusion Dust", 1.5, "Greater Eternal Essence", 1.5, "Large Brilliant Shard"),
    (60, "Illusion Dust", 3.5, "Greater Eternal Essence", 2.0, "Large Brilliant Shard"),
]
ARMOR, WEAPON = 4, 2
UNCOMMON, RARE, EPIC = 2, 3, 4


def load_meta():
    path = os.path.join(DATA, "item_meta.csv")
    if not os.path.exists(path):
        return {}
    with open(path) as f:
        return {r["itemId"]: {k: (v if k in ("name", "savedAt") else int(v) if v not in ("", None) else None)
                              for k, v in r.items()}
                for r in csv.DictReader(f)}


def meta_age_days(m, as_of):
    """Days between when an item's details were saved and the price scan they are used with."""
    saved = m.get("savedAt")
    if not saved:
        return None
    return (as_of - datetime.strptime(saved, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)).total_seconds() / 86400


def load_recipes():
    out = []
    for p in sorted(glob.glob(os.path.join(DATA, "recipes_*.json"))):
        with open(p) as f:
            d = json.load(f)
        for r in d["recipes"]:
            out.append({**r, "owner": d["owner"]})
    return out


class Prices:
    def __init__(self, latest, names, meta, as_of=None, max_meta_age_days=None):
        self.latest, self.meta = latest, meta
        self.as_of, self.max_age = as_of, max_meta_age_days
        self.by_name = {}
        for iid, n in names.items():
            if iid in latest:
                self.by_name.setdefault(n, iid)

    def buy(self, iid):
        """What one costs to get: market value, else cheapest listing, else an estimated vendor price."""
        iid = str(iid)
        if iid in self.latest:
            mv, mb, _ = self.latest[iid]
            if mv:
                return mv, "AH market"
            if mb:
                return mb, "AH cheapest"
        m = self.meta.get(iid)
        if m and m.get("vendorSell") and self.fresh(m):
            # Vendors usually sell for about 4x what they pay; this is an estimate.
            return m["vendorSell"] * 4, "vendor (est.)"
        return None, "no price"

    def fresh(self, m):
        """Vendor prices change with hotfixes, so only use ones from a recent TSM file."""
        if self.as_of is None or self.max_age is None:
            return True
        age = meta_age_days(m, self.as_of)
        return age is not None and age <= self.max_age

    def sell(self, iid):
        mv = self.latest.get(str(iid), (0, 0, 0))[0]
        return mv * (1 - AH_CUT) if mv else None

    def named(self, name):
        iid = self.by_name.get(name)
        return self.latest[iid][0] if iid else None


def de_value(iid, meta, prices):
    """Expected copper from disenchanting one item, or None if it can't be disenchanted."""
    m = meta.get(str(iid))
    if not m or m.get("classId") not in (ARMOR, WEAPON) or m.get("quality") not in (UNCOMMON, RARE, EPIC):
        return None
    lvl = m.get("minLevel") or 1
    row = next((r for r in DE_TABLE if lvl <= r[0]), DE_TABLE[-1])
    _, dust, dq, ess, eq, shard = row
    pd, pe = prices.named(dust), prices.named(ess)
    ps = prices.named(shard) if shard else None
    if m["quality"] == UNCOMMON:
        wd, we = (0.75, 0.20) if m["classId"] == ARMOR else (0.20, 0.75)
        ws = 0.05 if shard else 0
        if None in (pd, pe) or (ws and ps is None):
            return None
        return wd * dq * pd + we * eq * pe + ws * (ps or 0)
    if m["quality"] == RARE:
        return ps
    if lvl > 50:
        return prices.named("Nexus Crystal")
    return ps


def crafting_rows(prices, meta, region):
    rows = []
    for r in load_recipes():
        res = r["result_item_id"]
        if not res:
            continue
        cost, missing, basis = 0, [], set()
        for mid, n in r["mats"].items():
            p, b = prices.buy(mid)
            if p is None:
                missing.append(meta.get(str(mid), {}).get("name", mid))
                continue
            cost += p * n
            basis.add(b)
        n_out = r.get("num_result") or 1
        sell = prices.sell(res)
        de = de_value(res, meta, prices)
        sell_total = sell * n_out if sell else None
        de_total = de * n_out if de else None
        best = max([(v, k) for v, k in ((sell_total, "sell"), (de_total, "disenchant")) if v], default=(None, None))
        rows.append({
            "recipe": r["name"], "profession": r["profession"], "owner": r["owner"],
            "result_item_id": res, "makes": n_out,
            "mat_cost_g": round(cost / 10000, 4) if not missing else None,
            "sell_g": round(sell_total / 10000, 4) if sell_total else None,
            "de_g": round(de_total / 10000, 4) if de_total else None,
            "best": best[1],
            "profit_g": round((best[0] - cost) / 10000, 4) if best[0] and not missing else None,
            "region_sold_per_day": round(region.get(str(res), (0, 0))[0], 1),
            "price_basis": ", ".join(sorted(basis)),
            "missing_prices": ", ".join(map(str, missing)),
            "wowhead": f"https://www.wowhead.com/forever/item={res}",
        })
    rows.sort(key=lambda x: (x["profit_g"] is None, -(x["profit_g"] or 0)))
    return rows


def de_flip_rows(latest, names, meta, prices, min_profit_copper):
    """AH listings that are worth more disenchanted than their cheapest buyout."""
    rows = []
    for iid, (mv, mb, _) in latest.items():
        if not mb:
            continue
        de = de_value(iid, meta, prices)
        if not de or de - mb < min_profit_copper:
            continue
        m = meta[iid]
        rows.append({"item_id": int(iid), "item": names.get(iid, m["name"]), "price_g": round(mb / 10000, 4),
                     "de_value_g": round(de / 10000, 4), "profit_g": round((de - mb) / 10000, 4),
                     "required_level": m["minLevel"], "quality": {2: "green", 3: "blue", 4: "purple"}[m["quality"]],
                     "type": "armor" if m["classId"] == ARMOR else "weapon",
                     "wowhead": f"https://www.wowhead.com/forever/item={iid}"})
    rows.sort(key=lambda x: -x["profit_g"])
    return rows


def vendor_flip_rows(latest, names, meta, min_profit_copper, prices):
    """AH listings cheaper than what a vendor pays for them: buy, then vendor."""
    rows = []
    for iid, (mv, mb, _) in latest.items():
        m = meta.get(iid)
        if not mb or not m or not m.get("vendorSell") or not prices.fresh(m):
            continue
        if m["vendorSell"] - mb >= min_profit_copper:
            rows.append({"item_id": int(iid), "item": names.get(iid, m["name"]), "price_g": round(mb / 10000, 4),
                         "vendor_g": round(m["vendorSell"] / 10000, 4),
                         "profit_g": round((m["vendorSell"] - mb) / 10000, 4),
                         "vendor_price_from": m.get("savedAt"),
                         "wowhead": f"https://www.wowhead.com/forever/item={iid}"})
    rows.sort(key=lambda x: -x["profit_g"])
    return rows
