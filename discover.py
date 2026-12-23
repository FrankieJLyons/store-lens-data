"""Read-only search for bulk PS Store sources. Never run or import candidate code."""
import argparse
from collections import defaultdict
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import re
import subprocess
import sys
from urllib.parse import urlencode
from urllib.error import HTTPError
from urllib.request import Request, urlopen
from limits import HEADERS, Paused, budget

QUERIES = [
    '"playstation store" "price history"', 'PSN "price tracker"', '"store.playstation.com" prices csv',
    '"playstation store" "dataset" prices', '"PS Store" price history', 'PSN "histórico" preço',
    'PSN precios historial', '"PlayStation Store" prezzi', '"PS Store" 価格 履歴',
    '"playstation store" prix historique', 'PSN Preisverlauf', 'PSN historia cen',
    'PSN prices database', '"playstation store" "prices" sqlite',
    '"PlayStation Store" "CC0" price', '"PlayStation Store" "CC BY" prices',
]
SLUG = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]*/[A-Za-z0-9][A-Za-z0-9_.-]*")
PRICE = re.compile(r"price|histor|sales?|discount|deals?|pre[cç]o|precio|psn|playstation|ps[-_]?store|ps[45]|oferta|prix|preis|価格", re.I)
DATA = re.compile(r"\.(?:jsonl?|ndjson|csv|tsv|sqlite3?|db|parquet|sql|xlsx)(?:\.(?:gz|zip|xz))?$", re.I)
EXCLUDE = re.compile(r"(?:^|/)(?:node_modules|\.venv|vendor|dist|locales?|i18n|translations?|package-lock\.json|composer\.lock|\.git)", re.I)
ROOT = Path(__file__).resolve().parent


def github(endpoint, **fields):
    group = budget.start("https://api.github.com",6.5 if endpoint.startswith("search/") else 1.25)
    cmd = ["gh", "api", "--include", "-X", "GET", endpoint]
    for key, value in fields.items():
        cmd.extend(["-f", key + "=" + str(value)])
    result = subprocess.run(cmd, timeout=40, capture_output=True)
    raw = result.stdout.replace(b"\r\n",b"\n")
    head, _, body = raw.partition(b"\n\n")
    lines = head.decode("latin1").splitlines()
    if lines and lines[0].startswith("HTTP/"):
        headers = dict(line.split(": ",1) for line in lines[1:] if ": " in line)
        budget.observe(group,int(lines[0].split()[1]),headers)
    result.check_returncode()
    return json.loads(body)


def public(url, **fields):
    group = budget.start(url,3)
    try:
        with urlopen(Request(url + "?" + urlencode(fields), headers=HEADERS), timeout=30) as f:
            budget.observe(group,f.status,f.headers)
            return json.loads(f.read(4_000_000))
    except HTTPError as error:
        budget.observe(group,error.code,error.headers)
        raise


def rotate(items, slots, today):
    if len(items) <= slots:
        return items
    start = today.toordinal() * slots % len(items)
    return (items[start:]+items[:start])[:slots]


def candidates(tree, locales):
    matches = []
    countries = set()
    for entry in tree:
        name = entry["path"]
        size = entry.get("size", 0)
        if entry["type"] != "blob" or not DATA.search(name) or EXCLUDE.search(name):
            continue
        if size < 1024 or (size < 65536 and not PRICE.search(name)):
            continue
        tokens = set(re.findall(r"[a-z]{2}-[a-z]{2}", name.lower().replace("_", "-")))
        countries.update(loc.split("-")[1] for loc in locales if loc in tokens)
        matches.append((bool(PRICE.search(name)), bool(re.search(r"\.(csv|tsv|json|jsonl|ndjson)$", name, re.I)), size, name))
    return [row[-1] for row in sorted(matches, reverse=True)[:10]], len(matches), sorted(countries)


def inspect_github(since, locales, limit, quick=False):
    found, results, targeted = {}, [], defaultdict(set)
    today = datetime.now(timezone.utc).date()
    queries = [(q, None) for q in rotate(QUERIES[:5],1,today)+rotate(QUERIES[5:],1,today)] + [
        (f'"store.playstation.com/{loc}/"', loc[-2:]) for loc in rotate(sorted(locales),4,today)]
    if quick:
        queries = queries[:2]
    for query, country in queries:
        data = github("search/repositories", q=f"{query} in:readme size:>200 pushed:>={since} fork:false is:public", per_page=100)
        for repo in data["items"]:
            name = repo["full_name"]
            if (repo.get("private") is not False or not SLUG.fullmatch(name)
                    or name.lower() == "frankiejlyons/store-lens-data"):
                continue
            if name not in found:
                found[name] = (repo, set())
            found[name][1].add(query)
            if country:
                targeted[name].add(country)
    def rank(name):
        repo, hits = found[name]
        title = name.split("/")[1]
        return (2 * bool(targeted[name]) + 3 * bool(re.search(r"ps[-_]?(?:n|store|prices|[45])|playstation", title, re.I))
                + 2 * bool(PRICE.search(title)) + min(len(hits), 3) + (repo["size"] >= 1000)
                + bool(repo["license"]) + bool(re.search(r"data|scrap|archive|track", title, re.I)))
    print(f"Found {len(found)} repositories", flush=True)
    inspected = 0
    ranked = sorted(found, key=lambda n: (-rank(n), n))
    # Keep the strongest matches each day and rotate the remaining slots
    # through lower-ranked projects so the search doesn't repeat a fixed cutoff.
    if len(ranked) > limit and not quick:
        fixed = limit * 2 // 3
        tail = ranked[fixed:]
        first = (today.toordinal() * (limit-fixed)) % len(tail)
        ranked = ranked[:fixed] + tail[first:] + tail[:first]
    for name in ranked[:limit]:
        repo = found[name][0]
        if not re.fullmatch(r"[a-zA-Z0-9_.-]+", repo["default_branch"]):
            continue
        try:
            tree = github(f"repos/{name}/git/trees/{repo['default_branch']}", recursive=1)
        except Paused:
            break
        except subprocess.CalledProcessError as e:
            if b"HTTP 404" in e.stderr or b"HTTP 409" in e.stderr:
                continue
            raise
        inspected += 1
        files, count, hints = candidates(tree["tree"], locales)
        if count:
            paths = {e["path"] for e in tree["tree"] if e["type"] == "blob" and e.get("size", 0) <= 65536}
            declarations = sorted(paths.intersection({"datapackage.json", *(f + ".license" for f in files)}))
            revision = None
            if declarations:
                # Resolve an immutable commit before the unauthenticated download job.
                commit = github(f"repos/{name}/commits/{repo['default_branch']}")
                if commit["commit"]["tree"]["sha"] == tree["sha"]:
                    revision = commit["sha"]
            results.append(dict(source="github.com", name=name, license=(repo["license"] or {}).get("spdx_id"),
                                updated=repo["pushed_at"][:10], files=files, count=count,
                                declarations=declarations, revision=revision,
                                regions=sorted(set(hints) | targeted[name])))
            print(name, count, "files", flush=True)
    return results, f"{len(found)} repositories found, {inspected} trees checked"


def catalog(host, since):
    results = {}
    for term in rotate(["playstation", "psn", "ps5 prices", "video game prices"],1,
                       datetime.now(timezone.utc).date()):
        if host == "www.kaggle.com/datasets":
            records = public("https://www.kaggle.com/api/v1/datasets/list", search=term)
        else:
            records = public("https://huggingface.co/api/datasets", search=term, limit=100)
        for row in records:
            name = row.get("ref") or row.get("id")
            updated = (row.get("lastUpdated") or row.get("lastModified") or "")[:10]
            if (row.get("private") or row.get("isPrivate") or not isinstance(name, str)
                    or not SLUG.fullmatch(name) or (updated and updated < since)):
                continue
            title = name + " " + str(row.get("title", ""))
            if not (PRICE.search(title) and re.search(r"game|juego|playstation|ps[45]|\bpsn\b|videogam", title, re.I)):
                continue
            license_id = row.get("licenseName") or next((t[8:] for t in row.get("tags", []) if t.startswith("license:")), None)
            results[name] = dict(source=host, name=name, license=license_id, updated=updated)
    return list(results.values()), f"{len(results)} candidates"


def datacite(since):
    query = ('("PlayStation Store" OR "PS Store" OR "PSN" OR "PS5" OR "PS4" OR "PlayStation") '
             'AND (prices OR pricing OR "price history" OR discounts OR "precios" OR "preços" '
             'OR "Preisverlauf" OR "prijzen" OR "価格" OR "priser" OR "ceny" OR "harga" OR "ราคา")')
    data = public("https://api.datacite.org/dois", query=query, **{
        "resource-type-id":"dataset", "page[size]":100, "sort":"-created"})
    hits = {}
    for row in data["data"]:
        a = row["attributes"]
        doi = row["id"].lower()
        if any(rel["relationType"] == "HasVersion" for rel in a.get("relatedIdentifiers",[])):
            continue
        if (a.get("updated") or "")[:10] < since:
            continue
        zen = re.fullmatch(r"10\.5281/zenodo\.(\d+)",doi)
        fig = re.fullmatch(r"10\.6084/m9\.figshare\.(\d+)\.v(\d+)",doi)
        if not (zen or fig):
            continue
        licenses = a.get("rightsList",[])
        tag = licenses[0].get("rightsIdentifier") if len(licenses)==1 else None
        key = next((rel["relatedIdentifier"] for rel in a.get("relatedIdentifiers",[])
                    if rel["relationType"]=="IsVersionOf"), doi.split(".v")[0])
        hits.setdefault(key,dict(source="doi.org",name=doi,license=tag,updated=a["updated"][:10]))
    # Rotate downloads, including immutable version releases, independently
    # of the daily metadata search. Newer publications sort first.
    matches = list(hits.values())
    return matches, f"{len(data['data'])} records, {len(hits)} versioned Zenodo or Figshare datasets"


def render(report):
    lines = ["# PlayStation Store archive search", "", report["date"] + " UTC", "",
             "The automated review checks dataset licenses, digital offers and regional Sony product IDs. A repository license alone cannot authorize an import.",
             "", "## Search results", ""]
    lines.extend(f"- {k} — {v}" for k, v in report["checks"].items())
    lines += ["", "## Countries", "", "Locale hints come from repository searches and data filenames. They do not establish coverage. Global files may contain additional countries.", ""]
    for region in report["regions"]:
        hints = [x["name"] for x in report["candidates"] if region in x.get("regions", [])]
        lines.append("- " + region.upper() + " — " + (", ".join(hints) or "No explicit locale match"))
    lines += ["", "## Candidates", "", "| Dataset | License label | Last update | Example file |", "|---|---|---|---|"]
    for row in report["candidates"]:
        name = row["name"]
        license_name = re.sub(r"[^a-zA-Z0-9 .()/-]", "", str(row["license"] or "Unknown"))[:70]
        updated = row["updated"] if re.fullmatch(r"\d{4}-\d\d-\d\d", row["updated"]) else "Unknown"
        sample = re.sub(r"[^a-zA-Z0-9._/-]", "", row.get("files", [""])[0])[-80:]
        lines.append(f"| [{name}](https://{row['source']}/{name}) | {license_name} | {updated} | {sample or 'Catalog entry'} |")
    return "\n".join(lines) + "\n"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, default=Path("source-report"))
    parser.add_argument("--quick", action="store_true", help="Short live check with two GitHub searches")
    parser.add_argument("--limit", type=int, default=14, choices=range(1, 15), metavar="1..14")
    args = parser.parse_args()
    root = ROOT if (ROOT / "coverage.json").exists() else ROOT.parent / "dist/community"
    budget.load(root / "reviews/limits.json")
    coverage = root / "coverage.json"
    if not coverage.exists():
        coverage = ROOT.parent / "extension/starter/coverage.json"
    regions = json.loads(coverage.read_text())
    def target(code):
        path = coverage.parent / "imports" / (code + ".json")
        return not path.exists() or json.loads(path.read_text()).get("origin") == "Store Lens automated review"
    locales = [r["locale"] for code, r in regions.items() if target(code)]
    today = datetime.now(timezone.utc).date()
    since = (today - timedelta(days=365)).isoformat()
    report = dict(date=today.isoformat(), regions=sorted(regions), candidates=[], checks={})
    args.out.mkdir(exist_ok=True, parents=True)
    failures = 0
    for host in ("DataCite", "www.kaggle.com/datasets", "huggingface.co/datasets", "github.com"):
        try:
            if host == "DataCite":
                rows, message = datacite(since)
            elif host == "github.com":
                rows, message = inspect_github(since, locales, args.limit, args.quick)
            else:
                rows, message = catalog(host, since)
            report["candidates"].extend(rows)
        except Paused:
            message = "Deferred by provider pause or daily budget"
        except (OSError, ValueError, KeyError, subprocess.SubprocessError) as error:
            message = f"Incomplete scan ({type(error).__name__})"
            failures += 1
        print(host, message, flush=True)
        report["checks"][host] = message
        report["limits"] = budget.state
        (args.out / "candidates.json").write_text(json.dumps(report, indent=2) + "\n")
        (args.out / "README.md").write_text(render(report))
    return int(failures > 0)


if __name__ == "__main__":
    sys.exit(main())
