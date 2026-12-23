# Store Lens regional game data

Store Lens publishes PlayStation Store price summaries and Metascores in 35 countries. Public Store checks and a starter set of price charts work independently of voluntary reports. Check the current offer and edition on the Store before buying.

## What is included

Store Lens bundles a regional index of [Browse](https://store.playstation.com/en-gb/pages/browse) so a new install can sort the default grid locally. Searches, filters and other categories still need Store requests. Missing values sort last. See [coverage by country](coverage.json) for the release snapshot. Each game counts once per storefront where it appears.

- [Starter data](starter.json) contains price statistics derived from public [Deku Deals charts](https://www.dekudeals.com/items/elden-ring) for a selection of games. The region, currency and digital product ID must match. A scheduled run checks up to 50 older charts. An unavailable chart keeps its original date.
- [Archived ratings](ratings.json) maps Store concept IDs to a Metascore and reviewed platform. The October 2025 [StadynR dataset](https://github.com/StadynR/metacritic-reviews-dataset) is used under the [MIT license](SOURCES.txt). Scores are matched by normalized game name with a preference for PS5 over PS4. Translations are linked by concept ID. Bundled price charts can supply newer scores.
- [Daily observations](history) record public Store prices for listings with one identifiable PS4 or PS5 product. Scheduled runs divide the 35 countries into four groups, targeting one scan per country daily. A failed scan contributes no data. Each country file contains a calendar of successful scans and, for each SKU, the lowest observed discount followed by dated price changes. A null price indicates a gap.

Each regional feed has a `games` list for recent charts and user reports. A separate `observed` snapshot contains daily Store observations and backfilled price statistics. Only observed dates in the last year count toward the average. Coverage grows over time. One current price cannot establish a year's average or a previous sale. These checks use public game data and run without browser profiles.

## Rolling price history

[Backfill progress](backfill/progress.json) shows checked listings, usable matches, complete 365-day matches, price days and gaps by country. These counts describe the backfill at collection time and may overlap the starter charts. The rolling totals change as observations age out.

The [queue](backfill/plan.json) covers the listings with a candidate [Deku Deals chart](https://www.dekudeals.com/items/dead-by-daylight) and product IDs in the December 2026 Browse capture. Each entry contains a concept ID, an item slug and groups of countries with identical product lists. A title can locate a chart, but the chart must confirm the currency, country and an exact digital SKU from the group. Ambiguous columns, physical offers, membership prices and histories with fewer than two observations are skipped.

Every six hours the publisher can check up to 900 candidates with requests at least three seconds apart. Failed requests pause the batch. The cursor is saved every 35 checks and at the end of each run. Access or rate limits trigger a pause of at least a day. Future runs resume from that cursor and stop when the finite queue ends. This works independently of contributions.

Regional files under `backfill/` store numeric runs for each verified SKU. Each run gives the first UTC day since 1970, the number of consecutive observed days and the price in local currency. Missing dates break a run. The publisher combines the last 365 dates with [daily Store checks](history), counting each date once with direct Store prices taking priority. The reported `asOf` is the latest actual price date. Sale lows can include earlier verified or inferred discounts.

## Optional sharing

In Store Lens 1.4 or later, open the extension icon and tick **Share game data automatically**. Untick it at any time to stop future uploads and clear unsent batches. No account, fork, personal token or manual export is required.

The extension only contributes local matches checked after consent, including refreshes of previously saved games in supported storefronts. It checks for the first batch after 15 minutes, checks hourly until it has matches and then contributes daily while the browser is running. It retries interrupted transfers.

Users upgrading from 1.3 must opt in again. The extension removes its saved GitHub token. The publisher no longer reads forks. If you previously created a token, [revoke it on GitHub](https://github.com/settings/personal-access-tokens). Any files you previously published in your own fork can remain there.

## Download regional prices

Open **Community prices** in the extension, select a country matching the Store you browse and choose **Load snapshot**. Downloads are independent of sharing. Each country has its own file under [regions](regions). Older clients can use [store-lens.json](store-lens.json).

## Privacy and reliability

The extension encrypts each batch before sending it to the [submission service](https://store-lens-collector.frankiejlyons.chatgpt.site/). Reports include product ID, country, currency, platform, observation dates, price history day count, average price, sale low and Metascore when available. They exclude your account details, searches, filters, titles, URLs, imported records and exact visit times.

Network providers receive ordinary connection information such as IP addresses. The service uses a daily code derived from the network address for rate limiting when available. Only the publisher can read the queued envelopes. The service expires envelopes after 48 hours and removes them on subsequent uploads or publisher reads. Maintainers control the decryption workflow. The public data contains no account names. Game selections can reveal interests, especially in small pools. Records can remain in repository history. Share only information you have permission to publish.

[GitHub Actions](https://github.com/FrankieJLyons/store-lens-data/actions/workflows/publish.yml) checks for updates every six hours. It validates reports and keeps the newest date for each country and product ID. A curated chart wins a same-day tie with reports. Among conflicting reports, the most common exact observation wins. Ties leave the previous result unchanged. One uncontested report can be published. Reports are not independently verified. Records age out of the current feed after seven days. The combined legacy feed is limited to 60,000 recent records. Use regional files for full coverage.
