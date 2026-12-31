"""Input conservation at launch sites and strict replay of actual full cargo arrivals."""
import unittest
from collections import Counter
from unittest.mock import patch

import project_evidence as evidence
import project_web
import projects


class LaunchSupply(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.cases={z["id"]:z["request"]for z in project_web.examples()}

    def test_metered_raw_entrances(self):
        for key in ("zone-nauvis","zone-fulgora","zone-gleba","zone-vulcanus"):
            with self.subTest(key=key):
                q=projects.plan(self.cases[key])
                self.assertTrue(q["validation"]["ok"])
                self.assertEqual(q["rate_check"]["scope"],"metered_delivery")
                ledger=next(t for t in q["evidence"]["records"] if t["scope"]=="metered_delivery")
                self.assertGreater(ledger["meter_seconds"],9000)
                for row in ledger["branches"]:
                    self.assertLessEqual(row["sent"],row["per_min"]*ledger["meter_seconds"]/60+.011)
                rates=q["feed_per_min"]
                self.assertEqual(rates,q["resources_by_planet"][q["planet"]])
                self.assertFalse({"low-density-structure","rocket-fuel","processing-unit"}&rates.keys())
                if key=="zone-fulgora":
                    self.assertEqual(set(rates),{"scrap","heavy-oil"})
                ports=q["design"]["ports"]
                self.assertEqual(len(q["port_feeds"]),sum(p["kind"]=="input" for p in ports))
                sums,shares=Counter(),Counter()
                for row in q["port_feeds"]:
                    i=row["index"]
                    self.assertEqual(ports[i]["kind"],"input")
                    self.assertEqual(row["block"],ports[i]["block"])
                    self.assertGreater(row["feed_per_min"],0)
                    sums[row["item"]]+=row["feed_per_min"]
                    shares[row["item"]]+=row["feed_share"]
                for item,n in rates.items():
                    self.assertAlmostEqual(n,sums[item],4)
                    self.assertAlmostEqual(shares[item],1,8)

    def test_integrated_block_is_part_of_supply_match(self):
        r=dict(kind="district",world="fulgora",case="unit",sha256="same",goal={"kind":"rocket"},
               metered_per_min={"scrap":100},branches=[dict(block="sort",item="scrap",consumer="sorter",per_min=100)])
        q=dict(kind="district",planet="fulgora",validation={"ok":True},blueprint_sha256=r["sha256"],
               goal=r["goal"],feed_per_min={"scrap":100},port_feeds=[
                   dict(block="sort",item="scrap",consumer="sorter",feed_per_min=100)])
        with patch.object(evidence,"library",return_value=dict(version="test",records=[r])):
            self.assertTrue(evidence.lookup(q))
            q["port_feeds"][0]["block"]="other"
            self.assertFalse(evidence.lookup(q))

    def test_orbital_clocks(self):
        for key,batch in (("orbital",1000),("polar",1000),("quantum",200)):
            request=self.cases["dispatch-"+key]
            q=projects.plan(request)
            self.assertTrue(q["covered"])
            self.assertEqual(q["receiving"],"orbit")
            self.assertEqual(q["received_per_batch"],batch)
            self.assertTrue(all(e["confirmed"]%batch==0 for e in q["orders"]))
            self.assertEqual(projects.call(dict(request,cargo_item="steel-plate"))["status"],"blocked")
            late=projects.plan(dict(request,orders=[dict(at_s=1,count=batch)]))
            self.assertFalse(late["covered"])
            self.assertEqual(late["orders"][0]["confirmed"],0)
        # The older shared-force record may still be used as a historical
        # observation, but cannot prove one isolated launcher's cargo.
        request=dict(self.cases["dispatch-polar"],source=self.cases["polar-metal"],cargo_item="lithium-plate")
        self.assertEqual(projects.call(request)["status"],"blocked")


    def test_all_metered_launch_dates(self):
        for w,total,shortage in [("nauvis",41000,1000),("gleba",36000,5000),("vulcanus",43000,0),("fulgora",13000,0)]:
            q=self.cases["dispatch-zone-"+w]
            sample=projects.plan(q)
            self.assertEqual(sample["additional_stock"],shortage)
            self.assertEqual(sample["receiving"],"orbit")
            self.assertEqual(sample["experiments"][0]["total_received"],total)
            self.assertTrue(all(t["confirmed"]%1000==0 for t in sample["orders"]))
            self.assertEqual(sample["covered"],shortage==0)

    def test_no_shared_mutable_receipt(self):
        trial=dict(kind="district",world="fulgora",case="fixture",sha256="sample",goal={"kind":"rocket"},
                   extra={"place":[1,2],"context":["a"]})
        q=dict(kind="district",planet="fulgora",validation={"ok":True},blueprint_sha256=trial["sha256"],goal=trial["goal"])
        with patch.object(evidence,"library",return_value=dict(version="test",records=[trial])):
            a=evidence.lookup(q)
            a["records"][0]["extra"].pop("place")
            a["records"][0]["extra"]["context"].clear()
            self.assertEqual(evidence.lookup(q)["records"][0]["extra"],{"place":[1,2],"context":["a"]})

    def test_strict_single_line(self):
        r=self.cases["dispatch-single"]
        q=projects.plan(r)
        self.assertEqual(q["experiments"][0]["case"],"screened-screenblock150")
        self.assertEqual(q["additional_stock"],36)
        self.assertTrue(projects.plan(dict(r,stock=36))["covered"])
        self.assertFalse(projects.plan(dict(r,stock=35))["covered"])
        other=dict(r,source=dict(r["source"],reserve_pct=13.214))
        self.assertEqual(projects.call(other)["status"],"blocked")
        retired=projects.plan(kind="steady",planet="gleba",item="processing-unit",per_min=40,
                              equipment={"electromagnetic-plant":10},margin_pct=4,sample_case="balance-redHalf")
        self.assertEqual(retired["status"],"blocked")
        self.assertEqual(retired["validation"]["issues"][0]["code"],"superseded")
