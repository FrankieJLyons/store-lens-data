"""Download bounded public data files only. Do not follow links in dataset contents."""
import hashlib
import io
import json
from pathlib import PurePosixPath
import re
from urllib.error import HTTPError
from urllib.parse import quote, urlsplit
from urllib.request import build_opener, HTTPRedirectHandler, Request
import zipfile

from discover import HEADERS, SLUG
from limits import budget

KAGGLE = "www.kaggle.com/datasets"
HUB = "huggingface.co/datasets"
GITHUB = "github.com"
DOI = "doi.org"
HOSTS = {KAGGLE, HUB, GITHUB, DOI}
SQLITE = {".sqlite", ".sqlite3", ".db"}
TYPES = {".csv", ".tsv", ".json", ".jsonl", ".ndjson"} | SQLITE
LIMIT = 16_000_000
METADATA = 2_000_000
LICENSES = {
    "cc0": "CC0-1.0", "cc0-1.0": "CC0-1.0", "cc0: public domain": "CC0-1.0",
    "cc-by-4.0": "CC-BY-4.0", "attribution 4.0 international (cc by 4.0)": "CC-BY-4.0",
}
KNOWN = {"pillao/video-game-prices-by-region-stores-vs-resellers",
         "10.5281/zenodo.25168056", "10.5281/zenodo.24730734", "10.5281/zenodo.24137895",
         "gocdkeynl/dutch-video-game-prices-2026-ps5switchxboxpc",
         "gocdkey-nl/dutch-video-game-prices-nl", "furkan5e/gameprice-index", "datagusit/psnstoreanalytics"}
# Only fixed data hosts and their delivery services may receive anonymous downloads.
DOMAINS = {"www.kaggle.com", "api.kaggle.com", "storage.googleapis.com", "raw.githubusercontent.com",
           "zenodo.org","api.figshare.com","ndownloader.figshare.com","figshare.com",
           "figshare-production-eu.s3-eu-west-1.amazonaws.com","s3-eu-west-1.amazonaws.com",
           "www.honestlyranked.com","leonidabay.com","leonidalab.com","store.playstation.com",
           "huggingface.co", "cdn-lfs.huggingface.co", "cdn-lfs.hf.co", "cas-bridge.xethub.hf.co"}


class Skip(Exception):
    """Fixed reason codes only. No untrusted text enters logs or reports."""


def allowed(url):
    parsed = urlsplit(url)
    return parsed.scheme == "https" and parsed.netloc.removesuffix(":443") in DOMAINS


class Redirects(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if not allowed(newurl):
            raise Skip("redirect-blocked")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


class Reader:
    def __init__(self):
        self.remaining = 96_000_000
        self.requests = 0
        self.paused = set()
        self.opener = build_opener(Redirects())

    def __call__(self, url, limit=METADATA):
        if not allowed(url):
            raise Skip("host-blocked")
        host = urlsplit(url).hostname
        if host in self.paused:
            raise Skip("provider-paused")
        if self.requests >= 70 or self.remaining < limit:
            raise Skip("download-budget")
        self.requests += 1
        group = budget.start(url,6 if host == "store.playstation.com" else 3)
        try:
            with self.opener.open(Request(url, headers=HEADERS), timeout=18) as response:
                budget.observe(group,response.status,response.headers)
                if host == "store.playstation.com" and response.geturl() != url:
                    raise Skip("redirect-blocked")
                if int(response.headers.get("Content-Length", 0)) > limit:
                    raise Skip("size-limit")
                data = response.read(limit + 1)
                self.remaining -= len(data)
                if len(data) > limit:
                    raise Skip("size-limit")
                return data
        except HTTPError as error:
            budget.observe(group,error.code,error.headers)
            if error.code in (403, 429, 503):
                self.paused.add(host)
            raise


def safe_path(name):
    return (isinstance(name, str) and 0 < len(name) <= 220 and
            re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9 /_.-]*", name) is not None and
            not any(part in {"", ".", ".."} for part in name.split("/")) and
            PurePosixPath(name).suffix.lower() in TYPES)


def license_id(raw):
    if not isinstance(raw, str) or raw.lower() not in LICENSES:
        raise Skip("no-supported-data-license")
    return LICENSES[raw.lower()]


def credit(value):
    if not isinstance(value, str) or not re.fullmatch(r"[\w .,'&()©/-]{1,140}", value) or not value.strip():
        raise Skip("missing-or-custom-credit")
    return value.strip()


def validate_source(source):
    if (source["source"] not in HOSTS or not SLUG.fullmatch(source["name"]) or len(source["name"]) > 160
            or source["name"].lower() == "frankiejlyons/store-lens-data"):
        raise Skip("invalid-source")


def declaration(raw, path, sidecar):
    if sidecar:
        lines = [x.strip() for x in raw.decode("utf-8-sig").splitlines() if x.strip()]
        ids = [x.split(":", 1)[1].strip() for x in lines if x.startswith("SPDX-License-Identifier:")]
        holders = [x.split(":", 1)[1].strip() for x in lines if x.startswith("SPDX-FileCopyrightText:")]
        if len(ids) != 1 or len(holders) > 1 or len(lines) != 1 + len(holders):
            raise Skip("unclear-declaration")
        return license_id(ids[0]), holders[0] if holders else None
    package = json.loads(raw)
    resources = [r for r in package.get("resources", []) if r.get("path") == path]
    if len(resources) != 1:
        raise Skip("resource-not-declared")
    item = resources[0]
    terms = item.get("licenses", package.get("licenses"))
    if not isinstance(terms, list) or len(terms) != 1:
        raise Skip("unclear-declaration")
    tag = license_id(terms[0].get("name"))
    if terms[0].get("path") and terms[0]["path"].rstrip("/") != {
            "CC-BY-4.0": "https://creativecommons.org/licenses/by/4.0",
            "CC0-1.0": "https://creativecommons.org/publicdomain/zero/1.0"}[tag]:
        raise Skip("unclear-declaration")
    people = item.get("contributors", package.get("contributors", []))
    if len(people) > 1 and tag == "CC-BY-4.0":
        raise Skip("missing-or-custom-credit")
    return tag, people[0].get("title") if len(people) == 1 else None


def github_data(candidate, read):
    # A project's repository license alone says nothing about third-party data files.
    name = candidate["name"]
    declarations = set(candidate.get("declarations", []))
    files = [p for p in candidate.get("files", []) if safe_path(p) and
             (p + ".license" in declarations or "datapackage.json" in declarations)]
    if not files:
        raise Skip("no-file-license")
    revision = candidate.get("revision") or ""
    if not re.fullmatch(r"[a-f0-9]{40}", revision):
        raise Skip("invalid-source")
    base = f"https://raw.githubusercontent.com/{name}/{revision}/"
    package = read(base+"datapackage.json", 65536) if "datapackage.json" in declarations else None
    for path in files[:8]:
        sidecar = path + ".license" in declarations
        try:
            claims = []
            if package is not None:
                claims.append(declaration(package, path, False))
            if sidecar:
                claims.append(declaration(read(base+quote(path)+".license", 65536), path, True))
            if len(set(claims)) != 1:
                continue
            tag, author = claims[0]
            owner = credit(author or (name.split("/")[0] if tag == "CC0-1.0" else None))
        except Skip:
            continue
        yield path, read(base+quote(path), LIMIT), revision, tag, owner


def kaggle_data(candidate, read):
    name = candidate["name"]
    root = "https://www.kaggle.com/api/v1/datasets/"
    info = json.loads(read(root + "view/" + name))
    tag = license_id(info["licenseName"])
    if info["ref"] != name or info.get("isPrivate") or tag != license_id(candidate["license"]):
        raise Skip("metadata-changed")
    owner = credit(info.get("creatorName") or info.get("ownerName"))
    version = info["currentVersionNumber"]
    if type(version) is not int or version < 1 or not 0 < int(info["totalBytes"]) <= LIMIT:
        raise Skip("version-or-size")
    raw = read(root+"download/"+name+f"?datasetVersionNumber={version}", LIMIT)
    with zipfile.ZipFile(io.BytesIO(raw)) as archive:
        files = archive.infolist()
        if (len(files) > 100 or sum(f.file_size for f in files) > LIMIT or
                len({f.filename for f in files}) != len(files)):
            raise Skip("unsafe-archive")
        for item in files:
            if safe_path(item.filename) and item.compress_type in (zipfile.ZIP_DEFLATED, zipfile.ZIP_STORED):
                # Never extract members to disk or interpret code from the archive.
                yield item.filename, archive.read(item), str(version), tag, owner


def hub_data(candidate, read):
    name = candidate["name"]
    info = json.loads(read("https://huggingface.co/api/datasets/" + name))
    card = info["cardData"]
    tag = license_id(card.get("license"))
    rev = info["sha"]
    if (info["id"] != name or info.get("private") or info.get("gated") or
            not re.fullmatch(r"[a-f0-9]{40}", rev) or tag != license_id(candidate["license"])):
        raise Skip("metadata-changed")
    owner = credit(card.get("author") or (name.split("/")[0] if tag == "CC0-1.0" else None))
    files = [f["rfilename"] for f in info["siblings"] if safe_path(f["rfilename"])]
    for path in files[:8]:
        url = f"https://huggingface.co/datasets/{name}/resolve/{rev}/" + quote(path)
        yield path, read(url, LIMIT), rev, tag, owner


def snapshots(candidate, read):
    validate_source(candidate)
    if candidate["name"].lower() in KNOWN:
        raise Skip("existing-importer")
    host = candidate["source"]
    if host != GITHUB:
        license_id(candidate.get("license"))
    loaders = {GITHUB: github_data, HUB: hub_data, KAGGLE: kaggle_data, DOI: doi_data}
    for path, data, revision, tag, owner in loaders[host](candidate, read):
        yield dict(source=host, name=candidate["name"], path=path, revision=revision, license=tag,
                   author=owner, sha256=hashlib.sha256(data).hexdigest()), data


def doi_data(candidate, read):
    doi = candidate["name"]
    zen = re.fullmatch(r"10\.5281/zenodo\.(\d+)",doi)
    fig = re.fullmatch(r"10\.6084/m9\.figshare\.(\d+)\.v(\d+)",doi)
    if zen:
        revision = zen[1]
        base = "https://zenodo.org/api/records/" + revision
        info = json.loads(read(base))
        meta = info["metadata"]
        if str(info["id"]) != revision or info["doi"].lower()!=doi or meta["access_right"]!="open":
            raise Skip("metadata-changed")
        tag = license_id(meta["license"]["id"])
        people = meta["creators"]
        files = [(f["key"],int(f["size"]),base+"/files/"+quote(f["key"])+"/content") for f in info["files"]]
    elif fig:
        revision = fig[2]
        base = f"https://api.figshare.com/v2/articles/{fig[1]}/versions/{revision}"
        info = json.loads(read(base))
        if (str(info["id"])!=fig[1] or str(info["version"])!=revision or info["doi"].lower()!=doi
                or not info["is_public"] or info.get("is_embargoed")):
            raise Skip("metadata-changed")
        tag = {"https://creativecommons.org/licenses/by/4.0":"CC-BY-4.0",
               "https://creativecommons.org/publicdomain/zero/1.0":"CC0-1.0"}.get(info["license"]["url"].rstrip("/"))
        people = info["authors"]
        files = [(f["name"],int(f["size"]),"https://ndownloader.figshare.com/files/"+str(int(f["id"])))
                 for f in info["files"] if not f.get("is_link_only")]
    else:
        raise Skip("invalid-source")
    if tag != license_id(candidate["license"]):
        raise Skip("metadata-changed")
    owner = credit(", ".join(p.get("name") or p["full_name"] for p in people))
    for path,size,url in [f for f in files if safe_path(f[0]) and 0<f[1]<=LIMIT][:4]:
        data = read(url, size)
        if len(data) != size:
            raise Skip("metadata-changed")
        yield path, data, revision, tag, owner
