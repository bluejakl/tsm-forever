# tsm-forever

Hourly price tracker for WoW Forever (US, RP Horde), built on TradeSkillMaster's free public price files.

- Data: https://public-data.tradeskillmaster.com/forever/us/realm/roleplay-horde/items.csv (realm, updates every few hours) and https://public-data.tradeskillmaster.com/forever/us/region/items.csv (region sale rates, daily). Docs: https://support.tradeskillmaster.com/en_US/api-documentation/tsm-public-web-api
- `collector/collect.py` runs every 20 minutes in GitHub Actions. `.github/workflows/keeper.yml` starts it: GitHub's own cron can drop runs, so the keeper stays up about 5h 15m at a time and starts its own next run (the cron in `collect.yml` is a backup). It saves a snapshot only when TSM has a new scan, then runs the analyzer. To pause everything, disable the Keeper workflow in the Actions tab.
- `collector/analyze.py` compares the newest scan with saved history and flags:
  - **Deals**: cheapest listing at least `dip_pct` under the normal price.
  - **Rising**: market value up `rise_pct_24h` over about a day.
  - **Big moves**: changes of `spike_pct` or more since the last scan.
- It only looks at items that sell regularly in the region and cost under `max_price_gold`. Until about 6 scans are saved, "normal" uses TSM's own market/historical values; after that it uses our own history.
- **Crafting, disenchant and vendor flips**: `collector/tsm_saved.py` pulls recipes and item details from a TSM addon file (only those; never commit the .lua itself), and `collector/profit.py` prices every recipe (sell vs. disenchant) and finds AH listings worth more disenchanted or vendored. Item details are stamped with the addon file's save time and the newest file wins, because hotfixes change vendor prices; vendor prices older than `max_vendor_data_age_days` (config.json) are ignored, so upload a fresh file (`/reload` first) every day or two.
- Output: `reports/latest.md` (full list) and Discord alerts for new signals (needs the `DISCORD_WEBHOOK` repo secret).
- Dashboard: https://bluejakl.github.io/tsm-forever/ (`site/index.html`), rebuilt and published to GitHub Pages after each new scan.
- Claude skill: `.claude/skills/tsm-forever/SKILL.md` tells Claude where the data lives and how to answer price questions. Upload the packaged `.skill` to Claude to use it in chat.
- Settings: `config.json`. Prices in the data are in copper (10,000 copper = 1 gold).

## Auctionator scans (optional)

`collector/auctionator_saved.py <Auctionator.lua>` reads only the price database from an Auctionator addon file (scan in game, `/reload`, then grab `WTF\Account\<ACCOUNT>\SavedVariables\Auctionator.lua`). It writes `data/auctionator_latest.csv` (your lowest price and number listed per item) and `data/auctionator_history.csv.gz` (daily low, high and listed). A newer scan always wins. The dashboard shows it as "Your scan" next to TSM's prices when the scan is under `max_auctionator_age_hours` old. Shopping lists, posting history and settings are never read.
