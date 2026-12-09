"""Pull recipes and item details out of a TradeSkillMaster SavedVariables file.

Usage:
    python collector/tsm_saved.py <path to TradeSkillMaster.lua> <owner>

<owner> is a label such as "justin" or "candy". Writes:
  data/recipes_<owner>.json  every recipe TSM has seen that player's characters know:
                             profession, crafted item, how many it makes, and materials.
                             Character names are left out on purpose.
  data/item_meta.csv         item level, required level, quality, class, subclass and vendor
                             sell price from TSM's item cache, merged with what is already there.

Nothing else from the file (gold, mail, auctions, character names, settings) is kept.
Standard library only, so it runs anywhere Python 3.9+ does."""
import base64
import csv
import json
import os
import re
import struct
import sys
import zlib

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA = os.path.join(ROOT, "data")
META_FIELDS = ["itemId", "name", "itemLevel", "minLevel", "maxStack", "vendorSell",
               "invSlotId", "classId", "subClassId", "quality"]


# ---------- crafts table (plain Lua) ----------

def find_block(text, key):
    """Return the text of the Lua table assigned to ["key"], braces included."""
    start = text.find(f'["{key}"] = {{')
    if start < 0:
        return None
    i = text.index("{", start)
    depth, in_str, esc = 0, False, False
    for j in range(i, len(text)):
        c = text[j]
        if in_str:
            if esc:
                esc = False
            elif c == "\\":
                esc = True
            elif c == '"':
                in_str = False
        elif c == '"':
            in_str = True
        elif c == "{":
            depth += 1
        elif c == "}":
            depth -= 1
            if depth == 0:
                return text[i:j + 1]
    return None


def parse_lua_table(s):
    """Tiny parser for the subset of Lua that SavedVariables uses."""
    pos = 0

    def ws():
        nonlocal pos
        while pos < len(s):
            if s[pos] in " \t\r\n,;":
                pos += 1
            elif s.startswith("--", pos):
                pos = s.find("\n", pos)
                pos = len(s) if pos < 0 else pos
            else:
                break

    def value():
        nonlocal pos
        ws()
        c = s[pos]
        if c == "{":
            return table()
        if c == '"':
            pos += 1
            out = []
            while s[pos] != '"':
                if s[pos] == "\\":
                    pos += 1
                    out.append({"n": "\n", "t": "\t"}.get(s[pos], s[pos]))
                else:
                    out.append(s[pos])
                pos += 1
            pos += 1
            return "".join(out)
        m = re.compile(r"-?\d+(\.\d+)?([eE][-+]?\d+)?|true|false|nil").match(s, pos)
        tok = m.group(0)
        pos = m.end()
        if tok == "true":
            return True
        if tok == "false":
            return False
        if tok == "nil":
            return None
        return float(tok) if ("." in tok or "e" in tok.lower()) else int(tok)

    def table():
        nonlocal pos
        pos += 1
        d, arr = {}, []
        while True:
            ws()
            if s[pos] == "}":
                pos += 1
                return d if d else arr
            if s[pos] == "[":
                pos += 1
                k = value()
                ws()
                pos += 1  # ]
                ws()
                pos += 1  # =
                d[k] = value()
            else:
                arr.append(value())

    return value()


def item_id(item_string):
    m = re.match(r"i:(\d+)", item_string or "")
    return int(m.group(1)) if m else None


def extract_recipes(text):
    recipes = []
    for m in re.finditer(r'\["f@([^"@]+)@internalData@crafts"\] = \{', text):
        faction_realm = m.group(1)
        block = find_block(text, f"f@{faction_realm}@internalData@crafts")
        for spell, c in parse_lua_table(block).items():
            result = item_id(c.get("itemString"))
            mats = {}
            for k, n in (c.get("mats") or {}).items():
                iid = item_id(k)
                if iid:
                    mats[iid] = n
            recipes.append({
                "spell": spell,
                "name": c.get("name"),
                "profession": c.get("profession"),
                "result_item_id": result,
                "num_result": c.get("numResult", 1),
                "mats": mats,
                "known_by_characters": len(c.get("players") or {}),
                "realm": faction_realm,
            })
    return recipes


# ---------- item cache (base64 + raw deflate + CBOR) ----------

def cbor_items(buf):
    """Decode a flat CBOR array of ints, strings and byte strings (all TSM uses here)."""
    pos = 0

    def head():
        nonlocal pos
        b = buf[pos]
        pos += 1
        major, info = b >> 5, b & 31
        if info < 24:
            arg = info
        elif info == 24:
            arg = buf[pos]; pos += 1
        elif info == 25:
            arg = struct.unpack(">H", buf[pos:pos + 2])[0]; pos += 2
        elif info == 26:
            arg = struct.unpack(">I", buf[pos:pos + 4])[0]; pos += 4
        elif info == 27:
            arg = struct.unpack(">Q", buf[pos:pos + 8])[0]; pos += 8
        else:
            raise ValueError(f"unsupported CBOR byte {b:#x} at {pos - 1}")
        return major, info, arg

    major, _, n = head()
    if major != 4:
        raise ValueError("item cache is not a CBOR array")
    out = []
    for _ in range(n):
        major, info, arg = head()
        if major == 0:
            out.append(arg)
        elif major == 1:
            out.append(-1 - arg)
        elif major in (2, 3):
            out.append(buf[pos:pos + arg].decode("utf-8", "replace"))
            pos += arg
        elif major == 7:
            if info == 27:
                out.append(struct.unpack(">d", struct.pack(">Q", arg))[0])
            else:
                out.append({20: False, 21: True, 22: None}.get(info))
        else:
            raise ValueError(f"unsupported CBOR major type {major}")
    return out


def extract_item_meta(text):
    m = re.search(r'TSMItemInfoDB = \{\s*\["data"\] = "([^"]*)"', text)
    if not m:
        return {}
    data = m.group(1)
    raw = zlib.decompress(base64.b64decode(data + "=" * (-len(data) % 4)), -15)
    flat = cbor_items(raw)
    starts = [i for i, v in enumerate(flat) if isinstance(v, str) and v.startswith("i:")]
    stride = starts[1] - starts[0] if len(starts) > 1 else 15
    meta = {}
    for i in starts:
        rec = flat[i:i + stride]
        iid = item_id(rec[0])
        if iid is None or len(rec) < 11:
            continue
        # Layout seen in TSM's cache: itemString, name, itemLevel, minLevel, maxStack,
        # vendorSell, invSlotId, texture, classId, subClassId, quality, ...
        meta[iid] = {"itemId": iid, "name": rec[1], "itemLevel": rec[2], "minLevel": rec[3],
                     "maxStack": rec[4], "vendorSell": rec[5], "invSlotId": rec[6],
                     "classId": rec[8], "subClassId": rec[9], "quality": rec[10]}
    return meta


def main():
    if len(sys.argv) != 3:
        print(__doc__)
        return 2
    path, owner = sys.argv[1], re.sub(r"[^a-z0-9_-]", "", sys.argv[2].lower())
    with open(path, encoding="utf-8", errors="replace") as f:
        text = f.read()

    recipes = extract_recipes(text)
    os.makedirs(DATA, exist_ok=True)
    with open(os.path.join(DATA, f"recipes_{owner}.json"), "w") as f:
        json.dump({"owner": owner, "recipes": sorted(recipes, key=lambda r: (r["profession"] or "", r["name"] or ""))},
                  f, indent=1)

    meta_path = os.path.join(DATA, "item_meta.csv")
    meta = {}
    if os.path.exists(meta_path):
        with open(meta_path) as f:
            for r in csv.DictReader(f):
                meta[int(r["itemId"])] = r
    new = extract_item_meta(text)
    meta.update(new)
    with open(meta_path, "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=META_FIELDS, extrasaction="ignore")
        w.writeheader()
        for k in sorted(meta):
            w.writerow(meta[k])

    by_prof = {}
    for r in recipes:
        by_prof[r["profession"]] = by_prof.get(r["profession"], 0) + 1
    print(f"{owner}: {len(recipes)} recipes {by_prof}; item cache {len(new)} items (total {len(meta)})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
