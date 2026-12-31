"""Regression for a commissioned-looking starter line with an unverified iron inlet."""
import unittest
from unittest.mock import AsyncMock, Mock

from faiThink.core.runtime import Runtime
from faiThink.io.faibuild import FaiBuild
from faiThink.plan.campaign import Campaign
from faiThink.plan.tactician import Tactician
from faiThink.skills.base import Step, part
from faiThink.skills.science import RED, recover_red
from faiThink.tests.offline.helpers import world


def observe(w, elapsed, progress=0, tech="gun-turret"):
    tick = w.tick + elapsed
    research = dict(current=tech, progress=progress, t=tick,
                    researched=[RED, "automation"], researched_count=2)
    w.observe(dict(server_tick=tick, mirror_tick=tick),
              dict(research=research, **{k:dict(w.frames[k], t=tick) for k in ("self","view","inv")}))


def install(w, pid, name, pos, unit, **extra):
    row = dict(name=name, pos=pos, unit=unit, **extra)
    w.view["entities"].append(row)
    w.by_pos[tuple(pos)] = [row]
    w.registry.installed(w.surface, row, pid, w.tick)
    return row


class ResearchRecovery(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        w = self.w = world()
        w.frames["inv"]["main"]["slots"] = [[1, "iron-plate", 100], [2, "copper-plate", 100]]
        lab, box = [1.5,1.5], [1.5,4.5]
        w.registry.register("lab-1", w.surface, w.tick, "lab", [part("lab", *lab)], lab=lab, feeder=box)
        self.machine = install(w,"lab-1","lab",lab,640,status="missing_science_packs")
        self.box = install(w,"lab-1","wooden-chest",box,641,items=[])
        observe(w, 1)

    def test_maintenance_cannot_mask_stall(self):
        w = self.w
        rt = Runtime(Mock(wm=w), Mock(), Mock(minutes=None))
        start = w.tick
        rt.waiting()
        self.assertIn("实验室缺红瓶", w.mem["waiting"])
        observe(w, 300*60)
        for step in (Step("walk_to", {}, {}), Step("take", {"item":"coal"}, {}),
                     Step("fuel", {"item":"coal"}, {})):
            rt.record_action(step, True)
        rt.record_action(Step("place", {}, {}), False)
        observe(w, 300*60)
        w.mem.pop("waiting", None)
        rt.waiting()
        self.assertEqual(rt.idle_since, start)
        self.assertIn("600 秒", w.mem["waiting"])
        self.assertIn("科研进度停滞", w.mem["waiting"])
        observe(w, 10, .1)
        w.mem.pop("waiting", None)
        rt.waiting()
        self.assertFalse(w.research_stalled)
        self.assertEqual(rt.idle_since, w.tick)
        rt.record_action(Step("place", {}, {}), True)
        self.assertIsNone(rt.idle_since)

    async def test_stalled_opening_yields_to_recovery(self):
        w = self.w
        w.cfg["llm"]["enabled"] = False
        observe(w, 1800)
        campaign = Campaign(w, Mock(), Mock(goal="auto", destination=None))
        campaign.start_factory = AsyncMock(return_value=None)
        step = await campaign.next_step()
        campaign.start_factory.assert_awaited_once()
        self.assertEqual(w.mem["active_job"]["name"], "research-recovery")
        self.assertEqual((step.name, step.args["recipe"]), ("craft", RED))

    def test_red_shortage_and_small_batch(self):
        w = self.w
        observe(w, 1799)
        self.assertIsNone(recover_red(w))
        observe(w, 1)
        step = recover_red(w)
        self.assertEqual((step.name,step.args["recipe"],step.args["count"]),
                         ("craft", RED, w.cfg["factory"]["feed_min"]))
        w.me["crafting_queue"] = [[RED, 6]]
        self.assertIsNone(recover_red(w))
        w.me["crafting_queue"] = []
        out = [3.5,3.5]
        w.registry.register("red",w.surface,w.tick,"line",[part("wooden-chest",*out)],outlet=out,product=RED)
        install(w,"red","wooden-chest",out,642,items=[[RED,2]])
        step = recover_red(w)
        self.assertEqual((step.name,step.args["count"]), ("take",2))
        w.frames["inv"]["main"]["slots"].append([3, RED, 2])
        self.assertEqual(recover_red(w).name, "insert")

    def test_do_not_craft_for_wrong_cause(self):
        w = self.w
        observe(w,1800)
        self.assertTrue(w.research_stalled)
        self.box["items"] = [[RED, 1]]
        self.assertIsNone(recover_red(w))
        self.box["items"] = []
        self.machine["status"] = "no_power"
        self.assertIsNone(recover_red(w))
        self.assertIn("断电", w.mem["waiting"])
        self.machine["status"] = "working"
        self.assertIsNone(recover_red(w))
        self.machine["status"] = "missing_science_packs"
        w.mem["factory_bus"] = {"active":True}
        self.assertIsNone(recover_red(w))
        w.mem.pop("factory_bus")
        observe(w, 1, tech="advanced-circuit")
        observe(w, 1800, tech="advanced-circuit")
        self.assertIsNone(recover_red(w))
        observe(w, 1)
        observe(w, 1800)
        self.box["unit"] += 1000
        self.assertIsNone(recover_red(w))


class InterfaceReview(unittest.IsolatedAsyncioTestCase):
    def test_compact_belt_evidence(self):
        fb = FaiBuild()
        external = dict(name="transport-belt", unit=656, dir=8, pos=[-4.5,14.5])
        end = dict(name="transport-belt", unit=640, dir=8, pos=[-4.5,15.5])
        port = dict(kind="input", item="iron-plate")
        def check():
            return fb._call("port_check", "_check", port, end, external)
        self.assertEqual(check(), "details")
        external["belt_out"] = [dict(off_view=True)]
        self.assertEqual(check(), "details")
        external["belt_out"] = []
        self.assertEqual(check(), "disconnected")
        external["belt_out"] = [dict(unit=640)]
        self.assertEqual(check(), "connected")

    async def test_wait_for_new_evidence_then_resume(self):
        w = world()
        observe(w, 1)
        pos = [-4.5,15.5]
        p = w.registry.register("red",w.surface,w.tick,"line",[part("transport-belt",*pos)],
                                original_count=1,request={},checkpoint={},outlet=[3.5,3.5],inputs=[])
        install(w,"red","transport-belt",pos,640)
        t = Tactician(w,Mock())
        link = dict(at=pos,kind="input",item="iron-plate",status="details")
        site = dict(rescan=[dict(focus=[-5,15])],interfaces=[link])
        t.fb.next = AsyncMock(side_effect=[dict(stage="observe",site=site),dict(stage="diagnose")])
        async def run():
            return await t.line("red",RED,6,"iron-plate,copper-plate",[0,0])
        self.assertIsNone(await run())
        self.assertIn("铁板入口",w.mem["waiting"])
        self.assertNotIn("started",p)
        self.assertIsNone(await run())
        self.assertEqual(t.fb.next.await_count,1)
        observe(w,300)
        self.assertIsNone(await run())
        self.assertEqual(p["status"],"commissioning")
        self.assertNotIn("red",t.rechecks)

    def test_walk_only_to_unseen_worksite(self):
        w = world()
        step = Tactician(w,Mock()).review_site("red",dict(site=dict(rescan=[dict(focus=[200,20])])))
        self.assertEqual(step.name,"walk_to")
