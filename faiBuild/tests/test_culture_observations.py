"""Never diagnose hidden GUI settings from the state of a bin alone."""
from copy import deepcopy
import gzip
import json
from pathlib import Path
import unittest

import diagnose
import grid_observation
import projects
import reconcile
import survey


class BinReview(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        path=Path(__file__).resolve().parents[1]/"data"/"culture-observations.json.gz"
        cls.examples=json.loads(gzip.decompress(path.read_bytes()))

    def test_actual_inventory_and_visible_arm(self):
        before=projects.plan(kind="diagnose",**self.examples["fruitCu20"])
        self.assertEqual(before["present"],before["expected"])
        reasons={why for f in before["findings"] for why in f["reasons"]}
        self.assertTrue({"contaminated_culture_bin","wrong_filter","no_fuel"}.issubset(reasons))
        row,=before["culture_bins"]
        self.assertEqual(row["unexpected"],{"spoilage":178})
        self.assertEqual(row["filter_status"],"mismatch")
        self.assertEqual(row["arm"],[4140.5,1963.5])
        after=projects.plan(kind="diagnose",**self.examples["sortbaseCu20"])
        self.assertEqual(after["culture_bins"][0]["filter_status"],"matched")
        self.assertFalse(after["culture_bins"][0]["unexpected"])
        self.assertNotEqual(after["stage"],"accept")

    def test_no_guess_from_unrelated_gui(self):
        obs=self.examples["fruitCu20"]["observed"]
        inv=obs["inv"]
        arm=inv["opened"]
        for dropped in (None,dict(inv,t=inv["t"]+1),dict(inv,surface="vulcanus"),
                        dict(inv,opened=dict(arm,unit=0)),dict(inv,opened=dict(arm,pos=[0,0]))):
            v=survey.expand_view(dict(obs,inv=dropped))
            e=next(r for r in v["entities"]if r.get("unit")==arm["unit"])
            self.assertNotIn("use_filters",e)
        self.assertFalse(any("use_filters" in e for e in obs["entities"] if e.get("unit")==arm["unit"]))
        mismatch=deepcopy(obs)
        next(e for e in mismatch["entities"] if e.get("unit")==arm["unit"])["use_filters"]=True
        with self.assertRaises(ValueError):survey.expand_view(mismatch)

    def test_repair_detects_known_mismatch_only(self):
        src=self.examples["fruitCu20"]
        q=reconcile.design(**src)
        self.assertTrue(any(e["reason"]=="wrong_filter"for e in q["conflicts"]))
        self.assertFalse(q["validation"]["ok"])
        updated=dict(src["observed"],inv=None)
        revised=reconcile.design(target=src["target"],observed=updated)
        self.assertFalse(any(e["reason"]=="wrong_filter" for e in revised["conflicts"]))
        self.assertNotEqual(q["before_sha256"],revised["before_sha256"])
        report=diagnose.design(target=src["target"],observed=updated)
        self.assertEqual(report["culture_bins"][0]["filter_status"],"unobserved")
        self.assertEqual(report["culture_bins"][0]["unexpected"],{"spoilage":178})

    def test_simultaneous_view_and_inventory(self):
        v=self.examples["fruitCu20"]["observed"]
        arm=v["inv"]["opened"]
        for order in ([v,dict(v,inv=None)],[dict(v,inv=None),v]):
            _,merged=survey.capture(dict(views=order,bounds=[4120,1940,4150,1970]))
            seen=next(e for e in merged["entities"] if e.get("unit")==arm["unit"])
            self.assertFalse(seen["use_filters"])
        a=deepcopy(v)
        a["inv"]["opened"]["use_filters"]=True
        _,merged=survey.capture(dict(views=[a,v],bounds=[4120,1940,4150,1970]))
        self.assertFalse(any(e.get("unit")==arm["unit"]for e in merged["entities"]))

    def test_faido_next_uses_current_inventory_only(self):
        import foreman
        sample=deepcopy(self.examples["fruitCu20"])
        view=sample["observed"]
        inv=view.pop("inv")
        actor=dict(surface="gleba",controller="character")
        request=dict(kind="diagnose",target=sample["target"])
        state=dict(self=actor,view=view,inv={})
        def step(state,**opts):
            return foreman.advance(request,state=state,**opts)
        opening=step(state)
        self.assertEqual(opening["command"]["args"],{"name":"open_gui","args":{"entity":667694}})
        self.assertFalse(step(state,observe_only=True)["command"])
        away=dict(state,self=dict(actor,remote_view=True))
        self.assertFalse(step(away)["command"])
        self.assertFalse(step(dict(state,self=dict(actor,cursor={"name":"iron-plate"})))["command"])
        stale=step(dict(state,inv=dict(inv,t=inv["t"]-10)))
        self.assertEqual(stale["inspection"]["filter_status"],"unobserved")
        current=dict(state,inv=dict(inv,main=dict(items=[["iron-plate",55]])))
        self.assertNotIn("main",foreman._view(current)["inv"])
        blocked=step(current)
        self.assertEqual(blocked["stage"],"conflict")
        self.assertFalse(blocked["command"])
        self.assertEqual(blocked["inspection"]["allow"],["copper-bacteria"])
        fixed=dict(inv,opened=dict(inv["opened"],filters=["copper-bacteria"],use_filters=True))
        after=step(dict(state,inv=fixed))
        self.assertEqual(after["inspection"]["keep"],["copper-bacteria","copper-ore"])
        self.assertEqual(after["inspection"]["filter_status"],"matched")
        self.assertFalse(after["command"])
        self.assertFalse(after["writes_to_game"])

    def test_only_positive_gui_evidence(self):
        spec={"filters":["copper-bacteria"]}
        for e in ({},{"filters":[]},{"filter_mode":"whitelist","use_filters":True},{"filters":{},"use_filters":True}):
            self.assertIsNone(grid_observation.filter_check(spec,e))
        good=dict(filter_mode="whitelist",use_filters=True,filters=spec["filters"])
        self.assertTrue(grid_observation.filter_check(spec,good)["match"])
        for bad in (dict(good,filters={}),dict(good,filter_mode="blacklist"),dict(good,use_filters=False)):
            self.assertFalse(grid_observation.filter_check(spec,bad)["match"])
