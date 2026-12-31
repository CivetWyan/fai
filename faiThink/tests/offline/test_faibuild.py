import unittest

from faiThink.io.faibuild import FaiBuild
from faiThink.tests.offline.helpers import world


class Integration(unittest.IsolatedAsyncioTestCase):
    async def test_locked_not_terrain(self):
        fb = FaiBuild()
        for item in ("iron-gear-wheel", "automation-science-pack"):
            goal = dict(kind="line", planet="nauvis", item=item, per_min=6, base="iron-plate",
                        area=dict(origin=[0,0], rows=["."*128]*128), researched=[])
            p = await fb.plan(goal)
            self.assertFalse(p["validation"]["ok"])
            self.assertIn("unknown_source", {i["code"] for i in p["validation"]["issues"]})
        q = await fb.plan(dict(goal, item="iron-gear-wheel", researched=["automation"]))
        self.assertTrue(q["validation"]["ok"])
        tiny = await fb.plan(dict(goal, item="iron-gear-wheel", researched=["automation"],
                                  area=dict(origin=[0,0], rows=[".."])))
        self.assertIn("area", {i["code"] for i in tiny["validation"]["issues"]})

    async def test_frame_and_progress(self):
        w = world("start")
        fb = FaiBuild()
        request = dict(kind="line", planet="nauvis", item="iron-gear-wheel", per_min=60,
                       base="iron-plate", survey_options=dict(bounds=[20,3,43,19]))
        self.assertEqual((await fb.next(request))["stage"], "observe")
        self.assertEqual((await fb.next(request, fb.state_from_wm(w)))["stage"], "blocked")
        w.frames["research_full"] = world("gear").frames["research_full"]
        with self.assertRaises(ValueError):
            w.frames["research"]["researched_count"] = 1
            fb.state_from_wm(w)
        w.frames["research"]["researched_count"] = len(w.frames["research_full"]["researched"])
        state = fb.state_from_wm(w)
        self.assertEqual(state["inv"]["main"]["slots"][0][3], "normal")
        review = await fb.next(request, state)
        self.assertEqual(review["stage"], "review")
        cp = review["checkpoint"]
        self.assertEqual((await fb.next(request, state, cp, False))["stage"], "supply")
        self.assertEqual((await fb.next(dict(request, per_min=99), state, cp))["stage"], "replan")
        self.assertFalse(review["writes_to_game"])

    async def test_refuse_stale(self):
        w = world()
        w.status["server_tick"] += 1000
        with self.assertRaises(ValueError):
            FaiBuild.state_from_wm(w)

    async def test_import_omits_only_nondirectional_fields(self):
        w = world("pending_import")
        await FaiBuild().plan(dict(kind="line", planet="nauvis", item="iron-gear-wheel", per_min=10,
                                   base="iron-plate"))
        import foreman
        preview = w.frames["inv"]["cursor_bp"]
        entities = []
        for name, x, y, *rest in preview["list"]:
            entity = dict(name=name, position=dict(x=x, y=y), direction=rest[0] if rest else 0)
            if name == "assembling-machine-2":
                entity.update(recipe="electronic-circuit", direction=12)
            if name == "small-electric-pole":
                entity.update(direction=12)
            entities.append(entity)
        bp = dict(entities=entities, label=preview["label"])
        self.assertTrue(foreman._cursor_matches(preview, bp))
        machine = next(e for e in entities if e["name"] == "assembling-machine-2")
        for recipe in ("electric-engine-unit", "unknown"):
            machine["recipe"] = recipe
            self.assertFalse(foreman._cursor_matches(preview, bp))
        machine["recipe"] = "electronic-circuit"
        belt = next(e for e in entities if e["name"] == "transport-belt")
        belt["direction"] = (belt["direction"]+4) % 16
        self.assertFalse(foreman._cursor_matches(preview, bp))
        belt["direction"] = (belt["direction"]-4) % 16
        next(e for e in preview["list"] if e[0] == "small-electric-pole").append(4)
        self.assertFalse(foreman._cursor_matches(preview, bp))
