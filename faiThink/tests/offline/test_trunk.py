"""Order recovery from actual observations regardless of map coordinates."""
from unittest import IsolatedAsyncioTestCase
from unittest.mock import Mock

from faiThink.core.registry import position,slot_key
from faiThink.plan import trunk
from faiThink.plan.scheduler import Job
from faiThink.plan.director import Director,view
from faiThink.llm.client import Client
from faiThink.skills.base import part
from faiThink.tests.offline.test_long_run import board,build,install
from faiThink.tests.offline.test_advice import result


class Recover(IsolatedAsyncioTestCase):
    def setUp(self):
        self.w=w=board()
        w.mem.update(goal="auto",deaths=[])
        w.me.update(health=250,max_health=250)
        w.frames["inv"]["main"].update(slots=[[1,trunk.BELT,62]])
        self.bus=b=w.mem["factory_bus"]
        b.update(oil_connected=True)
        rows=[part(trunk.BELT,6.5,-i-.5,"south") for i in range(56)]
        self.p=p=build(w,"vein",rows+[part(trunk.DRILL,4.5,-58.5),part(trunk.DRILL,8.5,-58.5)],
                       kind="belt-mine",reserve_ore="coal",transport="belt")
        install(w,p["id"],trunk.DRILL,[4.5,-58.5],700,status="waiting_for_space_in_destination")
        w.registry.refresh(w)
        p.pop("installed")
        p.update(status="degraded")
        for r in rows[:55]:
            k=slot_key(w.surface,position(r))
            p.setdefault("confirmed",{})[k]=trunk.BELT
            p.setdefault("missing_units",{})[k]=dict(tick=w.tick-20)

    def test_repair_only_confirmed_cuts(self):
        w,b=self.w,self.bus
        k,item,gaps=trunk.order(w,b)
        self.assertEqual((k,item,len(gaps)),("vein","coal",55))
        step=trunk.restore(w,b)
        self.assertEqual(step.project,k)
        self.assertIn(step.name,("walk_to","place","place_series","place_belt_run"))
        self.assertNotIn("installed",self.p)
        self.p.update(rail_project="dual")
        self.assertFalse(trunk.order(w,b))
        self.p.pop("rail_project")
        self.p["missing_units"]={}
        self.assertFalse(trunk.order(w,b))

    def test_severed_power_and_belt_when_all_smelters_are_empty(self):
        from unittest.mock import patch
        w,p=self.w,self.p
        w.registry.owned[slot_key(w.surface,[4.5,-58.5])]["status"]="no_power"
        drill=slot_key(w.surface,[8.5,-58.5])
        p.update(installed=w.tick-60,reserve_ore="iron-ore")
        p["confirmed"][drill]=trunk.DRILL
        p["missing_units"][drill]=911
        with patch.object(trunk,"starved",return_value=False):
            self.assertIsNone(trunk.order(w,self.bus))
        with patch.object(trunk,"starved",return_value=True) as check:
            self.assertEqual(len(trunk.order(w,self.bus)[2]),55)
            check.assert_called_once_with(w,"iron-plate")
            self.assertTrue(trunk.restore(w,self.bus))
            p.pop("installed")
            self.assertFalse(trunk.order(w,self.bus))

    async def test_model_can_choose_supply_over_unfunded_plant(self):
        w,b=self.w,self.bus
        ctx,opts=view(w,{"trunk","power"})
        self.assertIn("煤缺55",opts[0]["title"])
        d=Director(w,Client(dict(w.cfg["llm"],enabled=True),Mock(),w.mem,lambda *args:result(["接断带"])),Mock())
        jobs=[Job("power-recovery",730,Mock()),Job("restore-trunk",729,Mock())]
        self.assertFalse(await d.select(jobs))
        self.assertEqual([j.name for j in await d.select(jobs)],["restore-trunk"])
        w.mem["shared"]=True
        self.assertFalse(trunk.restore(w,b))
