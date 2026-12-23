"""Offline checks for daily scheduling, source restrictions and dated observations."""
from datetime import date, timedelta
from pathlib import Path
import json
import sys
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT if (ROOT / "review.py").exists() else ROOT / "community"))
import datasets
import discover
import limits
import review
import price_feeds as feeds

TODAY = date(2026,12,23)
SKU = "EP1004-PPSA01547_00-GTAVISTANDARD001"
IDS = [f"UP0000-PPSA{i:05}_00-1234567890123456" for i in range(5)]
LOC = {"ca":"en-ca"}
MONEY = {"ca":"CAD"}


class Reference:
    def __init__(self):
        self.peak = 110
        self.grid = {feeds.GAME:[SKU,SKU.replace("STANDARD","ULTIMATE")]}
        self.grid.update({str(i+10000):[sku] for i,sku in enumerate(IDS)})
        self.products = {sku:{cid} for cid,skus in self.grid.items() for sku in skus}
        self.reserved = {}
        self.dates = {"2026-12-23"}

    def price(self, sku, day):
        return 20 if sku in IDS and day in self.dates else None


class DailyTest(unittest.TestCase):
    def test_request_caps_and_cooldowns(self):
        b = limits.Budget()
        url = "https://zenodo.org/api/records/1234"
        with patch("time.time",return_value=1800000000), patch("time.sleep") as wait:
            b.observe(b.start(url),200,{"Retry-After":"60"})
            b.start(url)
            self.assertIn(unittest.mock.call(61),wait.call_args_list)
            b.observe("zenodo",429,{"retry-after":"170000"})
            with self.assertRaises(limits.Paused):
                b.start(url)
            self.assertEqual(b.state["until"]["zenodo"],1800170000)
            b.state["counts"]["github"]=limits.CAPS["github"]
            with self.assertRaises(limits.Paused):
                b.start("https://api.github.com")
            b.observe("sony",200,{"X-RateLimit-Limit":"100","X-RateLimit-Remaining":"7","X-RateLimit-Reset":"90"})
            with self.assertRaises(limits.Paused):
                b.start("https://store.playstation.com")
            self.assertEqual(b.start("https://api.datacite.org"),"datacite")
            tomorrow = limits.clean(b.state,1800086400)
            self.assertEqual(tomorrow["counts"],{})
            self.assertIn("zenodo",tomorrow["until"])

    def test_daily_rotation_and_data_versions(self):
        targets = list(range(26))
        selected = {i for n in range(7) for i in discover.rotate(targets,4,TODAY+timedelta(days=n))}
        self.assertEqual(selected,set(targets))
        attrs = {"updated":"2026-12-12","rightsList":[{"rightsIdentifier":"cc-by-4.0"}]}
        rows = [dict(id="10.5281/zenodo.1",attributes={**attrs,"relatedIdentifiers":[{"relationType":"HasVersion"}]}),
                dict(id="10.5281/zenodo.2",attributes=attrs),
                dict(id="10.6084/m9.figshare.123.v2",attributes=attrs),
                dict(id="10.5281/zenodo.2/../etc",attributes=attrs)]
        with patch.object(discover,"public",return_value={"data":rows}):
            results,_ = discover.datacite("2025-12-23")
        self.assertEqual([x["name"] for x in results],["10.5281/zenodo.2","10.6084/m9.figshare.123.v2"])

    def test_zenodo_and_figshare_use_fixed_hosts(self):
        for doi in ["10.5281/zenodo.22","10.6084/m9.figshare.33.v2"]:
            meta = {"id":22,"doi":doi,"metadata":{"access_right":"open","license":{"id":"cc-by-4.0"},
                    "creators":[{"name":"Source"}]},"files":[{"key":"prices.csv","size":3}]}
            if "figshare" in doi:
                meta.update(id=33,version=2,is_public=True,license={"url":"https://creativecommons.org/licenses/by/4.0/"},
                            authors=[{"full_name":"Source"}],files=[{"name":"prices.csv","id":43,"size":3,
                            "downloadUrl":"https://unrelated.invalid/"}])
            def read(url,limit=None):
                self.assertTrue(datasets.allowed(url))
                return b"row" if limit else json.dumps(meta)
            target = dict(source="doi.org",name=doi,license="cc-by-4.0")
            item, = list(datasets.snapshots(target,read))
            self.assertEqual(review.checked_meta(item[0])["author"],"Source")
            with self.assertRaises(datasets.Skip):
                list(datasets.snapshots({**target,"license":"cc0"},read))

    def test_standard_edition_requires_all_three_checks(self):
        body = {"@type":"Product","sku":SKU,"offers":{"@type":"Offer","price":109,"priceCurrency":"CAD"}}
        def read(url,limit):
            return ('<script id="mfe-jsonld-tags" type="application/ld+json">'+json.dumps(body)+'</script>').encode()
        sony = feeds.sony(read,"en-ca",SKU)
        sony["date"] = TODAY.isoformat()
        sample = dict(files={k:dict(sha256="a"*64,rows=[["ca",feeds.GAME,d,109,"CAD"]]) for k,d in
                      [("bay","2026-12-03"),("lab",None)]},sony={"ca":sony})
        def checked():
            return list(feeds.verified("ca","en-ca","CAD",Reference(),sample,TODAY))
        self.assertEqual(checked()[0][1],{(SKU,"2026-12-03"):109,(SKU,"2026-12-23"):109})
        for key,value in (("price",10),("sku",IDS[0]),("currency","USD"),("date","2026-12-10")):
            sample["sony"]["ca"] = {**sony,key:value}
            self.assertEqual(checked(),[])
        sample["sony"]["ca"]=sony
        sample["files"]["lab"]["rows"][0][3]=99
        self.assertEqual(checked(),[])
        body["sku"]=IDS[0]
        with self.assertRaises(datasets.Skip):
            feeds.sony(read,"en-ca",SKU)

    def test_regional_snapshot_needs_unique_sku_and_matching_price(self):
        ref = Reference()
        entries = [["ca",str(10000+i),"2026-12-22",20,"CAD"] for i in range(5)]
        sample = {"files":{"honestly":dict(rows=entries,sha256="d"*64)}}
        def checked():
            return list(feeds.verified("ca","en-ca","CAD",ref,sample,TODAY))
        entries[0][3]=22
        ref.grid["10001"].append(SKU)
        _,values,n = checked()[0]
        self.assertEqual(n,3)
        self.assertEqual({sku for sku,_ in values},set(IDS[2:]))
        self.assertEqual({day for _,day in values},{"2026-12-22"})
        entries[2][2]="2026-12-19"
        self.assertEqual(checked(),[])

    def test_license_change_and_edition_filters(self):
        with self.assertRaises(datasets.Skip):
            feeds.read_csv("bay",lambda *_:b"All rights reserved")
        base = dict(codigo_pais="CA", plataforma="ps5", edicion="estandar",moneda="CAD",precio="109",
                    fecha_lectura="2026-12-03",fuente="https://store.playstation.com/en-ca/concept/"+feeds.GAME)
        bad = [{**base,**change} for change in (dict(plataforma="xbox"),dict(edicion="ultimate"),
               dict(moneda="USD"),dict(fecha_lectura="2026-10-19"),dict(fuente=base["fuente"].replace("en-ca","en-us")))]
        self.assertEqual(len(feeds.prices("bay",[base,*bad],LOC,MONEY)),1)


if __name__=="__main__":
    unittest.main()
