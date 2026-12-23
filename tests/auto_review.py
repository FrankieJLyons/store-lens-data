"""Offline tests for the source review boundary. All prices here are synthetic."""
from datetime import date
import io
import json
from pathlib import Path
import sqlite3
import sys
import tempfile
import unittest
from unittest.mock import patch
import zipfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT if (ROOT / "review.py").exists() else ROOT / "community"))
import datasets as ds
import review as r
from archives import save

TODAY = date(2026,12,23)
IDS = [f"UP0000-PPSA{i:05}_00-1234567890123456" for i in range(5)]
SOURCE = dict(source=ds.GITHUB, name="example/game-prices", revision="a"*40, files=["data/prices.csv"],
              declarations=["data/prices.csv.license"], license="MIT")
HEADER = "country,currency,productId,store,price,date,format,platform\n"
LOCALES = {"ca":"en-ca"}
MONEY = {"ca":"CAD"}

def row(index=0, stamp="2026-12-23", price=20):
    return f"CA,CAD,{IDS[index]},PlayStation Store,{price},{stamp},digital,PS5\n"


class AutomatedReview(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        for folder in ("imports","history","backfill"):
            (self.root/folder).mkdir()
        save(self.root/"coverage.json", {"ca":{"locale":"en-ca"},"gb":{"locale":"en-gb"}})
        (self.root/"snapshot.js").write_text('global.StoreLensSnapshot={regions:{ca:"CAD",gb:"GBP"}};')
        save(self.root/"imports/gb.json",{"origin":"protected"})
        save(self.root/"backfill/plan.json", {"items":[[str(i),"game",[["ca",[sku]]]] for i,sku in enumerate(IDS)]})
        save(self.root/"history/ca.json", {"region":"ca","dates":["2026-12-23"],
             "products":{sku:[None,["2026-12-23",20]] for sku in IDS}})
        self.csv = (HEADER+row()+row(1)+row(2)+row(0,"2026-11-25",10)).encode()

    def bundle(self, csv=None):
        def read(url, limit):
            self.assertIn("/"+"a"*40+"/",url)
            if url.endswith(".license"):
                return b"SPDX-License-Identifier: CC-BY-4.0\nSPDX-FileCopyrightText: Example Games"
            return csv or self.csv
        with patch.object(r,"Reader",return_value=read):
            return r.collect({"candidates":[SOURCE]}, self.root,TODAY)

    def test_import_verified_date_once_and_preserve_managed_regions(self):
        bundle = self.bundle()
        report, writes, notice = r.review(bundle,self.root,TODAY)
        self.assertEqual(list(writes),["ca"])
        self.assertIn("Example Games",notice)
        self.assertIn("CC-BY-4.0",notice)
        self.assertEqual(report["targets"],{"ca":{"products":1,"added":1}})
        self.assertEqual(report["results"][0]["confirmations"],3)
        self.assertIsNone(writes["ca"]["products"][IDS[0]]["low"])
        save(self.root/"imports/ca.json",writes["ca"])
        replay = r.review(bundle,self.root,TODAY)
        self.assertFalse(replay[1])
        self.assertEqual(replay[0]["results"][0]["reason"],"already-recorded")
        self.assertEqual(replay[2],notice)
        save(self.root/"imports/ca.json",{"origin":"manually managed"})
        self.assertFalse(r.review(bundle,self.root,TODAY)[1])

    def test_independent_evidence_and_conflicts(self):
        for rows,reason in [
            (row()+row()+row(2)+row(3,"2026-12-15"), "insufficient-independent-matches"),
            (row()+row(1)+row(2,price=11),"reference-disagrees"),
            (row()+row(1)+row(2)+row(2,price=11),"conflicting-rows"),
            (row()+row(1)+row(2),"no-missing-dates"),
            (row()+row(1)+row(2)+row(0,"2026-12-01",8000),"price-outlier")]:
            report,writes,_ = r.review(self.bundle((HEADER+rows).encode()),self.root,TODAY)
            self.assertEqual(report["results"][0]["reason"],reason)
            self.assertFalse(writes)
        a,b = self.bundle(),self.bundle(self.csv.replace(b",10,",b",12,"))
        a["files"] += b["files"]
        self.assertFalse(r.review(a,self.root,TODAY)[1])

    def test_unrelated_rows(self):
        base = dict(url=f"https://store.playstation.com/en-ca/product/{IDS[0]}",
                    currency="CAD", date="2026-12-21T00:00:00Z", price="3.99")
        self.assertEqual(r.normalize(base,LOCALES,MONEY,TODAY),["ca",IDS[0],"2026-12-21",3.99,"CAD"])
        for bad in (dict(country="gb"),dict(currency="USD"),dict(price="0"),dict(price="12.345"),
                    dict(date="2026-12-24"),dict(date="2025-12-23"),dict(platform="PS4"),
                    dict(is_ps_plus=True),dict(is_preorder=True),dict(format="disc"),dict(store="Reseller"),
                    dict(available=False),dict(url=base["url"]+"?promo"),dict(sku=IDS[1]),
                    dict(badge="PS Plus"),dict(price="NaN"),dict(url=""),dict(regular_price="7",price="")):
            with self.subTest(bad=bad), self.assertRaises((ValueError,ds.Skip)):
                r.normalize({**base,**bad},LOCALES,MONEY,TODAY)

    def test_only_declared_file_licenses_and_safe_hosts(self):
        self.assertTrue(ds.allowed("https://storage.googleapis.com:443/data"))
        for uri in ("file:///tmp/x","https://127.0.0.1/a","https://huggingface.co.example.org/a",
                    "https://raw.githubusercontent.com@untrusted.org/x","https://storage.googleapis.com:9876/data"):
            self.assertFalse(ds.allowed(uri))
        for filename in ("../game.csv","/abs/price.csv","file.py","price.csv/../price.csv","prices.sql"):
            self.assertFalse(ds.safe_path(filename))
        with self.assertRaises(ds.Skip):
            list(ds.snapshots({**SOURCE,"declarations":[]},lambda *_: self.fail()))
        self.assertFalse(list(ds.snapshots(SOURCE,lambda *_:b"SPDX-License-Identifier: MIT")))
        package = {"resources":[{"path":"data/prices.csv"}],"licenses":[{"name":"CC0-1.0"}]}
        self.assertEqual(ds.declaration(json.dumps(package).encode(),"data/prices.csv",False)[0],"CC0-1.0")
        with self.assertRaises(ds.Skip):
            ds.declaration(json.dumps(package).encode(),"data/other.csv",False)

    def test_sqlite_table_and_reject_view(self):
        file = self.root/"prices.db"
        db = sqlite3.connect(file)
        with db:
            db.execute("CREATE TABLE prices (sku text, store text, region text, date text, price real, currency text)")
            db.execute("INSERT INTO prices VALUES (?, 'PS Store','CA','2026-12-15',12.50,'CAD')",(IDS[1],))
        self.assertEqual(r.parse_file("prices.db",file.read_bytes(),LOCALES,MONEY,TODAY)[0][0][3],12.5)
        with db:
            db.execute("CREATE VIEW another AS SELECT * FROM prices")
        db.close()
        with self.assertRaises(ds.Skip):
            r.parse_file("prices.db",file.read_bytes(),LOCALES,MONEY,TODAY)

    def test_catalog_versions_and_conflicting_licenses(self):
        source = dict(name="example/data", source=ds.KAGGLE, license="CC0-1.0")
        info = dict(ref=source["name"], ownerName="Example", currentVersionNumber=2,
                    totalBytes=8000, licenseName="CC0: Public Domain")
        archive = io.BytesIO()
        with zipfile.ZipFile(archive,"w") as out:
            out.writestr("prices.csv",self.csv)
            out.writestr("../bad.csv",self.csv)
            out.writestr("run.py",b"ignored")
        def fetch(url,*args):
            if "download/" in url:
                self.assertIn("datasetVersionNumber=2",url)
                return archive.getvalue()
            return json.dumps(info).encode()
        files = list(ds.snapshots(source,fetch))
        self.assertEqual(len(files),1)
        self.assertEqual(files[0][0]["revision"],"2")
        with self.assertRaises(ds.Skip):
            list(ds.snapshots({**source,"license":"CC-BY-4.0"},fetch))
        hub = dict(id=source["name"], cardData={"license":"cc0"}, sha="d"*40,siblings=[{"rfilename":"prices.csv"}])
        files = list(ds.snapshots({**source,"source":ds.HUB},lambda url,*_: self.csv if "resolve" in url else json.dumps(hub)))
        self.assertEqual(files[0][0]["revision"],"d"*40)

    def test_artifact_validation(self):
        bundle = self.bundle()
        bundle["files"][0]["meta"]["path"] = "../invalid.csv"
        with self.assertRaises(ValueError):
            r.review(bundle,self.root,TODAY)
        bundle = self.bundle()
        bundle["files"][0]["rows"][-1][3] = -12
        with self.assertRaises(ds.Skip):
            r.review(bundle,self.root,TODAY)


if __name__ == "__main__":
    unittest.main()
