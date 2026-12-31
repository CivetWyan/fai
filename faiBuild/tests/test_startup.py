"""Construction inventory, working fluid and reserves have different clocks."""
import unittest
import commission
import flight

class PlatformStartup(unittest.TestCase):
    def test_selection(self):
        denied=flight.design("edge",include_blueprint=False)
        self.assertFalse(denied["validation"]["ok"])
        self.assertFalse(any(r["automatic_candidate"] for r in denied["alternatives"]))
        chosen=flight.design("edge",quality="legendary",include_blueprint=False)
        self.assertTrue(chosen["validation"]["ok"])
        self.assertTrue(chosen["metrics"]["automatic_candidate"])
        self.assertFalse(chosen["template"].startswith("e66d9d38"))
        q=flight.design("edge",template="e66d9d38",include_blueprint=False)
        self.assertFalse(q["metrics"]["automatic_candidate"])
        self.assertIn("outer_loss",[r["code"] for r in q["validation"]["issues"]])
        self.assertTrue(q["validation"]["ok"])
        v=q["initial_load"]
        self.assertTrue(v["cooling"]and v["unbarrelling"])
        self.assertGreater(v["solar_at_origin_mw"],0)
        self.assertIn("fluoroketone-cold-barrel",q["metrics"]["commissioning_supplies"])
        self.assertFalse(next(s for s in chosen["alternatives"]if s["key"].startswith("ff43"))["automatic_candidate"])
        self.assertGreater(v["transport"]["launches"],0)
        self.assertEqual(v['slots_with_payload'],v['transport']['storage_slots'])
        self.assertFalse(any(x["item"]=="fusion-power-cell"for x in q["manifest"]))

    def test_unsized_user_provisions(self):
        q=flight.design("edge",template="ff43ccc5",provisions={"fusion-power-cell":5},include_blueprint=False)
        self.assertFalse(q["metrics"]["automatic_candidate"])
        self.assertEqual(q["initial_load"]["unbudgeted"],["fluoroketone-cold-barrel"])
        self.assertEqual(q["initial_load"]["initial_coolant"],0)
        q=flight.design("white",provisions={"iron-plate":50000},include_blueprint=False)
        self.assertFalse(q["validation"]["ok"])
        self.assertIn("capacity",[i['code']for i in q["validation"]["issues"]])

    def test_charge(self):
        manifest=[dict(item="fusion-reactor",count=2),dict(item="fusion-generator",count=3)]
        def observe(**options):
            t=dict(reactors=2,generators=3,operating=0,nuclear=0,cold=0,hot=0,plasma=0,max_c=0)
            issues=[]
            q=commission._thermal(dict(thermal=dict(t,**options)),manifest,lambda k,m:issues.append(k))
            return q,issues
        self.assertEqual(observe()[1],["coolant"])
        self.assertEqual(observe(cold=100)[1],["startup"])
        self.assertEqual(observe(cold=100,operating=1)[1],[])
        self.assertEqual(observe(plasma=7)[1],[])
        self.assertEqual(observe(generators=1,plasma=4)[1],["hull"])
        with self.assertRaises(ValueError):observe(operating=3)

    def test_cargo(self):
        q=flight.design("aquilo",include_blueprint=False,payload={"ice":20},spare_slots=4)
        self.assertTrue(q["validation"]["ok"])
        self.assertEqual(q["initial_load"]["source"],"trial")
        self.assertEqual(q["initial_load"]["slots_with_payload"],q["initial_load"]["transport"]["storage_slots"]+5)
        self.assertGreater(q["initial_load"]["transport"]["total_kg"],0)
        self.assertEqual(q["payload"]["storage_slots"],1)
