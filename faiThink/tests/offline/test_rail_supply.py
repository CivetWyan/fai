"""The smelter may draw on a train's lane only while a separately proven reserve remains."""
from unittest import TestCase

from faiThink.core.registry import position
from faiThink.planners.rail_supply import offers,opening
from faiThink.skills.base import part
from faiThink.tests.offline.test_rail_dispatch import setup


class RailSmelting(TestCase):
    def setUp(self):
        w,p,spur,_=setup()
        self.w,self.p=w,p
        self.product="copper-plate"
        self.ore="copper-ore"
        p.update(previous="mine",outlet=[12.5,-3.5])
        w.registry.register("mine",w.surface,w.tick,"belt-mine",[part("electric-mining-drill",202.5,4.5)],
                            reserve_ore=self.ore,exhausted=0,replaced_by=p["id"])
        self.bank=w.registry.register("bus-"+self.product,w.surface,w.tick,"belt-smelt",
                    [part("steel-furnace",i*2,35,section=self.product) for i in range(4)],product=self.product)
        self.boxes=[w.at(position(r),"iron-chest") for r in p["parts"]
                    if r["item"]=="iron-chest" and r["platform"]==p["service"]["drop"]]
        for e in self.boxes:
            e["items"]=[[self.ore,310]]
        self.belts=[]
        for i in range(10):
            d=part("transport-belt",40.5+i,-3.5,"west",material=self.ore)
            p["parts"].append(d)
            e=dict(name=d["item"],pos=position(d),dir=12,unit=i+5000,belt={"left":[[self.ore,4]]})
            self.belts.append(e)
            w.registry.installed(w.surface,e,p["id"],w.tick)
            w.view["entities"].append(e)

    def test_reserve_first_bank_and_recompute_after_upgrade(self):
        def offered():
            return [v for _,_,v in offers(self.w,self.product,[[30,5]])]
        self.assertEqual(offered(),[300])
        self.bank["parts"].extend(part("steel-furnace",2*i,35,section=self.product) for i in range(4,8))
        self.assertEqual(offered(),[150])
        self.bank["parts"].append(part("stone-furnace",18,35,section=self.product))
        self.assertFalse(offered())
        self.bank["parts"].pop()
        self.p["interrupted"]="no_fuel"
        self.assertFalse(offered())
        self.p.pop("interrupted")
        self.bank.update(supply_train=self.p["id"])
        self.assertFalse(offered())

    def test_no_supply_from_empty_weak_mixed_or_unobserved_buffers(self):
        def mouths(*more):
            return opening(self.w,self.p,self.ore,[self.w.view,*more])
        self.assertEqual(len(mouths()),10)
        self.assertFalse(mouths(dict(self.w.view,entities=[])))
        self.boxes[0]["items"]=[[self.ore,1]]
        self.assertFalse(mouths())
        self.boxes[0]["items"]=[[self.ore,500],["iron-ore",1]]
        self.assertFalse(mouths())
        self.boxes[0]["items"]=[[self.ore,500]]
        self.belts[0]["belt"]={"left":[["iron-ore",4]]}
        self.assertFalse(mouths())
