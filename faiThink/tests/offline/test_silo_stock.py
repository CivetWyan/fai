from unittest import TestCase

from faiThink.plan.silo_stock import BINS,buffer,capacity
from faiThink.core.registry import position
from faiThink.skills.base import part
from faiThink.social.ownership import check
from faiThink.tests.offline.test_workshop_shift import workshop


def setup(pid="bus-pickup-concrete",item=None):
    w,b,_=workshop()
    b["stages"]["rocket-silo"]=["silo-1"]
    w.registry.register("silo-1",w.surface,w.tick,"silo",[part("rocket-silo",2.5,17.5)],transport="belt")
    d=part("wooden-chest",12.5,3.5,limit=2)
    e=dict(name=d["item"],type="container",unit=827010,pos=position(d),usable_slots=2)
    p=w.registry.register(pid,w.surface,w.tick,"pickup",[d],transport="belt",
                          bins={item or BINS[pid]:dict(pos=e["pos"],index=0,limit=2)})
    w.me["pos"]=[10,4]
    w.by_pos[tuple(e["pos"])]=[e]
    w.view["entities"].append(e)
    w.registry.installed(w.surface,e,pid,w.tick)
    p["status"]="running"
    return w,b,p,d,e


class SiloStock(TestCase):
    def test_one_recipe_at_three_verified_takeoffs(self):
        for pid,n in zip(BINS,(10,4,10)):
            w,b,p,d,e=setup(pid)
            self.assertEqual(capacity(pid),n)
            step=buffer(w)
            self.assertEqual((step.name,step.args["slots"]),("limit_chest",n))
            self.assertIsNone(check(w,step))
            e["usable_slots"]=n
            self.assertIsNone(buffer(w))

    def test_no_unlimited_or_foreign_bin(self):
        w,b,p,d,e=setup()
        step=buffer(w)
        step.args["slots"]=d["limit"]=p["bins"]["concrete"]["limit"]=11
        self.assertIsNotNone(check(w,step))
        step.args["slots"]=d["limit"]=p["bins"]["concrete"]["limit"]=10
        w.mem["shared"]=True
        self.assertIsNotNone(check(w,step))
        w.mem["shared"]=False
        w.registry.installed(w.surface,e,"other",w.tick)
        self.assertIsNotNone(check(w,step))
        self.assertIsNone(buffer(w))

    def test_no_sortie_while_carrying_a_silo_order(self):
        from faiThink.planners import raids
        w,b,p,d,e=setup()
        w.registry.projects["silo-1"]["shopping"]={"rocket-silo":1}
        w.frames["inv"]["main"]["slots"].append([8,"steel-plate",1000])
        w.local["staging_raid"]=dict(start=w.tick,target=[101,3],home=[37,3])
        self.assertIsNone(raids.stage(w))
        self.assertNotIn("staging_raid",w.local)
        self.assertNotIn("sortie",w.local)

    def test_no_trip_after_build_or_during_active_survey(self):
        w,b,p,d,e=setup()
        w.me["pos"]=[-18,4]
        b["mine_crew"]={"started":w.tick}
        self.assertIsNone(buffer(w))
        b.pop("mine_crew")
        self.assertEqual(buffer(w).name,"walk_to")
        self.assertEqual(d["limit"],2)
        w.registry.projects["silo-1"]["installed"]=w.tick
        self.assertIsNone(buffer(w))

    def test_surplus_flows_through_only_when_confirmed_silo_is_starved(self):
        from faiThink.plan.silo_stock import release_chips
        from faiThink.core.registry import slot_key
        item="processing-unit"
        w,b,p,d,e=setup("bus-pickup-"+item,item)
        silo=w.registry.projects["silo-1"]
        silo.update(installed=w.tick-4500,departures=[{"first":True}])
        machine=dict(name="rocket-silo",pos=[2.5,17.5],unit=58888,status="item_ingredient_shortage")
        w.registry.installed(w.surface,machine,"silo-1",w.tick)
        state=w.registry.owned[slot_key(w.surface,machine["pos"])]
        state.update(rocket_observation=dict(tick=w.tick,state="building_rocket",parts=34))
        e.update(items=[[item,118]])
        box=w.registry.owned[slot_key(w.surface,e["pos"])]
        box.update(items=e["items"],usable_slots=2)
        self.assertIsNone(release_chips(w))
        state.update(input=[["rocket-fuel",2],["low-density-structure",2],[item,1]])
        self.assertIsNone(release_chips(w))
        state["input"].pop()
        w.me["pos"]=[-18,4]
        self.assertEqual(release_chips(w).name,"walk_to")
        self.assertEqual(d["limit"],2)
        w.me["pos"]=[10,4]
        w.mem["shared"]=True
        self.assertIsNone(release_chips(w))
        w.mem["shared"]=False
        step=release_chips(w)
        self.assertEqual((step.name,step.args["slots"]),("limit_chest",1))
        self.assertIsNone(check(w,step))
        self.assertEqual(p["bins"][item]["limit"],1)
        self.assertEqual(e["items"],[[item,118]])
        box["usable_slots"]=1
        self.assertIsNone(release_chips(w))
