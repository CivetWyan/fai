"""Peaceful construction must survive the old 29/60 magazine refill checkpoint."""
from collections import Counter
import unittest
from unittest.mock import Mock, patch

from faiThink.core.registry import position, slot_key
from faiThink.plan import district, security
from faiThink.plan.scheduler import Job, Scheduler
from faiThink.skills.base import part
from faiThink.skills.district import procure
from faiThink.skills.military import AMMO
from faiThink.tests.offline.test_defense import base, tower


def site():
    w = base()
    w.mem["goal"] = "auto"
    w.mem["milestone"] = "M1.7"
    w.mem["power"] = dict(capacity_kw=900,load_kw=335.8)
    w.frames["research"]["researched"].extend(["electronics","stone-wall","electric-mining-drill","logistics","logistic-science-pack"])
    w.mem["under_attack"] = w.tick-10800
    for i,ore in enumerate(("coal","iron-ore","copper-ore")):
        x = i*10+.5
        parts = [part("electric-mining-drill",x,y,"east") for y in (.5,3.5)]
        parts += [part("transport-belt",x+2,y+.5,"south") for y in range(5)]
        p=w.registry.register("bus-mine-"+ore,w.surface,w.tick,"belt-mine",parts,resource=ore,label=ore)
        p["status"]="building" if not i else "planned"
    w.registry.register("bus-power",w.surface,w.tick,"belt-power",[part("steam-engine",50,10)])["status"]="planned"
    w.mem["factory_bus"] = dict(jobs=["bus-mine-coal","bus-power","bus-mine-iron-ore","bus-mine-copper-ore"])
    w.registry.projects["bus-mine-coal"]["shopping"]={"electric-mining-drill":2}
    return w


class IndustrialPriority(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.w=w=site()
        self.row=row=tower(w)
        row.update(health=400,max_health=400)
        row["ammo"]=[[AMMO,29]]
        w.registry.refresh(w)
        key=slot_key(w.surface,row["pos"])
        w.registry.owned[key]["refilling"]=True
        w.local["refill_goal"]=dict(key=key,since=w.tick-100)
        w.frames["inv"]["main"]["slots"]=[[1,"iron-plate",30],[2,"copper-plate",50],[3,"repair-pack",10]]

    async def test_peaceful_order_survives_refill_and_iron_shortage(self):
        w=self.w
        project=w.registry.projects["bus-mine-coal"]
        def build():
            return procure(w,project,project["parts"])[1]
        scheduler=Scheduler(w,Mock())
        jobs=security.jobs(w)
        names={job.name for job in jobs}
        self.assertFalse(names & {"preparedness","rebuild-guards","patrol","ammunition-patrol"})
        jobs.append(Job("factory",570,build))
        self.assertIsNone(await scheduler.choose(jobs))
        w.frames["inv"]["main"]["slots"][0][2]=46
        step=await scheduler.choose(jobs)
        self.assertEqual((step.name,step.args["recipe"]),("craft","electric-mining-drill"))
        self.assertEqual(w.mem["active_job"]["name"],"factory")

    def test_empty_gun_and_breach_still_preempt(self):
        w=self.w
        w.frames["inv"]["main"]["slots"].append([4,AMMO,60])
        def ammo():
            return next(j for j in security.jobs(w) if j.name=="ammunition").propose()
        self.assertIsNone(ammo())
        self.row["ammo"]=[]
        w.registry.refresh(w)
        self.assertEqual(ammo().args["count"],20)
        self.row["ammo"]=[[AMMO,29]]
        w.registry.refresh(w)
        with patch.object(security,"assess",return_value=dict(attack=dict(tick=w.tick),source=None)):
            self.assertEqual(ammo().args["count"],31)
            self.assertTrue(any(j.name=="breach" and j.priority>570 for j in security.jobs(w)))

    def test_staged_mines_keep_every_part_and_only_expand_after_power(self):
        w=self.w
        jobs=w.mem["factory_bus"]["jobs"]
        def parts():
            return Counter((r["item"],*position(r)) for k in jobs for r in w.registry.projects[k]["parts"])
        before=parts()
        for _ in range(2):
            district.phase_extraction(w,Mock())
        self.assertEqual(before,parts())
        self.assertEqual(jobs[:3],["bus-mine-coal","bus-mine-iron-ore","bus-mine-copper-ore"])
        for k in jobs[:3]:
            p=w.registry.projects[k]
            self.assertEqual(len(p["parts"]),6)
            self.assertEqual(p["parts"][0]["y"],.5)
            self.assertNotIn("shopping",p)
        self.assertTrue(all(jobs.index(k)>jobs.index("bus-power") for k in jobs if "expand" in k))

    def test_stage_power_retains_pump_grid_and_complete_coal_path(self):
        from faiThink.planners.bus_blocks import steam_row
        for turn in range(4):
            w=site()
            jobs=w.mem["factory_bus"]["jobs"]
            station=w.registry.projects["bus-power"]
            station["parts"]=steam_row(5).move(turn,50,50).rows
            original=Counter((r["item"],*position(r)) for r in station["parts"])
            jobs.append("bus-iron-plate")
            district.phase_extraction(w,Mock())
            for _ in range(2):
                district.phase_power(w,Mock())
            second=w.registry.projects["bus-expand-power"]
            self.assertEqual(original,Counter((r["item"],*position(r))
                             for p in (station,second) for r in p["parts"]))
            small=Counter(r["item"] for r in station["parts"])
            self.assertEqual([small[k] for k in ("offshore-pump","pipe","boiler","steam-engine",
                            "burner-inserter","transport-belt","small-electric-pole")],[1,1,1,2,1,23,10])
            self.assertEqual(jobs.count(second["id"]),1)
            self.assertTrue(all(jobs.index(k)>jobs.index("bus-iron-plate") for k in
                          ("bus-expand-coal","bus-expand-iron-ore",second["id"])))
            second.update(status="degraded",installed=w.tick)
            w.mem["factory_bus"]["surface"]=w.surface
            self.assertIs(district.power_damage(w),second)

    def test_installed_station_reorders_only_unstarted_expansions(self):
        w=self.w
        district.phase_extraction(w,Mock())
        jobs=w.mem["factory_bus"]["jobs"]
        jobs.append("bus-iron-plate")
        w.registry.projects["bus-iron-plate"]={"status":"planned"}
        w.registry.projects["bus-expand-coal"]["status"]="building"
        w.registry.projects["bus-power"]["status"]="running"
        before=list(jobs)
        district.phase_power(w,Mock())
        self.assertCountEqual(before,jobs)
        self.assertLess(jobs.index("bus-expand-coal"),jobs.index("bus-iron-plate"))
        self.assertGreater(jobs.index("bus-expand-iron-ore"),jobs.index("bus-iron-plate"))

    def test_starter_does_not_wait_for_the_entire_station(self):
        from faiThink.skills.district import order
        from faiThink.plan.economy import hand_bill
        w=self.w
        w.frames["research"]["researched"].append("steam-power")
        engines=[part("steam-engine",i*3,10) for i in range(7)]
        small=order(w,engines)
        self.assertGreaterEqual(small["steam-engine"],1)
        self.assertLessEqual(hand_bill(small,w.stock,w.done).missing["iron-plate"],24)
        w.registry.projects["bus-iron-plate"]=dict(produced_tick=w.tick or 1)
        self.assertGreater(order(w,engines)["steam-engine"],small["steam-engine"])

    def test_insufficient_power_or_existing_drill_keeps_original_order(self):
        w=self.w
        bus=w.mem["factory_bus"]
        order=list(bus["jobs"])
        w.mem["power"]["capacity_kw"]=500
        district.phase_extraction(w,Mock())
        self.assertEqual(order,bus["jobs"])
        w.mem["power"]["capacity_kw"]=900
        p=w.registry.projects["bus-mine-iron-ore"]
        p["confirmed"]={slot_key(w.surface,position(p["parts"][0])):"electric-mining-drill"}
        district.phase_extraction(w,Mock())
        self.assertEqual(order,bus["jobs"])
        self.assertNotIn("extraction_order",bus)
