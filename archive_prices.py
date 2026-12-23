from collections import defaultdict
from datetime import date
from decimal import Decimal
import re

EPOCH = date(1970, 1, 1)
PRODUCT = re.compile(r"[A-Z0-9]{6}-(PPSA|CUSA)[A-Z0-9]{5}_\d{2}-[A-Z0-9_]{16}")


def money(raw):
    value = Decimal(str(raw))
    if not value.is_finite() or not (0 <= value <= 10**9) or value != value.quantize(Decimal(".01")):
        raise ValueError("Invalid price")
    return float(value)


def make_archive(grid, records, country, currency, end, origin):
    products = defaultdict(set)
    for cid, skus in grid.items():
        for sku in skus:
            if PRODUCT.fullmatch(sku):
                products[sku].add(cid)
    observations = defaultdict(dict)
    for sku, iso, price, regular, *flags in records:
        if len(products.get(sku, ())) != 1:
            continue
        stamp = date.fromisoformat(iso)
        age = (end - stamp).days
        if age < 0:
            raise ValueError("Future observation")
        if age >= 365:
            continue
        n = (stamp - EPOCH).days
        price = money(price)
        if flags and flags != [True]:
            raise ValueError("Invalid sale flag")
        value = (price, bool(flags) or (regular is not None and money(regular) > price))
        if observations[sku].get(n, value) != value:
            raise ValueError(f"Conflicting price for {sku} on {iso}")
        observations[sku][n] = value

    result = {}
    for cid, skus in grid.items():
        matches = set(skus).intersection(observations)
        if len(matches) != 1:
            continue
        sku = matches.pop()
        runs, low = [], None
        for n, (price, sale) in sorted(observations[sku].items()):
            if sale and (low is None or price < low):
                low = price
            if runs and runs[-1][0] + runs[-1][1] == n and runs[-1][2] == price:
                runs[-1][1] += 1
            else:
                runs.append([n, 1, price])
        result[sku] = dict(id=cid, platform="ps5" if "-PPSA" in sku else "ps4", low=low, runs=runs)
    return dict(region=country, currency=currency, origin=origin, products=result)
