"""Keep used-up biochamber fuel out of the ore path."""
import unittest

import fb
import integrity
import reconcile


class CultureBins(unittest.TestCase):
    def test_filter_roundtrip(self):
        for item in ("iron-plate","copper-plate"):
            for flow in ("east","west","north","south"):
                with self.subTest(item=item,flow=flow):
                    d=fb.design(item,planet="gleba",per_min=120,origin=(-41,53),flow=flow)
                    self.assertTrue(d["validation"]["ok"],d["validation"])
                    _,mapping=reconcile._mapped(d)
                    by={id(spec):raw for raw,spec in mapping.values()}
                    bins=list(integrity.culture_bins(d["place"]))
                    self.assertTrue(bins)
                    for index,entry,exits,culture,ore in bins:
                        self.assertGreater(d["place"][index]["bar"],0)
                        self.assertEqual(culture,item.replace("plate","bacteria"))
                        self.assertEqual(ore,item.replace("plate","ore"))
                        self.assertEqual(len(exits),1)
                        self.assertEqual(d["place"][entry]["circuit"]["enable_if"][:2],[culture,">="])
                        for arm,only in [(entry,culture),(exits[0],ore)]:
                            raw=by[id(d["place"][arm])]
                            self.assertEqual(raw["filter_mode"],"whitelist")
                            self.assertTrue(raw["use_filters"])
                            self.assertEqual([f["name"]for f in raw["filters"]],[only])

    def test_contamination_and_early_extraction(self):
        d=fb.design("processing-unit",planet="gleba",per_min=15)
        self.assertTrue(d["validation"]["ok"])
        rows=d["place"]
        bins=list(integrity.culture_bins(rows))
        self.assertEqual({b[3]for b in bins},{"iron-bacteria","copper-bacteria"})
        _,entry,exits,culture,ore=bins[0]
        for arm,why,changes in (
            (entry,"culture_filter",dict(filters=[])),
            (entry,"culture_filter",dict(filters=[culture,"spoilage"])),
            (entry,"culture_filter",dict(use_filters=False)),
            (entry,"culture_filter",dict(filter_mode="blacklist")),
            (exits[0],"culture_exit",dict(filters=[culture,ore])),
        ):
            before=rows[arm]
            rows[arm]=dict(before,**changes)
            report=integrity.check(d,d["plan"])
            self.assertFalse(report["ok"])
            self.assertTrue(any(i["code"]==why and i.get("tile") for i in report["issues"]))
            rows[arm]=before

    def test_live_export_and_starter_are_separate(self):
        d=fb.design("iron-bacteria",planet="gleba",per_min=25)
        self.assertTrue(d["validation"]["ok"],d["validation"])
        self.assertFalse(list(integrity.culture_bins(d["place"])))
