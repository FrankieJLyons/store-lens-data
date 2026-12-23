"""Reviewed public PlayStation CSV publishers, separate from generic archive discovery."""
import csv
from datetime import date, datetime, timezone
from decimal import InvalidOperation
from hashlib import sha256
import io
import json
import re

from archive_prices import PRODUCT, money
from archives import grid_for
from datasets import Skip

# Publisher, landing page, specific public download, attribution.
FEEDS = {
    "honestly": ("www.honestlyranked.com", "data/", "data/playstation-prices-by-country.csv", "HonestlyRanked"),
    "bay": ("leonidabay.com", "en/open-data", "datos/precios.csv", "Leonida Bay"),
    "lab": ("leonidalab.com", "data/price-index/", "data/gta6-price-index.csv", "Leonida Lab"),
}
GAME = "10000730"
STANDARD = "-GTAVISTANDARD001"
RELEASE = date(2026,11,19)
BAD_DATA = (Skip, KeyError, ValueError, TypeError, InvalidOperation, OSError, csv.Error, AttributeError)


def metadata(key, digest):
    host, page, path, owner = FEEDS[key]
    if not re.fullmatch(r"[a-f0-9]{64}", digest):
        raise ValueError("Invalid source digest")
    return dict(source=host, name=path, path=path, license="CC-BY-4.0", sha256=digest,
                revision=digest, author=owner)


def read_csv(key, read):
    host, page, path, _ = FEEDS[key]
    base = "https://" + host + "/"
    details = read(base+page, 1_000_000).decode()
    if ("creativecommons.org/licenses/by/4.0/" not in details or "CC BY 4.0" not in details or
            "/"+path not in details):
        raise Skip("license-or-link-changed")
    data = read(base+path, 4_000_000)
    rows = csv.DictReader(io.StringIO(data.decode("utf-8-sig"), newline=""),strict=True)
    if not rows.fieldnames or len(set(rows.fieldnames)) != len(rows.fieldnames):
        raise Skip("bad-price-file")
    return sha256(data).hexdigest(), rows


def prices(key, rows, locales, currencies):
    result = {}
    for row in rows:
        region = row["codigo_pais" if key=="bay" else "country_code"].lower()
        if region not in locales:
            continue
        if key == "honestly":
            concept, iso = row["store_id"], row["date"]
            if not re.fullmatch(r"[0-9]{4,12}",concept) or not re.fullmatch(r"\d{4}-\d\d-\d\d", iso):
                continue
            value, currency = row["price"], row["currency"]
        else:
            concept = GAME
            # The Belgian feeds use the French-language version of the same storefront.
            loc = "fr-be" if region=="be" else locales[region]
            url = f"https://store.playstation.com/{loc}/concept/{GAME}"
            if key == "bay":
                if (row["plataforma"]!="ps5" or row["edicion"]!="estandar" or
                        row["fuente"].rstrip("/") != url):
                    continue
                iso,value,currency = row["fecha_lectura"],row["precio"],row["moneda"]
                if date.fromisoformat(iso) < RELEASE:
                    continue
            else:
                if (row["platform"]!="PlayStation" or row["store_code"]!=loc
                        or row["source_url"].rstrip("/")!=url or row["on_sale"]!="false"):
                    continue
                # No observation timestamp in this CSV. It only corroborates a list price.
                iso,value,currency = None,row["standard_price"],row["currency"]
        if currency != currencies[region] or not re.fullmatch(r"\d{1,8}(?:\.\d{1,2})?",value):
            continue
        value = money(value)
        if value <= 0 or currency=="JPY" and value%1:
            continue
        record = [region,concept,iso,value,currency]
        if (region,concept) in result and result[region,concept]!=record:
            raise Skip("conflicting-rows")
        result[region,concept] = record
    return list(result.values())


def standard(grid):
    matches = [s for s in grid.get(GAME,[]) if PRODUCT.fullmatch(s) and "-PPSA" in s and s.endswith(STANDARD)]
    return matches[0] if len(matches)==1 else None


def product_url(locale,sku):
    return f"https://store.playstation.com/{locale}/product/{sku}"


def sony(read, locale, sku):
    url = product_url(locale,sku)
    html = read(url,2_200_000).decode()
    tags = re.findall(r'<script id="mfe-jsonld-tags"[^>]*>(.*?)</script>',html)
    if len(tags)!=1:
        raise Skip("unknown-product")
    product = json.loads(tags[0])
    offer = product["offers"]
    if product["@type"]!="Product" or product["sku"]!=sku or offer["@type"]!="Offer":
        raise Skip("unknown-product")
    return dict(date=datetime.now(timezone.utc).date().isoformat(), sku=sku, price=money(offer["price"]),
                currency=offer["priceCurrency"], url=url)


def collect(root, locales, currencies, read, lookup=sony, limit=4):
    result = dict(files={}, sony={}, errors={})
    for key in FEEDS:
        try:
            digest, rows = read_csv(key,read)
            result["files"][key] = dict(sha256=digest, rows=prices(key,rows,locales,currencies))
        except BAD_DATA as e:
            result["errors"][key] = str(e) if isinstance(e,Skip) else "unavailable"
    if not {"bay","lab"} <= result["files"].keys():
        return result
    lab = {r[0]:r[3] for r in result["files"]["lab"]["rows"]}
    plan = json.loads((root / "backfill/plan.json").read_text())
    pending = []
    for region,_,stamp,value,_ in result["files"]["bay"]["rows"]:
        if lab.get(region) != value:
            continue
        path = root / "imports" / (region+".json")
        if path.exists():
            old = json.loads(path.read_text())
            n = (date.fromisoformat(stamp)-date(1970,1,1)).days
            if any(p["id"]==GAME and any(a<=n<a+b for a,b,_ in p["runs"]) for p in old["products"].values()):
                continue
        pending.append(region)
    # Rotate unfinished checks, including where the Store didn't match on a previous run.
    if pending:
        start = (datetime.now(timezone.utc).date().toordinal()*limit) % len(pending)
        for region in (pending[start:]+pending[:start])[:limit]:
            sku = standard(grid_for(plan,region))
            if sku:
                try:
                    result["sony"][region] = lookup(read,locales[region],sku)
                except BAD_DATA:
                    result["errors"]["sony"] = "unavailable"
    return result


def verified(region, locale, currency, ref, sample, today):
    """Produce checked additions for the two named price feeds in this country."""
    inputs = sample.get("files",{})
    evidence = {}
    for key, file in inputs.items():
        metadata(key,file["sha256"])
        data = {}
        for cc, concept, iso, price, unit in file["rows"]:
            if (cc!=region or unit!=currency or type(price) not in (int,float) or
                    money(price)<=0 or (unit=="JPY" and price%1) or price>ref.peak*2):
                continue
            if key != "lab" and not 0 <= (today-date.fromisoformat(iso)).days < 365:
                continue
            if concept in data:
                raise ValueError("Duplicate feed observation")
            data[concept] = (iso,price)
        evidence[key] = data
    history = evidence.get("honestly",{})
    if history:
        matches = {}
        for concept,(iso,price) in history.items():
            skus = ref.grid.get(concept,[])
            if len(skus)!=1 or not PRODUCT.fullmatch(skus[0]):
                continue
            sku = skus[0]
            if len(ref.products[sku])!=1 or ref.reserved.get(concept,sku)!=sku:
                continue
            # Independently check every imported price against an actual adjacent
            # Store observation. Never move or infer a date. Overlaps add nothing.
            if ref.price(sku,iso) is not None:
                continue
            if any(abs((date.fromisoformat(day)-date.fromisoformat(iso)).days)==1 and
                   ref.price(sku,day)==price for day in ref.dates):
                matches[sku,iso] = price
        if len(matches)>=3:
            yield "honestly",matches,len(matches)
    bay = evidence.get("bay",{}).get(GAME)
    lab = evidence.get("lab",{}).get(GAME)
    product = sample.get("sony",{}).get(region)
    sku = standard(ref.grid)
    if not (bay and lab and sku and product and len(ref.products[sku])==1 and ref.reserved.get(GAME,sku)==sku):
        return
    observed = date.fromisoformat(product["date"])
    if (product["sku"]!=sku or product["currency"]!=currency or product["url"]!=product_url(locale,sku)
            or not 0 <= (today-observed).days <= 1 or date.fromisoformat(bay[0])<RELEASE
            or not bay[1]==lab[1]==money(product["price"])):
        return
    # The second source has no date. Only count the dated file and the actual live check.
    values = {}
    for day in {bay[0], product["date"]}:
        value = ref.price(sku,day)
        if value is not None and value!=bay[1]:
            return
        if value is None:
            values[sku,day] = bay[1]
    if values:
        yield "bay", values, 1
