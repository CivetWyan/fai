"""Common, two-direction traffic on the 2.x six-tile right-hand grid."""
from copy import deepcopy
from unittest import TestCase

from faiThink.io.faibuild import FaiBuild

TECH=["railway","automated-rail-transportation","fluid-handling","fluid-wagon"]
TURN={"from":"west","to":"south","vehicles":3,"trains_per_min":.7}


class Crossing(TestCase):
    def setUp(self):
        self.fb=FaiBuild()
        self.first=self.line("Cu",[0,1],[1,0],["copper-ore"])
        self.second=self.line("Petro",[203,-180],[0,1],["crude-oil","coal"])

    def line(self,name,pos,heading,wagons):
        return self.fb._call("rail_network","design",pos,heading,440,
                             [dict(id="run",wagons=wagons)],name=name)

    def plan(self,**kw):
        req=dict(kind="rail_join",first=self.first,second=self.second)
        return self.fb._call("projects","plan",{**req,**kw})

    def test_empty_trains_use_the_return_track_and_a_light_crossing_retains_both_lines(self):
        request=deepcopy(self.first)
        q=self.plan(observations={"Cu-run-out":{"cycle_s":64}})
        self.assertEqual(q["center"],[200,4])
        self.assertEqual(q["estimated"],["Petro-run-out"])
        node=q["junction"]
        self.assertEqual(node["style"],"crossing")
        self.assertEqual(node["vehicles"],3)
        self.assertEqual(node["trains_per_min"]["east-west"],60/64)
        self.assertEqual(node["trains_per_min"]["west-east"],60/64)
        self.assertFalse(q["add_rail"] or q["remove_rail"])
        self.assertNotIn("rail",q["materials"])
        self.assertEqual(q["materials"],{"rail-chain-signal":4,"rail-signal":4})
        self.assertEqual(q["services"],self.first["services"]+self.second["services"])
        self.assertEqual(self.first,request)

    def test_turns_and_observed_queues_change_geometry_without_omitting_exit_blocks(self):
        measured={"Petro-run-out":dict(queue=2,cycle_s=60)}
        flat=self.plan(turns=[TURN])
        self.assertEqual(flat["junction"]["style"],"flat-four")
        self.assertEqual(len(flat["add_rail"]),32)
        self.assertEqual(flat["remove_rail"],[])
        for turns,style,ramps in (([],"overpass",4),([TURN],"elevated-left",8)):
            q=self.plan(observations=measured,turns=turns,researched=TECH+["elevated-rail"])
            self.assertEqual(q["junction"]["style"],style)
            self.assertEqual(q["materials"]["rail-ramp"],ramps)
            self.assertTrue(q["remove_rail"])
            self.assertEqual(q["kept_rail"]+len(q["remove_rail"]),
                             len(self.first["rail"])+len(self.second["rail"]))
            self.assertTrue(all(r["item"]=="straight-rail" for r in q["remove_rail"]))
        for extra in (dict(researched=TECH),dict(available=55)):
            q=self.plan(observations=measured,**extra)
            self.assertEqual(q["junction"]["style"],"crossing")
            self.assertIn("capacity",[r["code"] for r in q["validation"]["issues"]])

    def test_reverse_headings_and_reject_short_stubs_foreign_names_and_unverified_rails(self):
        west=self.line("back",[440,7],[-1,0],["iron-ore"])
        north=self.line("up",[197,224],[0,-1],["water"])
        q=self.plan(first=west,second=north)
        self.assertEqual(q["center"],[200,4])
        self.assertFalse(q["add_rail"])
        broken=deepcopy(self.first)
        broken["rail"][24]["x"]+=2
        for change in (dict(first=broken),dict(second=west),dict(available=24),
                       dict(observations={"other":dict(cycle_s=30)}),
                       dict(second=self.line("short",[63,-180],[0,1],["coal"])),
                       dict(second=self.line("Cu",[203,-180],[0,1],["coal"]))):
            with self.assertRaises(ValueError):
                self.plan(**change)
        self.assertFalse(self.plan(researched=TECH[:2])["validation"]["ok"])
