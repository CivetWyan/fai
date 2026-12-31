import json
import unittest
from pathlib import Path

from faiBrain.agent import load_task, progress
from faiBrain.inspect_tools import bounded, detail, know
from faiBrain.model import tokens
from faiBrain.opening import mine_parts, project, queue_step, service_steps, validate
from faiBrain.state import UNKNOWN, view
from faiThink.config import settings
from faiThink.core.blackboard import World
from faiThink.skills.base import footprint


class OpeningTests(unittest.TestCase):
    def setUp(self):
        self.wm = World(settings())
        self.wm.observe(dict(server_tick=3000, mirror_tick=3000), {
            "self": dict(t=3000, surface="nauvis", pos=[0, 0], health=250),
            "inv": dict(t=3000, main=dict(slots=[])),
            "research": dict(t=3000, researched=["steam-power", "electronics"], current=None),
            "view": dict(t=3000, surface="nauvis", origin=[-12, -12], grid=["."*24]*24,
                         entities=[], resources=[dict(name="iron-ore", count=40, amount=4000,
                         tiles=[[x, y, 100] for x in range(1, 9) for y in range(2, 7)])])})

    def test_know_current_version(self):
        with self.assertRaisesRegex(ValueError, "本版"):
            know(item="rocket-control-unit")
        recipe = know(item="automation-science-pack", per_min=8)["recipes"][0]
        self.assertEqual(recipe["inputs_per_min"], {"iron-gear-wheel": 8, "copper-plate": 8})
        self.assertEqual(recipe["unlocked_by"][0]["trigger"]["item"], "lab")
        self.assertEqual(know(tech="automation")["prerequisites"], ["automation-science-pack"])
        self.assertEqual(know(item="copper-cable", per_min=10)["recipes"][0]["inputs_per_min"],
                         {"copper-plate": 5})
        self.assertEqual(know(item="iron-plate")["recipes"][0]["inputs_per_min"]["iron-ore"], 18.75)

    def test_detail_and_pages(self):
        wm = self.wm
        self.assertEqual(detail(wm, "area", [1, 1])["top_left"], [-6, -6])
        self.assertEqual(detail(wm, "resources", "iron-ore")["visible"][0]["omitted"], 24)
        with self.assertRaisesRegex(ValueError, "视野"):
            detail(wm, "area", [70, 70])
        wm.view["enemies"] = [["biter", "unit", n, 0] for n in range(100)]
        data = detail(wm, "enemies")
        page = bounded(wm, dict(id="a"), data)
        self.assertIn("visible", page)
        validate("look", dict(what="overview", ref=page["ref"]))
        page = detail(wm, what="overview", ref=page["ref"])
        parts = []
        while True:
            self.assertLessEqual(tokens(page), 470)
            parts.append(page["json_fragment"])
            if "ref" not in page:
                break
            page = detail(wm, ref=page["ref"])
        self.assertEqual(json.loads("".join(parts)), data)

    def test_detail_by_unit_or_center(self):
        wm = self.wm
        wm.view["entities"] = [dict(name="lab", pos=[2.5, 1.5], unit=9)]
        self.assertEqual(detail(wm, "site", "9")["building"]["unit"], 9)
        self.assertEqual(detail(wm, "site", [0, 0])["buildings"][0]["unit"], 9)

    def test_geometry(self):
        for output, item in (("belt", "transport-belt"), ("chest", "wooden-chest"), ("furnace", "stone-furnace")):
            parts = mine_parts(self.wm, "iron-ore", 2, output, [5, 4])
            self.assertEqual([p["item"] for p in parts[1::2]], [item]*2)
            self.assertEqual(sum(len(footprint(p)) for p in parts), len(set().union(*map(footprint, parts))))

    def test_terrain_and_materials_before_registration(self):
        wm = self.wm
        mine = dict(tool="build_mine", params=dict(ore="iron-ore", drills=1, output="furnace"))
        power = dict(tool="build_power", params=dict(mw=.9))
        with self.assertRaisesRegex(ValueError, "背包还缺"):
            project(wm, mine)
        with self.assertRaisesRegex(ValueError, "直岸"):
            project(wm, power)
        wm.view.update(fluid_legend={"W": "water"}, fluid_grid=["WW" + "."*22]*24)
        with self.assertRaisesRegex(ValueError, "背包还缺"):
            project(wm, power)
        wm.view.update(grid=["X"*24]*24)
        with self.assertRaisesRegex(ValueError, "空地"):
            project(wm, mine)
        self.assertFalse(wm.registry.projects)

    def test_research_preflight_and_proof(self):
        wm = self.wm
        task = load_task(Path(__file__).parents[1] / "evals/tasks/B1-5.json")
        with self.assertRaisesRegex(ValueError, "前置科技"):
            queue_step(wm, dict(tech="automation"))
        with self.assertRaisesRegex(ValueError, "触发"):
            queue_step(wm, dict(tech="automation-science-pack"))
        wm.frames["research"]["researched"].append("automation-science-pack")
        self.assertEqual(queue_step(wm, dict(queue=["automation", "logistic-science-pack"])).args["tech"],
                         "automation")
        wm.frames["research"].update(current="automation", progress=0, queue=["automation"])
        self.assertIsNone(queue_step(wm, dict(tech="automation")))
        self.assertFalse(progress(wm, task)[0]["met"])
        wm.frames["research"]["progress"] = .01
        self.assertTrue(progress(wm, task)[0]["met"])
        wm.frames["research"].update(current="other", progress=.8)
        self.assertFalse(progress(wm, task)[0]["met"])
        wm.frames["research"]["researched"].append("automation")
        self.assertTrue(progress(wm, task)[0]["met"])

    def test_service_checks_before_transfer(self):
        with self.assertRaisesRegex(ValueError, "背包缺"):
            service_steps(self.wm, [1, 2], "feed", "iron-ore", 4)
        with self.assertRaisesRegex(ValueError, "自有"):
            service_steps(self.wm, 1, "empty", "iron-plate", 1)
        with self.assertRaisesRegex(ValueError, "不是燃料"):
            service_steps(self.wm, 1, "fuel", "stone", 1)
        for tool, p in (("service", dict(site=1, do="feed")), ("build_power", dict(mw=-1)),
                        ("look", dict(what="area", target=[1])), ("know", dict(tech="automation", item="lab"))):
            with self.assertRaises(ValueError):
                validate(tool, p)

    def test_assets_and_nonconcurrent_observations(self):
        wm = self.wm
        wm.mem.update(launched=9, finished=["M1.1", "M2.1"])
        wm.frames["world"] = dict(t=3000, platforms=[dict(location="nauvis")])
        wm.frames["research"].update(current="automation", progress=.25)
        wm.frames["research"]["researched"].append("chemical-science-pack")
        wm.research_samples = [(2400, .1)]
        wm.view["entities"].append(dict(name="lab", pos=[1, 2], status="missing_science_packs"))
        wm.registry.owned["old"] = dict(name="assembling-machine-2", surface="nauvis", pos=[3, 3],
                                        recipe="automation-science-pack", last=100, status="full_output")
        wm.event(dict(kind="production", surface="nauvis", t=2999,
                      items_per_minute={"iron-plate": dict(produced_1m=5)}))
        scene = view(wm)
        self.assertNotIn("同时", str(scene["anomalies"]))
        self.assertNotIn("无进展", str(scene["anomalies"]))
        self.assertEqual(scene["machines_last_seen"]["group_observations"]["瓶机"]["recent_1200t"], 0)
        a = scene["assets"]
        self.assertEqual((a["launches"], a["platforms"], a["observed_output_1m"]), (9, 1, ["iron-plate"]))
        self.assertIn("chemical-science-pack", a["key_tech"])
        self.assertIn("M2.1", a["milestones"])
        self.assertLessEqual(tokens(a), 250)
        self.assertLessEqual(tokens(scene), 1800)
        wm.status["server_tick"] += 1800
        self.assertEqual(view(wm)["assets"]["observed_output_1m"], UNKNOWN)
