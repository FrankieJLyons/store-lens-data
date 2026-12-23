"""Import verified observations from two reviewed CC BY 4.0 sources."""
import argparse
from collections import defaultdict
import csv
from datetime import date, datetime, timedelta, timezone
from hashlib import sha256
import io
import json
from pathlib import Path
import re
import sys
import time
from urllib.error import HTTPError
from urllib.request import Request, urlopen
import zipfile

from archive_prices import EPOCH, PRODUCT, make_archive, money

KAGGLE = "https://www.kaggle.com/api/v1/datasets/"
PILLAO = "pillao/video-game-prices-by-region-stores-vs-resellers"
DUTCH = ("https://raw.githubusercontent.com/Hatseflatsh/nl-game-prijzen-dataset/"
         "2fdfbb3b68fac5547f6982ad1e41ed0d9bd25c87/console-retail-2026-12-01.csv")
DUTCH_SHA = "013a164d6273ab3486a1856a431a9827fd41004145ae804d7c63238f665713cd"
CURRENCIES = {"us": "USD", "de": "EUR", "es": "EUR", "fr": "EUR", "it": "EUR", "pt": "EUR", "nl": "EUR"}
SLUG = re.compile(r"[a-z0-9][a-z0-9-]{0,139}")
SOURCE = {"dutch": "Gocdkey.nl", "pillao": "Pillao Juegos"}
HEADERS = {"User-Agent": "Store-Lens-source-verification/1.0 (+https://addons.mozilla.org/en-US/firefox/addon/ps-store-lens/)"}


def download(url, limit):
    with urlopen(Request(url, headers=HEADERS), timeout=18) as res:
        if not res.geturl().startswith("https://"):
            raise ValueError("Insecure redirect")
        data = res.read(limit + 1)
        if len(data) > limit:
            raise ValueError("Download too large")
        return data


def pillao_rows(data):
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        info = archive.getinfo("game_prices_by_region.csv")
        if not 0 < info.file_size < 48_000_000:
            raise ValueError("Unexpected CSV size")
        with io.TextIOWrapper(archive.open(info), encoding="utf-8-sig") as file:
            for row in csv.DictReader(file):
                country = row["region"].lower()
                if (country not in CURRENCIES or country == "nl" or row["currency"] != CURRENCIES[country]
                        or row["official_store"] != "PlayStation Store" or row["type"] != "juego"
                        or row["platform"] not in {"PS4", "PS5"} or not SLUG.fullmatch(row["game_id"])):
                    continue
                yield country, row["game_id"], row["platform"], row["date"], money(row["official_price"])


def dutch_rows(data):
    for row in csv.DictReader(io.StringIO(data.decode("utf-8-sig"))):
        if (row["store"] != "PlayStation Store" or row["is_official"] != "True" or row["source"] != "official"
                or row["format"] != "digital" or row["platform"] != "playstation" or row["platform_label"] != "PS5"
                or not SLUG.fullmatch(row["slug"])):
            continue
        stamp = datetime.strptime(row["observed_at_utc"], "%Y-%m-%dT%H:%M:%SZ").date()
        if row["release_date"] and date.fromisoformat(row["release_date"]) <= stamp:
            yield "nl", row["slug"], "PS5", stamp.isoformat(), money(row["price_eur"])


def source_rows(source, cache=None):
    if source == "dutch":
        data = (cache / "nl.csv").read_bytes() if cache else download(DUTCH, 400_000)
        if sha256(data).hexdigest() != DUTCH_SHA:
            raise ValueError("Dutch file changed")
        yield from dutch_rows(data)
        return
    metadata = json.loads((cache / "metadata.json").read_bytes() if cache else download(KAGGLE + "view/" + PILLAO, 2_000_000))
    if metadata["ref"] != PILLAO or metadata["licenseName"] != "Attribution 4.0 International (CC BY 4.0)":
        raise ValueError("Pillao attribution or license changed")
    for version in sorted({v["versionNumber"] for v in metadata["versions"] if v["status"] == "Ready"}, reverse=True)[:5]:
        if type(version) is not int or version < 1:
            raise ValueError("Unexpected version")
        if cache:
            data = (cache / f"{version}.zip").read_bytes()
        else:
            time.sleep(3)
            data = download(KAGGLE + "download/" + PILLAO + f"?datasetVersionNumber={version}", 16_000_000)
        yield from pillao_rows(data)


def links_for(country, slug, cache=None):
    if not SLUG.fullmatch(slug) or country not in CURRENCIES:
        raise ValueError("Bad listing")
    if country == "nl":
        name = "dutch-links/" + slug
        url = "https://gocdkey.nl/game/" + slug
        attr = '"url":"'
    else:
        name = "pillao-links/" + country + "-" + slug
        prefix = "" if country == "es" else country + "/"
        url = "https://pillaojuegos.com/" + prefix + "juego/" + slug + "/"
        attr = 'href="'
    if cache:
        file = cache / (name + ".json")
        return json.loads(file.read_text()) if file.exists() else None
    time.sleep(3.2)
    try:
        with urlopen(Request(url, headers=HEADERS), timeout=12) as res:
            if res.geturl() != url:
                return []
            raw = res.read(1_000_001)
            if len(raw) > 1_000_000:
                return []
    except HTTPError as error:
        if error.code == 404:
            return []
        raise
    return sorted(set(re.findall(attr + r'https://store\.playstation\.com/([a-z-]+/(?:product|concept)/[A-Z0-9_-]+)"',
                                 raw.decode("utf-8"))))


def grid_for(plan, country):
    grid = {}
    for cid, _, groups in plan["items"]:
        for codes, skus in groups:
            if country in (codes[i:i+2] for i in range(0, len(codes), 2)):
                grid[cid] = skus
    return grid


def resolve(links, locale, grid):
    if len(links) != 1:
        return None
    prefix, kind, value = links[0].split("/")
    if prefix != locale:
        return None
    if kind == "concept":
        products = grid.get(value, [])
        if len(products) != 1:
            return None
        value = products[0]
    elif kind != "product":
        return None
    return value if PRODUCT.fullmatch(value) else None


def update(grid, rows, links, locale, today, origin, previous=None):
    country = locale.split("-")[1]
    currency = CURRENCIES[country]
    prices = defaultdict(set)
    if previous:
        if (previous["region"], previous["currency"], previous["origin"]) != (country, currency, origin):
            raise ValueError("Existing import belongs to another source")
        for sku, record in previous["products"].items():
            if sku not in grid.get(record["id"], ()):
                raise ValueError("Product identity changed")
            for start, count, price in record["runs"]:
                for day in range(start, start + count):
                    prices[(sku, (EPOCH + timedelta(days=day)).isoformat())].add(price)
    for region, slug, platform, stamp, price in rows:
        if region != country or not price:
            continue
        sku = resolve(links.get(region + "/" + slug, []), locale, grid)
        if sku and platform == ("PS5" if "-PPSA" in sku else "PS4"):
            prices[(sku, stamp)].add(price)
    # Reject conflicting observations, including conflicting versions of the same CSV.
    records = ((sku, stamp, next(iter(values)), None) for (sku, stamp), values in prices.items() if len(values) == 1)
    return make_archive(grid, records, country, currency, today, origin)


def save(path, data):
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, sort_keys=True, separators=(",", ":")) + "\n")
    tmp.replace(path)


def listing_order(targets, saved):
    # Give every storefront a turn, even when another region has hundreds
    # more listings. Prefer new links and those with several observed dates.
    by_country = defaultdict(list)
    for key in sorted(targets, key=lambda k: (k in saved, -len(targets[k]), k)):
        by_country[key.split("/")[0]].append(key)
    for i in range(max(map(len, by_country.values()), default=0)):
        for country in sorted(by_country):
            if i < len(by_country[country]):
                yield by_country[country][i]


def refresh(root, source, today, limit, cache=None):
    out = root / "imports"
    out.mkdir(exist_ok=True)
    file = out / (source + "-links.json")
    saved = json.loads(file.read_text()) if file.exists() else {}
    rows = list(source_rows(source, cache))
    targets = defaultdict(set)
    for region, slug, _, stamp, _ in rows:
        if 0 <= (today - date.fromisoformat(stamp)).days < 365:
            targets[region + "/" + slug].add(stamp)
    if not targets:
        raise ValueError("No current data")
    # Prefer listings observed on several different dates. Recheck old links after 28 days.
    checked = 0
    links = {}
    for key in listing_order(targets, saved):
        if key in saved and (today - date.fromisoformat(saved[key][0])).days < 28:
            links[key] = saved[key][1]
            continue
        if not cache and checked >= limit:
            continue
        found = links_for(*key.split("/"), cache)
        if found is not None:
            checked += 1
            links[key] = found
            saved[key] = [today.isoformat(), found]
            if checked % 10 == 0:
                save(file, saved)
    save(file, {k: v for k, v in saved.items() if k in targets})
    print(source, len(links), "of", len(targets), "listing pages checked")
    coverage = json.loads((root / "coverage.json").read_text())
    plan = json.loads((root / "backfill/plan.json").read_text())
    for region in sorted({r[0] for r in rows}):
        path = out / (region + ".json")
        old = json.loads(path.read_text()) if path.exists() else None
        data = update(grid_for(plan, region), rows, links, coverage[region]["locale"], today, SOURCE[source], old)
        if data["products"] or old:
            save(path, data)
        print(region, len(data["products"]), "products,", sum(r[1] for v in data["products"].values() for r in v["runs"]), "product days")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=Path("."))
    parser.add_argument("--cache", type=Path, help="Local snapshots and link evidence for an offline build")
    parser.add_argument("--limit", type=int, default=45, choices=range(1, 101), metavar="1..100")
    parser.add_argument("--source", choices=SOURCE)
    args = parser.parse_args()
    failed = False
    for provider in [args.source] if args.source else SOURCE:
        try:
            refresh(args.root, provider, datetime.now(timezone.utc).date(), args.limit, args.cache)
        except (OSError, ValueError, KeyError, zipfile.BadZipFile) as error:
            print(provider, "refresh stopped:", type(error).__name__, getattr(error, "code", ""))
            failed = True
    sys.exit(int(failed))
