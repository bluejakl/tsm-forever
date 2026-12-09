---
name: tsm-forever
description: Auction house prices, deals, trends and gold-making for WoW Forever on the US RP Horde auction house, from Justin's TSM tracker (github.com/bluejakl/tsm-forever). Use whenever Justin (Jakl) or Candy (Morwyn) asks about AH prices, what something is worth, whether an item is cheap or expensive right now, deals or flips, price trends or history, what to buy, sell, craft or disenchant, material costs, crafting profit, farming value, or anything about TSM or the tsm-forever tracker, dashboard or Discord alerts. Also use it when the wow-forever skill needs a price.
---

# TSM Forever price tracker

Justin and Candy play WoW Forever, Horde, on the US RP realm. Their auction house is TSM's `roleplay-horde` (RP Horde). Justin built a tracker that saves every TSM price scan and flags deals. This skill reads that tracker's data to answer price and gold questions.

- **Jakl** (Justin): Undead Paladin, Blacksmithing and Mining.
- **Morwyn** (Candy): Orc Warlock, Tailoring and Enchanting.
- Both can disenchant (one of their characters has Enchanting).

## Where the data lives (all public, no login)

Repo: https://github.com/bluejakl/tsm-forever (branch `main`). Read files through `https://raw.githubusercontent.com/bluejakl/tsm-forever/main/<path>`.

| Path | What it is |
|---|---|
| `dashboard/status.json` | Latest realm scan time, region scan time, snapshot count, deal/rising/move counts, current filter settings |
| `dashboard/deals.json` | Current deals: item, item_id, price_g (cheapest listing), normal_g, pct_under, profit_g, region_sold_per_day, normal_from, wowhead link, your_scan_g / your_listed / your_scan_at (lowest price and number listed in Justin's latest Auctionator scan, null if none or over a day old: if your_scan_g is well above price_g the deal has probably sold). Sorted best value first |
| `dashboard/materials.json` | ~43 profession materials (Blacksmithing, Mining, Tailoring, Enchanting, gems/elementals): market_g, cheapest_g, historical_g, vs_historical_pct, region_sold_per_day, your_scan_g, your_listed, your_scan_at |
| `dashboard/history.json` | Every saved scan's market_g and cheapest_g for those materials (for trends) |
| `dashboard/crafting.json` | Every recipe Justin's (and later Candy's) characters know: recipe, profession, owner, makes, mat_cost_g, sell_g (after 5% AH cut), de_g (expected disenchant value), best ("sell" or "disenchant"), profit_g, region_sold_per_day, price_basis, missing_prices. Sorted most profitable first |
| `dashboard/de_flips.json` | AH gear listed below its expected disenchant value: item, price_g, de_value_g, profit_g, required_level, quality, type |
| `dashboard/vendor_flips.json` | AH items listed below what a vendor pays: item, price_g, vendor_g, profit_g, vendor_price_from (when the TSM file that gave the vendor price was saved) |
| `data/recipes_<owner>.json` | Raw recipe lists (materials by itemId) parsed from each player's TSM addon data |
| `data/auctionator_latest.csv` | From Justin's Auctionator scans (uploaded by hand): key, itemId, variant (gear), minBuyout (copper, lowest in his latest scan of that item), listed, lastSeen (game day), savedAt (UTC scan time). Fresher than TSM's ~3-hourly file when recent; say the scan time |
| `data/auctionator_history.csv.gz` | Daily low, high and listed per item from those scans (10 or so days per upload) |
| `data/item_meta.csv` | Item details from TSM's item cache: itemLevel, minLevel (required level), vendorSell (copper), classId (2 weapon, 4 armor, 7 trade goods), subClassId, quality (1 white, 2 green, 3 blue, 4 purple), savedAt (UTC time the TSM file it came from was saved). Blizzard hotfixes can change vendor prices (Dec 2026: https://www.wowhead.com/forever/news/vendor-price-nerfed-on-some-end-game-dungeon-crafting-materials-in-wow-forever-384132), so always say how old a vendor price is. Vendor prices older than `max_vendor_data_age_days` in config.json are not used |
| `reports/latest.md` | Full text report of deals, rising items and big moves at the latest scan |
| `data/items.csv` | itemId → name for every item TSM has seen |
| `data/region_latest.csv` | Region stats per itemId: marketValue, historical, avgSalePrice, saleRate, soldPerDay (prices in copper) |
| `data/snapshots/YYYY-MM/YYYY-MM-DDTHHMMZ.csv.gz` | One gzipped file per scan: itemId, marketValue, minBuyout, historical (copper). List a month's files with `https://api.github.com/repos/bluejakl/tsm-forever/contents/data/snapshots/YYYY-MM` |
| `config.json` | Alert settings: dip_pct, max_price_gold, min_region_sold_per_day, watchlist (item IDs) |

The `dashboard/*.json` files are `{rows, meta}`: the data is in `rows`; `meta` holds the script that made them and can be ignored.

For an item that isn't in the dashboard files, use TSM's live public files directly (no key; prices in copper):
- Realm: https://public-data.tradeskillmaster.com/forever/us/realm/roleplay-horde/items.csv (itemId, name, marketValue, minBuyout, recent, historical, updatedAt). Updates about every 3 hours.
- Region: https://public-data.tradeskillmaster.com/forever/us/region/items.csv (adds avgSalePrice, saleRate, soldPerDay). Updates about daily.
- Docs: https://tradeskillmaster.com/public-data and https://support.tradeskillmaster.com/en_US/api-documentation/tsm-public-web-api

The human-friendly dashboard is https://bluejakl.github.io/tsm-forever/ (rebuilt after every new scan). Point people there for browsing; read the files above to answer questions.

## Units and terms

- Prices in the CSVs and snapshots are **copper**: 10,000 copper = 1 gold, 100 copper = 1 silver. The dashboard JSON uses gold (`_g`). Show prices as `4g 45s` or `27s 73c`.
- **marketValue**: TSM's weighted recent price, the best "what it's worth" number.
- **minBuyout**: the cheapest listing right now (0 means none listed).
- **historical**: TSM's longer-run average. Early in Forever it still carries launch-month prices, so it runs high.
- **soldPerDay / saleRate**: region-wide demand across all US Forever realms, not just ours. Treat it as a liquidity signal.
- **normal** (in deals): the median of our own saved scans once there are 6 or more; before that, the lower of TSM market and historical.
- The AH takes a 5% cut on sales. Include it when you quote profit from selling.

## How to answer

1. **Fetch fresh data every time.** Never answer a price from memory or from earlier in the chat. Read the relevant files, and say the scan time you're quoting (from `status.json` or `updatedAt`).
2. **Find items by name** in `data/items.csv` (case-insensitive; watch for near-duplicates like "Thorium Bar" vs "Heavy Thorium Bar"). If a name matches several items, say which you used.
3. **Common questions:**
   - *"Is X cheap right now?"* Compare its minBuyout and marketValue with its normal (our snapshot median if there are 6+ scans, else historical). Give the % difference and how fast it sells.
   - *"What are the best deals?"* Use `deals.json` (already filtered: under the max price, at least dip_pct under normal, liquid). Lead with the top few, each with price, normal, % under, profit each and sold/day.
   - *"Trends / is X going up?"* Use `history.json` for tracked materials, or read several snapshot files for anything else. Describe the direction and size of the move over the last day and the last week, and how many scans that covers.
   - *"What should I craft?"* Use `crafting.json`: lead with the most profitable recipes that also sell (region_sold_per_day), and say whether to sell or disenchant the result. Materials are priced at market value; ones not on the AH use an estimated vendor price (price_basis says so).
   - *"Craft or sell? Disenchant or sell?"* For a known recipe use `crafting.json`. Otherwise: material cost vs. the item's marketValue minus 5%, and for disenchanting the expected-material table at https://www.wow-professions.com/forever/disenchanting-guide (keyed by required level from `item_meta.csv`) times current material prices. Always say disenchant values are estimates.
   - *"Any flips?"* `de_flips.json` (buy, disenchant, sell the mats) and `vendor_flips.json` (buy, sell to a vendor). Give the vendor_price_from date, and if it is more than a day old say to confirm the vendor price in game.
   - *"What should I farm / sell my mats?"* Rank by marketValue × soldPerDay so slow sellers don't win on price alone.
4. **Show your sources**: link the raw files or TSM URLs you used, and Wowhead links for items (`https://www.wowhead.com/forever/item=<itemId>`).
5. **Flag guesses.** Predictions (like "prices will spike on raid night") are speculation: say so. Never invent prices, recipes or drop info. If data is missing or stale (latest scan more than ~6 hours old), say so.

## Changing the tracker

The tracker itself is in the same repo:
- `collector/collect.py` runs every 20 minutes in GitHub Actions (`.github/workflows/collect.yml`, started by `.github/workflows/keeper.yml`, a self-restarting loop, because GitHub's cron can drop runs), saves new scans and posts to Discord.
- `collector/analyze.py` finds deals, rising prices and big moves.
- `collector/dashboard_data.py` builds `dashboard/*.json`; `collector/profit.py` does the crafting, disenchant and vendor-flip math.
- `collector/auctionator_saved.py <Auctionator.lua>` imports an Auctionator scan (price database only); newest scan wins.
- `collector/tsm_saved.py <TradeSkillMaster.lua> <owner>` refreshes `data/recipes_<owner>.json` and `data/item_meta.csv` from a player's TSM addon file (found at `World of Warcraft\_forever_\WTF\Account\<ACCOUNT>\SavedVariables\TradeSkillMaster.lua`). It keeps only recipes and item details, never character names, gold or mail. Each item is stamped with the file's save time; details from a newer file replace older ones, an older file never overwrites newer data. Never commit the .lua file itself: the repo is public.
- `site/index.html` is the dashboard page.

Alert thresholds and the watchlist are in `config.json`. Only Justin changes the repo. If Candy asks for a change, tell her to pass it to Justin. In a chat with no repo access, describe the change rather than claiming to have made it. Never ask anyone to paste Discord webhook URLs or other secrets into chat; those live in the repo's GitHub secrets.
