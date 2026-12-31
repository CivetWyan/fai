"""The allowance is tied to actual local cultivation. Recipe stoichiometry is unchanged."""
import unittest
import plan
import projects


class CultureBudget(unittest.TestCase):
    def test_only_local_cultivation(self):
        for item in ["copper-plate","iron-plate","iron-ore","copper-ore"]:
            p=plan.plan(item,30,planet="gleba")
            plain=plan.plan(item,30,planet="gleba",reserve_pct=0)
            b=p["input_budget"]
            self.assertEqual({k:v["recommended"] for k,v in b.items()},{"yumako":20,"jellynut":7})
            self.assertEqual(p["base_inputs"],plain["base_inputs"])
            self.assertLess(plain["input_budget"]["yumako"]["recommended"],7)
            self.assertNotIn("农业瓶"," ".join(p["why"]))
        main=plan.plan("copper-plate",30,planet="gleba",base="copper-ore")
        self.assertEqual(set(main["input_budget"]),{"copper-ore"})
        ext=plan.plan("iron-ore",30,planet="gleba",base=plan.base_for("gleba")|{"bioflux"})
        self.assertEqual(ext["input_budget"]["yumako"]["reserve_pct"],15)
        large=plan.plan("iron-plate",330,planet="gleba")
        self.assertEqual(large["input_budget"]["jellynut"]["reserve_pct"],15)

    def test_limits_and_plant_fuel(self):
        for juice in (0,5,10,16,19.999,20):
            p=plan.plan("copper-plate",60,planet="gleba",supply={"yumako":juice,"jellynut":7})
            self.assertLessEqual(p["input_budget"].get("yumako",{}).get("recommended",0),juice)
            self.assertLessEqual(p["input_budget"].get("jellynut",{}).get("recommended",0),7)
            if juice==0:self.assertEqual(p["per_min"],0)
            if juice==20:self.assertEqual(p["per_min"],60)
        q=projects.plan(kind="powered",item="copper-plate",per_min=30,planet="gleba")
        self.assertFalse(q["first_fill"])
        jelly=[p for p in q["design"]["ports"] if p["kind"]=="input" and p["item"]=="jellynut"]
        self.assertEqual(sum(p["feed_per_min"]for p in jelly),q["feed_per_min"]["jellynut"])
        self.assertEqual(sum(p["feed_per_min"]for p in jelly if p["block"]=="make"),7)
