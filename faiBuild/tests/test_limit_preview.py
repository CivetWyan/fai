"""No implicit infinite inlet after applying the suggested test limits."""
import unittest
import plan
import web
import fb


class LimitPreview(unittest.TestCase):
    def test_all_inputs(self):
        for world,item,rate in (("nauvis","iron-gear-wheel",30),("vulcanus","tungsten-plate",15),
                ("fulgora","electromagnetic-science-pack",20),("gleba","agricultural-science-pack",40),
                ("aquilo","water",600),("space-platform","space-platform-foundation",5)):
            with self.subTest(world=world):
                q=dict(item=item,per_min=rate,planet=world)
                a=web.preview(q)
                self.assertTrue(a["test_limits"])
                self.assertFalse(a["metered_inputs"])
                self.assertEqual(set(a["unlimited_inputs"]),set(a["base_inputs"]))
                supply="，".join(f"{k}:{r}"for k,r in a["test_limits"].items())
                b=web.preview(dict(q,supply=supply))
                self.assertTrue(b["validation"]["ok"])
                self.assertEqual(b["per_min"],rate)
                self.assertIsNone(b["test_limits"])
                self.assertFalse(b["unlimited_inputs"])
                self.assertEqual(set(b["metered_inputs"]),set(b["base_inputs"]))

    def test_user_limits_and_absent_sources(self):
        a=web.preview(dict(item="copper-plate",planet="gleba",per_min=30,supply="yumako:20"))
        self.assertIsNone(a["test_limits"])
        self.assertEqual(a["unlimited_inputs"],["jellynut"])
        for planet,item,base in (("vulcanus","sulfuric-acid",""),("fulgora","water","-ice")):
            q=web.preview(dict(item=item,planet=planet,base=base,per_min=60))
            self.assertIsNone(q["test_limits"])

    def test_culture_start(self):
        for n in ("iron-plate","copper-plate"):
            for r,y,j in ((1,16,6),(5,16,6),(10,16,6),(15,16,6),(30,20,7)):
                a=plan.plan(n,r,planet="gleba")
                self.assertEqual(a["test_limits"],dict(yumako=y,jellynut=j))
                for caps in (dict(yumako=y-1),dict(jellynut=j-.5)):
                    q=plan.plan(n,r,planet="gleba",supply=caps)
                    self.assertLess(q["per_min"],r)
                    for item,k in caps.items():
                        self.assertLessEqual(q["input_budget"].get(item,{}).get("recommended",0),k)
                        if k < {"yumako":16,"jellynut":6}[item]:
                            self.assertEqual(q["per_min"],0)
                            self.assertIn("培养环冷启动"," ".join(q["notes"]))
                        else:self.assertGreater(q["per_min"],0)
            override=plan.plan(n,5,planet="gleba",reserve_pct=20,supply={"yumako":12})
            self.assertEqual(override["per_min"],5)
            self.assertIn("自定义供料余量"," ".join(override["notes"]))
            for r in (10,30,45,60,90,120,150):
                d=fb.design(n,r,planet="gleba")
                self.assertTrue(d["validation"]["ok"])
                policy=next(iter(d["plan"]["ore_windows"].values()))
                self.assertEqual(bool(policy.get("core_limit")),45<=r<=120)
                if "core_limit" in policy:
                    self.assertEqual(policy["seed_flux"],2)
                    controls=[e["circuit"].get("requires") for e in d["place"] if e["item"]=="decider-combinator"]
                    self.assertIn(["bioflux",">=",2],controls)
                    self.assertIn(["nutrients","<",18],controls)
                    self.assertIn(["nutrients","<",9],controls)
        self.assertFalse(plan.plan("iron-plate",90,planet="gleba",base="iron-ore").get("ore_windows"))
