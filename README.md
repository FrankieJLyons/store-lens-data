# Store Lens regional game data

Store Lens publishes PlayStation Store price summaries and Metascores in 35 countries. Public Store checks and a starter set of price charts work independently of voluntary reports. Check the current offer and edition on the Store before buying.

## What is included

Store Lens bundles a regional index of [Browse](https://store.playstation.com/en-gb/pages/browse) so a new install can sort the default grid locally. Searches, filters and other categories still need Store requests. Missing values sort last. See [coverage by country](coverage.json) for the release snapshot. Each game counts once per storefront where it appears.

- [Starter data](starter.json) contains price statistics derived from public [Deku Deals charts](https://www.dekudeals.com/items/elden-ring) for a selection of games. The region, currency and digital product ID must match. A scheduled run checks up to 50 older charts. An unavailable chart keeps its original date.
- [Archived ratings](ratings.json) maps Store concept IDs to a Metascore and reviewed platform. The October 2025 [StadynR dataset](https://github.com/StadynR/metacritic-reviews-dataset) is used under the [MIT license](SOURCES.txt). Scores are matched by normalized game name with a preference for PS5 over PS4. Translations are linked by concept ID. Bundled price charts can supply newer scores.
- [Daily observations](history) record public Store prices for listings with one identifiable PS4 or PS5 product. Scheduled runs divide the 35 countries into four groups, targeting one scan per country daily. A failed scan contributes no data. Each country file contains a calendar of successful scans and, for each SKU, the lowest observed discount followed by dated price changes. A null price indicates a gap.

Each regional feed has a `games` list for independently checked charts. A separate `observed` snapshot contains daily Store observations and backfilled price statistics. Only observed dates in the last year count toward the average. Coverage grows over time. One current price cannot establish a year's average or a previous sale. These checks use public game data and run without browser profiles.

## Rolling price history

[Backfill progress](backfill/progress.json) shows checked listings, usable matches, complete 365-day matches, price days and gaps by country. These counts describe the backfill at collection time and may overlap the starter charts. The rolling totals change as observations age out.

The [queue](backfill/plan.json) covers the listings with a candidate [Deku Deals chart](https://www.dekudeals.com/items/dead-by-daylight) and product IDs in the December 2026 Browse capture. Each entry contains a concept ID, an item slug and groups of countries with identical product lists. A title can locate a chart, but the chart must confirm the currency, country and an exact digital SKU from the group. Ambiguous columns, physical offers, membership prices and histories with fewer than two observations are skipped.

Every six hours a single worker checks up to 1,800, then 3,600, then 5,400 candidates as full batches succeed. Each batch stops after 275 minutes at most. Requests start at least three seconds apart. Adjacent checks for the same regional URL reuse one response, with independent SKU verification. No prices are copied between countries.

The worker saves the cursor locally every 300 checks and commits it to GitHub at the end of a run. It stops early when the provider asks it to wait or reports 10% or less of its quota remaining. HTTP 403 and 429 trigger at least a day of rest. A longer provider pause takes priority. The starter refresh shares this pause. The next scheduled batch after a pause is capped at 900. A run can finish early because of response times, missing access or service limits.

## Additional price sources

The [automated review](https://github.com/FrankieJLyons/store-lens-data/actions/workflows/sources.yml) is scheduled daily at 05:17 UTC. It checks direct PlayStation price files and searches the [DataCite index](https://commons.datacite.org/) for versioned Zenodo and Figshare releases. The [latest report](reviews/README.md) lists additions and skipped sources. The scripts use no AI service. The 26 target storefronts remain eligible even after their first observations arrive.

### Direct PlayStation price files

- [HonestlyRanked](https://www.honestlyranked.com/data/) publishes a daily PlayStation CSV with concept IDs and local prices. An edition qualifies only if the regional catalog has a single product and the same price was independently recorded on an adjacent date. At least three such matches are required per country. Only the actual CSV date is added. This check can miss short sales.
- [Leonida Bay](https://leonidabay.com/en/open-data) publishes dated prices for GTA VI. The standard PS5 edition has a distinct regional SKU. The price must agree with the [Leonida Lab price index](https://leonidalab.com/data/price-index/) and a current Sony offer for that exact SKU and currency. Only the dated Bay observation and an actual Sony check count. Leonida Lab supplies a cross-check without adding a date. A single game in a country provides no evidence about the rest of the catalog.

All three are dedicated CC BY 4.0 adapters. The importer checks that each publisher's data page still links the file and licence. It skips mismatches, keeps one value per product and date, and stores credits in [AUTOMATED.txt](imports/AUTOMATED.txt). Newly discovered archives use the separate rules below.

### Daily request limits

The script checks each direct publisher with two requests at most. It limits follow-up Sony requests to four per run, six seconds apart, for unverified observations. It makes one DataCite search and rotates up to two eligible DOI releases each day. GitHub searches rotate through two broad queries and four storefronts daily with a maximum of 14 repository trees. Each of Kaggle and Hugging Face gets one rotating search. All 26 storefronts remain eligible for prices in every file.

Search and file downloads share [provider counters and pauses](reviews/limits.json). Requests are paced per provider. The script monitors quota headers, waits for short provider pauses, and saves longer pauses. A 403, 429 or 503 pauses the provider for at least 24 hours. Limits and shared runner traffic can change, so the script may skip a source and retry it later.

The read-only job searches public catalogs and downloads bounded snapshots from fixed hosts. It never runs code from candidates. A second job checks the extracted prices against the latest regional data, then publishes verified additions and a report. A short manual check exercises both jobs without publishing. The writer shares the publisher's queue, which keeps changes to regional feeds in order.

### How new sources qualify

1. The source must declare CC0 1.0 or CC BY 4.0 for the data. A GitHub archive needs a matching entry in a root `datapackage.json` or a per-file `.license` declaration with an SPDX identifier. A repository license alone is insufficient. Kaggle and Hugging Face must confirm the same dataset license at download time. A CC BY source needs a usable creator credit. These checks rely on publisher declarations and cannot establish ownership.
2. The importer accepts UTF-8 CSV, TSV, JSON arrays, JSON Lines and supported SQLite price tables. Individual downloads are limited to 16 MB. A row must have a Sony regional product URL or an explicit PlayStation Store seller, region and full product ID. It needs a currency, an ISO date or UTC timestamp and a positive decimal price. Platform and country must agree. Membership offers, resellers, physical copies, ambiguous editions and future dates are excluded.
3. Each file must match independently recorded prices for at least three distinct products in the same country, on the same dates. Daily Store observations take priority over verified charts. Automated imports never count as confirmation. A contradictory observation blocks that file for that country. A match sample cannot guarantee every historical price is correct.
4. Only missing product dates inside the past 365 days are eligible. Multiple copies count once. Conflicting new files are withheld. Existing imports are preserved if a source changes, disappears or fails review. Accepted observations supply prices only. They never imply a sale or fill intervening dates. The regular chart queue continues for all games.

For accepted files the regional import records the source revision, file digest and license. The publisher writes `imports/AUTOMATED.txt` for credit in new extension builds. The [machine-readable report](reviews/latest.json) records the latest decisions. A run with zero additions is valid. Insufficient independent matches can resolve in a later scan as the verified history grows.

The price publisher checks approved public sources at the 00:23 UTC run. The scripts use no AI or paid API. All source checks are independent of browser contributions. The scripts use these archives in addition to the UK sample.

- [PSNStoreAnalytics](https://github.com/DataGusIT/PSNStoreAnalytics/tree/93de04ac8a2f3415bf87e75e70d6f37a44fd9920) supplies a fixed Brazilian promotion sample from 9 January and 6 April 2026. A promotion is evidence for a sale low. The archive's estimated regular prices are excluded. This sample can bias averages downwards.
- [Gocdkey.nl](https://github.com/Hatseflatsh/nl-game-prijzen-dataset) supplies a Dutch digital price sample observed in November 2026. Its December export is pinned by file hash. Retail copies and pre-release offers are excluded.
- [Pillao Juegos](https://www.kaggle.com/datasets/pillao/video-game-prices-by-region-stores-vs-resellers) publishes weekly snapshots. The importer checks up to five recent versions for digital PlayStation Store offers in Spain, France, Germany, Italy, Portugal and the US. Spain and Germany can have separate prices in the same currency. Neither reseller offers nor the pooled Latin America region enter the import.

For the Dutch and Pillao datasets, the importer checks the publisher's link against the country and product list in the [regional queue](backfill/plan.json). A Sony concept link qualifies only when that country lists a single product. The SKU and platform must agree. Each source gets up to 45 new link checks per daily run, spaced by at least 3.2 seconds. A rate-limit response ends that source's run. Links are cached for 28 days. Duplicate dates count once and conflicting prices for the same product and date are excluded. Each observed price counts for that date alone. These imports do not replace full-year chart lookups.

To repeat the search locally with Python 3.11+, Node and GitHub CLI access, run `python3 -B discover.py` and `python3 -B review.py collect`. Inspect the candidate list in `source-report/README.md`. Run `python3 -B review.py apply` to verify the bundle and update local imports and the report. Run `python3 -B archives.py` to refresh the separate Dutch and Pillao snapshots. See [credits and licenses](imports/NOTICE.txt).

The UK feed includes a [GamePrice-Index archive](https://github.com/Furkan5E/GamePrice-Index/tree/4bdceca8d5c0f4d37d1e31f77a93751784c8df9f) of UK bestseller observations from 46 dates in November and December 2026. See the [source and license](imports/NOTICE.txt). The importer excludes preorders and unavailable offers and requires an exact UK product URL and a unique edition match. The sample can favor games during promotions. These partial observations fill missing days. Direct Store observations take priority over historical charts, which take priority over the imported price for the same date. An imported history stays eligible for a full-year chart lookup. The queue's live match counts exclude independent imports.

Regional files under `backfill/` store numeric runs for each verified SKU. Each run gives the first UTC day since 1970, the number of consecutive observed days and the price in local currency. Missing dates break a run. The publisher combines the last 365 dates with [daily Store checks](history), counting each date once with direct Store prices taking priority. The reported `asOf` is the latest actual price date. Sale lows can include earlier verified or inferred discounts.

## Optional sharing

In Store Lens 1.4 or later, open the extension icon and tick **Share game data automatically**. Untick it at any time to stop future uploads and clear unsent batches. No account, fork, personal token or manual export is required.

The extension only contributes local matches checked after consent, including refreshes of previously saved games in supported storefronts. It checks for the first batch after 15 minutes, checks hourly until it has matches and then contributes daily while the browser is running. It retries interrupted transfers.

Users upgrading from 1.3 must opt in again. The extension removes its saved GitHub token. The publisher no longer reads forks. If you previously created a token, [revoke it on GitHub](https://github.com/settings/personal-access-tokens). Any files you previously published in your own fork can remain there.

## Download regional prices

Open **Community prices** in the extension, select a country matching the Store you browse and choose **Load snapshot**. Downloads are independent of sharing. Each country has its own file under [regions](regions). Older clients can use [store-lens.json](store-lens.json).

## Privacy and reliability

The extension encrypts each batch before sending it to the [submission service](https://store-lens-collector.frankiejlyons.chatgpt.site/). From version 1.6.4, each suggestion includes only the country and product ID. Earlier versions may send currency, platform, observation dates, price summaries and Metascore. They exclude your account details, searches, filters, titles, URLs, imported records and exact visit times.

Network providers receive ordinary connection information such as IP addresses. The service uses a daily code derived from the network address for rate limiting when available. Only the publisher can read the queued envelopes. The service expires envelopes after 48 hours and removes them on subsequent uploads or publisher reads. Maintainers control the decryption workflow. The public data contains no account names. Game selections can reveal interests, especially in small pools. Records can remain in repository history. Share only information you have permission to publish.

[GitHub Actions](https://github.com/FrankieJLyons/store-lens-data/actions/workflows/publish.yml) checks for updates every six hours. It checks the format of each batch, rejects unexpected fields and ignores prices and scores submitted by clients. Reports can suggest games already in the public catalog. Repeating a suggestion gives it no extra weight. The verification process receives deduplicated product keys through a pipe without the inbox credentials. It gets listing links from the public plan, then checks the publisher's usual source for the country, product ID and currency. A missing match leaves the listing unchanged.

Up to 20 of the 50 chart refreshes per scheduled run can check suggestions. These share the regular provider cooldown. Public feeds only include independently sourced figures. The first upgraded run discards unverified reports from current feeds. Older commits may still contain them. Records age out of the current feed after seven days. The combined legacy feed is limited to 60,000 recent records. Use regional files for full coverage.
