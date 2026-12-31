from unittest import TestCase
from unittest.mock import patch

from faiThink.exec.executor import observed
from faiThink.skills.base import part
from faiThink.skills.productivity import ITEM,free_slot,install,module_step
from faiThink.social.ownership import check
from faiThink.tests.offline.test_long_run import board,build,install as placed


class Productivity(TestCase):
    def setUp(self):
        self.w=w=board()
        w.me.update(reach=10)
        w.mem["power"]=dict(network=9,capacity_kw=30600)
        w.frames["research"]["researched"]=["modules","productivity-module"]
        w.frames["inv"]["main"].update(free=30,slots=[[1,ITEM,4]])
        for i,(pid,name,n) in enumerate((("silo-1","rocket-silo",4),("bus-chemical-labs","lab",2))):
            pos=[5.5 if not i else -2.5,.5]
            build(w,pid,[part(name,*pos)],kind="silo" if not i else "district",transport="belt")
            placed(w,pid,name,pos,811+i,modules=dict(index=3,size=n,free=n,slots=[]))
        w.registry.refresh(w)
        self.silo=w.find(811)
        self.lab=w.find(812)
        fresh=patch.object(w,"fresh",return_value=True)
        fresh.start()
        self.addCleanup(fresh.stop)

    def test_silo_uses_the_verified_module_inventory_before_labs(self):
        w=self.w
        action=install(w)
        self.assertEqual(action.args,dict(entity=811,item=ITEM,count=1,inventory_index=3,slot=1))
        self.assertIsNone(check(w,action))
        self.assertFalse(observed(w,action))
        # A matching stock decrease does not prove placement.
        w.frames["inv"]["main"]["slots"][0][2]=3
        self.assertFalse(observed(w,action))
        self.silo["modules"].update(free=3,slots=[[1,ITEM,1]])
        self.assertTrue(observed(w,action))
        self.assertTrue(check(w,action))
        w.registry.refresh(w)
        self.assertEqual(install(w).args["slot"],2)
        self.silo["modules"].update(free=0,slots=[[i,ITEM,1] for i in range(1,5)])
        w.registry.refresh(w)
        lab=install(w)
        self.assertEqual(lab.args["entity"],812)
        self.assertIsNone(check(w,lab))

    def test_wrong_slot_inventory_quality_cargo_or_unconfirmed_unit_refused(self):
        w=self.w
        for key,value in (("item","rocket-fuel"),("inventory_index",1),("slot",3),("count",2),
                          ("entity",812),("quality","epic")):
            action=install(w)
            action.args[key]=value
            self.assertTrue(check(w,action))
        action=install(w)
        w.mem["shared"]=True
        self.assertTrue(check(w,action))
        w.mem["shared"]=False
        self.silo["unit"]=777
        self.assertTrue(check(w,action))
        self.assertTrue(check(w,module_step("silo-1",self.silo)))
        self.assertIsNone(free_slot(dict(modules=dict(size=4,index=3,free=4,slots=[[1,ITEM,1]]))))

    def test_silo_can_use_spare_parts_during_unrelated_construction(self):
        from faiThink.skills.productivity import on_route
        w=self.w
        w.mem["goal"]="auto"
        bus=w.mem["factory_bus"]
        bus["oil_connected"]=True
        bus["stages"]["rocket-silo"]=["silo-1"]
        silo=w.registry.projects["silo-1"]
        w.me.update(health=250,max_health=250)
        self.assertEqual(on_route(w).name,"put_into_slot")
        silo["packing"]=dict(stamp=1)
        self.assertIsNone(on_route(w))
        del silo["packing"]
        w.frames["inv"]["main"]["slots"]=[[1,"electronic-circuit",30],[2,"advanced-circuit",30]]
        self.assertEqual(on_route(w).args["recipe"],ITEM)
        w.frames["inv"]["main"]["slots"][1][2]=10
        self.assertIsNone(on_route(w))
        w.frames["inv"]["main"]["slots"][1][2]=30
        w.mem["shortage"]={"iron-plate":30}
        self.assertIsNone(on_route(w))
        del w.mem["shortage"]
        w.local["attacks"]=[dict(tick=w.tick-20,pos=[5,3])]
        self.assertIsNone(on_route(w))

    def test_low_power_and_manifest_orders_override_upgrades(self):
        w=self.w
        w.mem["power"]["capacity_kw"]=12600
        self.assertIsNone(install(w))
        w.mem["power"]["capacity_kw"]=30600
        w.mem["cargo"]={"transfer":True}
        self.assertIsNone(install(w))
        w.mem.pop("cargo")
        w.frames["inv"]["main"]["slots"]=[[1,"electronic-circuit",15],[2,"advanced-circuit",10]]
        self.assertEqual(install(w).args["recipe"],ITEM)
        w.frames["inv"]["main"]["slots"]=[]
        self.assertIsNone(install(w))

    def test_active_silo_uses_spare_chips_only_when_safe_and_powered(self):
        from faiThink.skills.productivity import on_route
        w=self.w
        w.mem.update(goal="auto",under_attack=w.tick-5)
        bus=w.mem["factory_bus"]
        bus["oil_connected"]=True
        bus["stages"]["rocket-silo"]=["silo-1"]
        silo=w.registry.projects["silo-1"]
        silo["departures"]=[{"first":True}]
        w.me.update(health=250,max_health=250)
        w.mem["power"]["capacity_kw"]=21600
        w.frames["inv"]["main"]["slots"]=[[1,"electronic-circuit",30],[2,"advanced-circuit",30]]
        w.local["attacks"]=[dict(tick=w.tick-20,pos=[300,300])]
        order=on_route(w)
        self.assertEqual(order.args["recipe"],ITEM)
        self.assertEqual(order.args["count"],4)
        w.local["attacks"][0]["pos"]=[3,4]
        self.assertIsNone(on_route(w))
        w.local["attacks"]=[]
        w.mem["power"]["capacity_kw"]=12600
        self.assertIsNone(on_route(w))
