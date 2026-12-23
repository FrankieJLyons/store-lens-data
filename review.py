"""Daily, deterministic review of new PS Store price archives."""
import argparse
from bisect import bisect_right
from collections import Counter, defaultdict
from contextlib import closing
import csv
from datetime import date, datetime, timedelta, timezone
from decimal import InvalidOperation
import io
import json
from pathlib import Path
import re
import sqlite3
import subprocess
from tempfile import TemporaryDirectory
import time
import zipfile

from archive_prices import EPOCH, PRODUCT, make_archive, money
from archives import grid_for, save
import price_feeds
from limits import budget, clean, Paused
from datasets import (DOI, KAGGLE, KNOWN, LIMIT, SQLITE, Reader, Skip, credit, license_id, safe_path,
                      snapshots, validate_source)
from discover import rotate

ORIGIN = "Store Lens automated review"
MAX_ROWS = 250_000
MAX_BUNDLE = 32_000_000
MIN_MATCHES = 3
STORE = re.compile(r"https://store\.playstation\.com/([a-z]{2}-[a-z]{2})/product/([A-Z0-9_-]+)/?")
ALIASES = {
    "sku": ("sku", "product_id", "product_code", "psn_id", "content_id", "sony_id"),
    "url": ("url", "product_url", "store_url", "psn_url", "playstation_url", "link"),
    "region": ("region", "country", "country_code", "locale", "storefront"),
    "currency": ("currency", "currency_code"),
    "date": ("date", "observed_date", "scrape_date", "observed_at_utc", "collected_at", "data_coleta"),
    "price": ("price", "price_amount", "current_price", "official_price", "sale_price", "discounted_price"),
    "store": ("store", "official_store", "seller", "merchant", "retailer"),
    "platform": ("platform", "console", "platform_label"),
}
REJECT = re.compile(r"\b(?:pre[- ]?order|ps\s?plus|playstation plus|membership|subscriber|subscription|"
                    r"physical|disc|reseller|keyshop|used|bundle only|out of stock|trial|upgrade only)\b", re.I)


def unique(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise Skip("duplicate-field")
        result[key] = value
    return result


def sqlite_entries(data):
    # Read only fixed ordinary tables. Never run supplied SQL, views or extensions.
    if not data.startswith(b"SQLite format 3\x00"):
        raise Skip("invalid-database")
    with TemporaryDirectory() as temp:
        file = Path(temp) / "prices.sqlite"
        file.write_bytes(data)
        with closing(sqlite3.connect(file.as_uri()+"?mode=ro&immutable=1", uri=True)) as db:
            db.execute("PRAGMA trusted_schema = OFF")
            db.execute("PRAGMA query_only = ON")
            db.execute("PRAGMA mmap_size = 0")
            if hasattr(db,"setconfig") and hasattr(sqlite3,"SQLITE_DBCONFIG_DEFENSIVE"):
                db.setconfig(sqlite3.SQLITE_DBCONFIG_DEFENSIVE, True)
            db.setlimit(sqlite3.SQLITE_LIMIT_LENGTH, 131072)
            db.setlimit(sqlite3.SQLITE_LIMIT_COLUMN, 80)
            db.setlimit(sqlite3.SQLITE_LIMIT_ATTACHED, 0)
            end = time.monotonic() + 8
            db.set_progress_handler(lambda: int(time.monotonic() > end), 10000)
            tables = set()
            for kind, name, sql in db.execute("SELECT type,name,sql FROM sqlite_schema"):
                if kind in {"view","trigger"} or (kind == "table" and
                        not re.match(r"CREATE TABLE\s", sql or "", re.I)):
                    raise Skip("unsupported-schema")
                if kind == "table":
                    tables.add(name)
            db.set_authorizer(lambda op, *args: sqlite3.SQLITE_OK if op in
                              (sqlite3.SQLITE_SELECT,sqlite3.SQLITE_READ) else sqlite3.SQLITE_DENY)
            if {"games","prices"} <= tables:
                # GamePrice-Index layout, with currency supplied by the source.
                cur = db.execute("""SELECT games.product_code AS sku, games.url, games.source AS store,
                    prices.scrape_date AS date, prices.price, prices.currency, prices.badge, prices.out_of_stock
                    FROM games JOIN prices ON games.id = prices.game_id""")
            elif "prices" in tables:
                cur = db.execute("SELECT * FROM prices")
            elif "observations" in tables:
                cur = db.execute("SELECT * FROM observations")
            else:
                raise Skip("unsupported-schema")
            headers = [field[0] for field in cur.description]
            for row in cur:
                if time.monotonic() > end:
                    raise Skip("database-time-limit")
                if not any(isinstance(v,bytes) for v in row):
                    yield unique(zip(headers,row))


def entries(path, data):
    suffix = Path(path).suffix.lower()
    if suffix in SQLITE:
        try:
            yield from sqlite_entries(data)
        except sqlite3.Error:
            raise Skip("unsupported-database")
        return
    text = data.decode("utf-8-sig")
    if suffix in (".csv", ".tsv"):
        stream = csv.reader(io.StringIO(text, newline=""), delimiter="\t" if suffix == ".tsv" else ",", strict=True)
        headers = next(stream, [])
        if len(headers) > 80:
            raise Skip("wide-table")
        for values in stream:
            if len(headers) != len(values):
                raise Skip("uneven-table")
            yield unique(zip(headers, values))
    elif suffix == ".json":
        if len(data) > 6_000_000:
            raise Skip("size-limit")
        rows = json.loads(text, object_pairs_hook=unique)
        if isinstance(rows, dict):
            rows = rows.get("prices", rows.get("observations"))
        if not isinstance(rows, list):
            raise Skip("unsupported-schema")
        yield from rows
    else:
        for line in io.StringIO(text):
            if line.strip():
                yield json.loads(line, object_pairs_hook=unique)


def normalize(row, locales, currencies, today):
    if not isinstance(row, dict) or len(row) > 80:
        raise Skip("unsupported-schema")
    def key(name):
        return re.sub("[ -]+", "_", re.sub(r"([a-z])([A-Z])", r"\1_\2", name.strip()).lower())
    fields = unique((key(k), str(v).strip() if v is not None else "") for k, v in row.items())
    def field(name):
        values = {fields[k] for k in ALIASES[name] if fields.get(k)}
        if len(values) > 1:
            raise Skip("ambiguous-field")
        return next(iter(values), "")
    link = field("url")
    parsed = STORE.fullmatch(link)
    seller = field("store").lower()
    if ((link and not parsed) or (not parsed and not seller) or
            (seller and seller not in {"playstation store", "playstation®store", "ps store"})):
        raise Skip("unconfirmed-store")
    sku, region = field("sku"), field("region").lower().replace("_", "-")
    if parsed:
        locale, product = parsed.groups()
        if (region and region not in {locale, locale[-2:]}) or (sku and sku != product):
            raise Skip("inconsistent-link")
        region, sku = locale, product
    if len(region) == 5 and locales.get(region[-2:]) == region:
        region = region[-2:]
    if region not in locales:
        raise Skip("outside-targets")
    currency = field("currency").upper()
    if currency != currencies[region] or not PRODUCT.fullmatch(sku):
        raise Skip("currency-or-sku")
    platform = "ps5" if "-PPSA" in sku else "ps4"
    if field("platform").lower().replace("playstation ", "ps") not in {"", platform}:
        raise Skip("wrong-platform")
    if any(fields.get(k, "").lower() not in {"", "digital", "download", "game", "full game", "standard"}
           for k in ("format", "price_type", "offer_type", "product_type", "type", "edition_type")):
        raise Skip("special-offer")
    if (any(REJECT.search(fields.get(k, "")) for k in ("badge", "title", "name", "edition", "status", "notes"))
            or any(v.lower() not in {"", "0", "false", "no", "none"} for k, v in fields.items()
                   if re.search(r"plus|membership|subscription|pre_?order|physical|reseller|out_of_stock|exclusive|trial", k))
            or any(fields[k].lower() not in {"true", "1", "yes"} for k in
                   ("is_digital", "in_stock", "available", "is_official") if k in fields)):
        raise Skip("special-offer")
    stamp = field("date")
    if re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(?:\.\d+)?(?:Z|\+00:00)", stamp):
        stamp = datetime.fromisoformat(stamp.replace("Z", "+00:00")).date().isoformat()
    raw = field("price")
    if not re.fullmatch(r"\d{1,8}(?:\.\d{1,2})?", raw):
        raise Skip("invalid-price")
    return validate([region, sku, stamp, money(raw), currency], locales, currencies, today)


def validate(row, locales, currencies, today):
    if not isinstance(row, list) or len(row) != 5:
        raise Skip("invalid-row")
    region, sku, stamp, price, currency = row
    if region not in locales or currency != currencies[region] or not PRODUCT.fullmatch(sku):
        raise Skip("currency-or-sku")
    if not re.fullmatch(r"\d{4}-\d\d-\d\d", stamp) or not 0 <= (today-date.fromisoformat(stamp)).days < 365:
        raise Skip("outside-window")
    if type(price) not in {int, float} or price <= 0 or money(price) != price or (currency == "JPY" and price % 1):
        raise Skip("invalid-price")
    return row


def parse_file(path, data, locales, currencies, today):
    if not safe_path(path) or len(data) > LIMIT:
        raise Skip("unsupported-file")
    rejected, rows = Counter(), []
    for i, row in enumerate(entries(path, data)):
        if i >= MAX_ROWS:
            raise Skip("row-limit")
        try:
            rows.append(normalize(row, locales, currencies, today))
        except Skip as error:
            rejected[str(error)] += 1
        except (ValueError, InvalidOperation, OverflowError):
            rejected["invalid-value"] += 1
    if not rows:
        raise Skip(rejected.most_common(1)[0][0] if rejected else "empty-file")
    return rows, dict(rejected)


def config(root):
    coverage = json.loads((root / "coverage.json").read_text())
    # Use the same country and currency allowlist as the extension.
    currencies = json.loads(subprocess.check_output(
        ["node", "-e", "require('./snapshot.js');console.log(JSON.stringify(StoreLensSnapshot.regions))"], cwd=root))
    locales = {}
    for code, item in coverage.items():
        path = root / "imports" / (code+".json")
        if not path.exists() or json.loads(path.read_text()).get("origin") == ORIGIN:
            locales[code] = item["locale"]
    return locales, currencies


def collect(report, root, today, loader=snapshots):
    locales, currencies = config(root)
    budget.reset(report.get("limits",{}))
    read = Reader()
    bundle = dict(date=today.isoformat(), files=[], skipped=[])
    if "limits" in report:
        bundle["direct"] = price_feeds.collect(root, locales, currencies, read)
    total = 0
    candidates = report["candidates"][:300]
    ready = [c["name"] for c in candidates if c["source"]==DOI and c["name"] not in KNOWN and
             c.get("license") in {"cc-by-4.0","cc0-1.0"}]
    today_dois = rotate(ready,2,today)
    for candidate in candidates:
        validate_source(candidate)
        source = {key: candidate[key] for key in ("source", "name")}
        def reject(reason):
            bundle["skipped"].append(dict(**source, reason=reason))
        if candidate["name"] in ready and candidate["name"] not in today_dois:
            reject("queued-for-rotation")
            continue
        try:
            found = False
            for meta, raw in loader(candidate, read):
                found = True
                try:
                    rows, skipped = parse_file(meta["path"], raw, locales, currencies, today)
                    if len(rows) + total > MAX_ROWS:
                        raise Skip("row-limit")
                    bundle["files"].append(dict(meta=meta, rows=rows, rejected=skipped))
                    total += len(rows)
                except Skip as error:
                    reject(str(error))
                except (ValueError, csv.Error, RecursionError):
                    reject("malformed-data")
            if not found:
                reject("no-supported-file")
        except Skip as error:
            reject(str(error))
        except Paused:
            reject("provider-paused")
        except (OSError, ValueError, TypeError, KeyError, AttributeError, RuntimeError,
                RecursionError, zipfile.BadZipFile, subprocess.SubprocessError):
            reject("source-unavailable")
    bundle["limits"] = budget.state
    return bundle


class Reference:
    """Only direct Store observations and existing chart data can corroborate an archive."""
    def __init__(self, root, region, grid):
        self.grid = grid
        self.products = defaultdict(set)
        for concept, skus in grid.items():
            for sku in skus:
                self.products[sku].add(concept)
        direct = json.loads((root / "history" / (region+".json")).read_text())
        path = root / "backfill" / (region+".json")
        charts = json.loads(path.read_text()) if path.exists() else {"region":region,"products":{}}
        if direct["region"] != region or charts["region"] != region:
            raise ValueError("Wrong reference region")
        self.chart = charts["products"]
        self.reserved = {v["id"]: sku for sku, v in self.chart.items()}
        self.dates = set(direct["dates"])
        self.direct = direct["products"]
        self.peak = max((value for changes in self.direct.values() for _,value in changes[1:] if value), default=0)

    def price(self, sku, iso):
        if iso in self.dates and sku in self.direct:
            changes = self.direct[sku][1:]
            i = bisect_right(changes, iso, key=lambda v: v[0]) - 1
            if i >= 0 and changes[i][1] is not None:
                return changes[i][1]
        day = (date.fromisoformat(iso)-EPOCH).days
        for start, count, value in self.chart.get(sku, {}).get("runs", []):
            if start <= day < start + count:
                return value
        return None

    def check(self, rows):
        matches, seen, values = set(), defaultdict(set), {}
        for _, sku, stamp, value, _ in rows:
            ids = self.products.get(sku, ())
            if len(ids) != 1:
                continue
            concept = next(iter(ids))
            if self.reserved.get(concept, sku) != sku:
                continue
            seen[concept].add(sku)
            if value > self.peak * 2:
                raise Skip("price-outlier")
            if values.get((sku,stamp),value) != value:
                raise Skip("conflicting-rows")
            values[sku,stamp] = value
        ambiguous = {sku for skus in seen.values() if len(skus) > 1 for sku in skus}
        values = {k:v for k,v in values.items() if k[0] not in ambiguous}
        if not values:
            raise Skip("no-unique-edition")
        for (sku,stamp), price in values.items():
            ref = self.price(sku,stamp)
            if ref is not None:
                if ref != price:
                    raise Skip("reference-disagrees")
                matches.add(sku)
        if len(matches) < MIN_MATCHES:
            raise Skip("insufficient-independent-matches")
        # Confirmations alone add no history. Keep only dates absent from our own sources.
        gaps = {k:v for k,v in values.items() if self.price(*k) is None}
        if not gaps:
            raise Skip("no-missing-dates")
        return gaps, len(matches)


def checked_meta(raw):
    validate_source(raw)
    if (not safe_path(raw["path"]) or not re.fullmatch(r"[a-f0-9]{64}", raw["sha256"])
            or not re.fullmatch(r"[1-9]\d{0,11}" if raw["source"] in {KAGGLE,DOI} else r"[a-f0-9]{40}", raw["revision"])):
        raise ValueError("Invalid provenance")
    return dict(source=raw["source"], name=raw["name"], path=raw["path"], sha256=raw["sha256"],
                revision=raw["revision"], author=credit(raw["author"]), license=license_id(raw["license"]))


def previous_values(doc, today):
    values = {}
    for sku, record in doc["products"].items():
        for start,count,price in record["runs"]:
            for n in range(start, start+count):
                day = EPOCH + timedelta(days=n)
                if 0 <= (today-day).days < 365:
                    values[sku, day.isoformat()] = price
    return values


def merge_region(root, region, reference, candidates, currency, today):
    path = root / "imports" / (region+".json")
    old = json.loads(path.read_text()) if path.exists() else None
    if old and (old["origin"] != ORIGIN or old["region"] != region or old["currency"] != currency):
        raise ValueError("Protected archive")
    previous = previous_values(old, today) if old else {}
    ids = {v["id"]:sku for sku,v in old["products"].items()} if old else {}
    if any(sku not in reference.grid.get(cid, ()) for cid,sku in ids.items()):
        raise ValueError("Catalog changed")
    staged, editions = defaultdict(set), defaultdict(set)
    eligible = []
    for audit, rows in candidates:
        try:
            if audit.get("direct"):
                values = rows
            else:
                values, audit["confirmations"] = reference.check(rows)
            fresh = {}
            for key, price in values.items():
                sku = key[0]
                cid = next(iter(reference.products[sku]))
                if previous.get(key, price) != price or ids.get(cid,sku) != sku:
                    raise Skip("previous-import-disagrees")
                if key not in previous:
                    fresh[key] = price
            if not fresh:
                raise Skip("already-recorded")
            for key, price in fresh.items():
                staged[key].add(price)
                editions[next(iter(reference.products[key[0]]))].add(key[0])
            eligible.append((audit,fresh))
        except Skip as error:
            audit["reason"] = str(error)

    clashes = {sku for group in editions.values() if len(group) > 1 for sku in group}
    credits = list(old.get("sources", [])) if old else []
    additions = {}
    for audit, values in eligible:
        if any(len(staged[k]) > 1 or k[0] in clashes for k in values):
            audit["reason"] = "sources-disagree"
            continue
        new = {k:v for k,v in values.items() if k not in additions}
        if not new:
            audit["reason"] = "duplicate-observations"
            continue
        additions.update(new)
        audit.update(reason="accepted", added=len(new))
        for item in [audit["file"], *audit.get("corroboration",[])]:
            if item not in credits:
                credits.append(item)
    if not additions:
        return None
    records = ((sku,iso,value,None) for (sku,iso),value in {**previous, **additions}.items())
    doc = make_archive(reference.grid, records, region, currency, today, ORIGIN)
    if previous_values(doc, today) != {**previous, **additions}:
        raise ValueError("Inconsistent merged archive")
    doc["sources"] = credits
    return doc


def notice(docs):
    text = ["Store Lens automatically imported public PlayStation Store price observations.",
            "Only dated regional prices were retained. Products were matched to Sony IDs,",
            "duplicates and conflicting offers removed, and observations combined into averages.",
            "CC BY 4.0  https://creativecommons.org/licenses/by/4.0/",
            "CC0 1.0    https://creativecommons.org/publicdomain/zero/1.0/"]
    direct = {host:key for key,(host,*_) in price_feeds.FEEDS.items()}
    for region,doc in sorted(docs.items()):
        for entry in doc["sources"]:
            key = direct.get(entry["source"])
            if key:
                m = price_feeds.metadata(key,entry["sha256"])
                host,page,path,owner = price_feeds.FEEDS[key]
                text.extend(["",region.upper()+" — "+owner+" — CC BY 4.0", "https://"+host+"/"+page,
                             "https://"+host+"/"+path,m["sha256"]])
                continue
            m = checked_meta(entry)
            url = f"https://{m['source']}/{m['name']}"
            if m["source"] == KAGGLE:
                url += "/versions/" + m["revision"]
            elif m["source"] != DOI:
                url += "/tree/" + m["revision"]
            text.extend(["",region.upper()+" — "+m["author"]+" — "+m["license"],url,m["path"],m["sha256"]])
    return "\n".join(text) + "\n"


def review(bundle, root, today):
    if not 0 <= (today-date.fromisoformat(bundle["date"])).days <= 1:
        raise ValueError("Stale review")
    locales, currencies = config(root)
    results, groups = [], defaultdict(list)
    seen = Counter()
    for skip in bundle["skipped"]:
        validate_source(skip)
        if not re.fullmatch(r"[a-z-]{1,60}",skip["reason"]):
            raise ValueError("Invalid status")
        seen[skip["source"],skip["name"],skip["reason"]] += 1
    for (host,name,reason), occurrences in seen.items():
        results.append(dict(source=host, name=name, reason=reason, occurrences=occurrences))
    count = 0
    for item in bundle["files"]:
        meta = checked_meta(item["meta"])
        grouped = defaultdict(list)
        count += len(item["rows"])
        if count > MAX_ROWS:
            raise ValueError("Review too large")
        for record in item["rows"]:
            try:
                row = validate(record, locales, currencies, today)
                grouped[row[0]].append(row)
            except Skip as error:
                if str(error) not in {"outside-window","currency-or-sku"}:
                    raise
        for region,rows in grouped.items():
            audit = dict(source=meta["source"], name=meta["name"], region=region, file=meta, rows=len(rows))
            results.append(audit)
            groups[region].append((audit, rows))
    sample = bundle.get("direct",{})
    if sample:
        for region in locales:
            groups.setdefault(region,[])
    plan = json.loads((root / "backfill/plan.json").read_text()) if groups else {}
    writes, docs, targets = {}, {}, {}
    for region,candidates in groups.items():
        ref = Reference(root, region, grid_for(plan,region))
        for key, rows, confirmations in price_feeds.verified(region,locales[region],currencies[region],ref,sample,today):
            def meta_for(name):
                return price_feeds.metadata(name,sample["files"][name]["sha256"])
            meta = meta_for(key)
            audit = dict(source=meta["source"],name=meta["name"],region=region,file=meta,
                         direct=True,confirmations=confirmations,rows=len(rows))
            if key=="bay":
                audit["corroboration"] = [meta_for("lab")]
            results.append(audit)
            candidates.append((audit, rows))
        doc = merge_region(root,region,ref,candidates,currencies[region],today)
        if doc:
            writes[region] = doc
    for region in sorted(locales):
        path = root / "imports" / (region+".json")
        if region in writes:
            docs[region] = writes[region]
        elif path.exists():
            docs[region] = json.loads(path.read_text())
        targets[region] = dict(products=len(docs.get(region,{}).get("products",{})),
                               added=sum(r.get("added",0) for r in results if r.get("region") == region))
    sources = {key:len(sample["files"][key]["rows"]) if key in sample.get("files",{}) else None
               for key in price_feeds.FEEDS} if sample else {}
    return dict(date=today.isoformat(),targets=targets,results=results,feeds=sources), writes, notice(docs) if docs else None


def render(report):
    targets = report["targets"]
    added = sum(v["added"] for v in targets.values())
    reviewed = len({(r["source"],r["name"]) for r in report["results"]})
    reasons = {"no-file-license":"No qualifying data license for the selected files",
               "no-supported-data-license":"Unsupported or missing dataset license",
               "unconfirmed-store":"Could not confirm a PlayStation Store offer",
               "existing-importer":"Already handled separately",
               "no-supported-file":"No supported price file",
               "insufficient-independent-matches":"Fewer than three independent price matches"}
    lines = ["# Automated archive review", "", report["date"]+" UTC", "",
             f"Reviewed {reviewed} candidates for {len(targets)} storefronts.",
             f"{added:,} new dated prices across {sum(v['added']>0 for v in targets.values())} storefronts.",
             "", "Only automatic imports appear here. See [the review rules](../README.md#how-new-sources-qualify) and [all regional feeds](../regions) for the other sources.",
             "", "## Storefronts", "", "| Country | Products in automatic imports | New dated prices |",
             "|---|---:|---:|"]
    for code, values in targets.items():
        lines.append(f"| {code.upper()} | {values['products']:,} | {values['added']:,} |")
    if report.get("feeds"):
        lines += ["","## Direct PlayStation price files","",
                  "These counts precede product verification. Leonida Lab only confirms the standard edition list price. Its export contributes no observation date.",""]
        for key,count in report["feeds"].items():
            host,page,_,author = price_feeds.FEEDS[key]
            label = f"{count} target rows" if count is not None else "unavailable or skipped"
            lines.append(f"- [{author}](https://{host}/{page}) — {label}")
    lines += ["", "## Archive checks", "", "One file can have different outcomes in each country. The existing regional importers run independently.",
              "", "| Dataset | Country | Result | Confirmed products | New dates |", "|---|---|---|---:|---:|"]
    for row in report["results"]:
        name = row["name"]
        reason = reasons.get(row["reason"], row["reason"].replace("-", " "))
        lines.append(f"| [{name}](https://{row['source']}/{name}) | {row.get('region','').upper()} | "
                     f"{reason} | {row.get('confirmations','')} | {row.get('added','')} |")
    return "\n".join(lines)+"\n"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("collect", "apply"))
    parser.add_argument("--root", type=Path, default=Path("."))
    parser.add_argument("--scan", type=Path, default=Path("source-report/candidates.json"))
    parser.add_argument("--bundle", type=Path, default=Path("source-report/review.json"))
    args = parser.parse_args()
    today = datetime.now(timezone.utc).date()
    if args.action == "collect":
        data = collect(json.loads(args.scan.read_text()), args.root, today)
        if len(json.dumps(data).encode()) > MAX_BUNDLE:
            raise ValueError("Bundle too large")
        args.bundle.parent.mkdir(parents=True, exist_ok=True)
        save(args.bundle,data)
        print(len(data["files"]), "files with compatible rows,",len(data["skipped"]),"skipped")
        return
    if args.bundle.stat().st_size > MAX_BUNDLE:
        raise ValueError("Bundle too large")
    data = json.loads(args.bundle.read_text(),object_pairs_hook=unique)
    state = clean(data.get("limits",{}), time.time())
    report,writes,credits = review(data, args.root, today)
    out = args.root / "reviews"
    out.mkdir(exist_ok=True)
    for region,doc in writes.items():
        save(args.root / "imports" / (region+".json"),doc)
    if credits:
        (args.root / "imports/AUTOMATED.txt").write_text(credits)
    save(out/"latest.json",report)
    save(out/"limits.json",state)
    (out/"README.md").write_text(render(report))
    print(sum(v["added"] for v in report["targets"].values()), "new verified prices in", len(writes), "regions")


if __name__ == "__main__":
    main()
