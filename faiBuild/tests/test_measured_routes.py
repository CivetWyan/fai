"""Match a single physical platform and cold launches with known senders."""
import unittest
import projects


class ShippingEvidence(unittest.TestCase):
    def test_charge(self):
        req=dict(kind="cold_launch",planet="aquilo",load_item="cryogenic-science-pack")
        p=projects.plan(req)
        self.assertTrue(p["automatic_charging"])
        self.assertEqual(p["charging_ports"],1)
        self.assertEqual(p["total_materials"]["roboport"],2)
        self.assertEqual(len(p["startup_per_block"]["charging_ports"]),1)
        self.assertFalse(p["rate_check"]["requires_retest"])
        r=p["evidence"]["records"][0]
        self.assertTrue(r["dedicated_force"])
        self.assertEqual((r["ports"],r["received"]),(2,25000))
        single=projects.plan(dict(req,charging_ports=0))
        self.assertFalse(single["automatic_charging"])
        self.assertTrue(single["rate_check"]["requires_retest"])
        self.assertIn("charging",[i["code"]for i in single["validation"]["issues"]])
        self.assertGreater(p["startup_per_block"]["solid_fuel"],single["startup_per_block"]["solid_fuel"])
        blocked=projects.plan(dict(req,robots=75))
        self.assertFalse(blocked.get("evidence"))

    def test_short_route(self):
        req=dict(kind="flight",mission="aquilo",round_trip=False)
        t=projects.plan(req)["trial_status"]
        self.assertTrue(t["complete_journey_verified"])
        self.assertFalse(t["complete_round_trip_verified"])
        self.assertEqual(t["verified_journeys"][0]["platform"],"bFreight")
        # A different supply does not inherit the departure record.
        custom=projects.plan(dict(req,provisions={"ice":5}))["trial_status"]
        self.assertFalse(custom["complete_journey_verified"])
        self.assertFalse(custom["all_arrived"])

    def test_loadout(self):
        req=dict(kind="flight",mission="edge",template="fd3dc7d7",quality="legendary")
        start=projects.plan(dict(req,feed_priority="original"))["trial_status"]
        self.assertTrue(start["startup_tested"])
        self.assertFalse(start["startup_verified"])
        for mode in ("drive","shared"):
            changed=projects.plan(dict(req,feed_priority=mode))
            self.assertFalse(changed["metrics"]["automatic_candidate"])
            self.assertFalse(changed["departure_authorized"])
            self.assertEqual(len(changed["migration"]["feed_priority"]),2)
            t=changed["trial_status"]
            self.assertTrue(0<t["startup_ready_s"]<5800)
            self.assertTrue(t["startup_verified"])
            self.assertTrue(t["legs"][0]["arrived"])
            self.assertFalse(t["legs"][0]["intact"])
            self.assertFalse(t["complete_journey_verified"])
            custom=projects.plan(dict(req,feed_priority=mode,provisions={"fusion-power-cell":20}))
            self.assertFalse(custom["trial_status"]["startup_tested"])
            self.assertFalse(custom["trial_status"]["legs"][0]["tested"])
