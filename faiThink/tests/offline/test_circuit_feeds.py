from unittest import TestCase

from faiThink.planners import circuit_feeds as feeds
from faiThink.skills.base import part
from faiThink.tests.offline.test_long_run import board,build


class ProcessorFeed(TestCase):
    def setUp(self):
        w=self.w=board()
        w.mem["goal"]="auto"
        self.bus=w.mem["factory_bus"]
        self.bus["stages"]["rocket-silo"]=["silo-1"]
        shop,take,inlet,source,_=feeds.feeds(feeds.PROCESSOR)
        for pid in (feeds.BANK,take,inlet,source):
            build(w,pid,[part("transport-belt",2.5,3.5)])
        build(w,shop,[part("assembling-machine-2",3.5,6.5,recipe=feeds.RECIPE)])
        for i in range(3):
            w.registry.owned["iron"+str(i)]=dict(name="steel-furnace",surface=w.surface,project=feeds.BANK,
                status="full_output",output=[["iron-plate",100]],unit=i+1)
        self.assembler=w.registry.owned["green"]=dict(name="assembling-machine-2",surface=w.surface,project=shop,
            status="item_ingredient_shortage",input=[["copper-cable",9]],products_finished=32,
            recipe=feeds.RECIPE,unit=11)

    def sample(self,t):
        w=self.w
        w.status["server_tick"]=t
        for frame in w.frames.values():
            if isinstance(frame,dict):
                frame["t"]=t
        for e in w.registry.owned.values():
            e["last"]=t
        feeds.observe(w,self.bus)
        return feeds.required(w,self.bus)

    def test_repeated_idle_with_surplus_unlocks_one_link(self):
        self.assertIsNone(self.sample(6000))
        self.assertIsNone(self.sample(8400))
        self.assertEqual(self.sample(9700),feeds.PROCESSOR)
        self.bus["stages"][feeds.PROCESSOR]=["branch"]
        self.assertIsNone(self.sample(10800))

    def test_no_diversion_during_a_different_shortage(self):
        for t in (6000,8400,9700):
            self.assembler["input"]=[]
            self.assertIsNone(self.sample(t))
        self.assembler["input"]=[["copper-cable",5]]
        for t in (10800,13000,15600):
            self.assembler["products_finished"]+=1
            self.assertIsNone(self.sample(t))
        self.w.registry.owned["iron0"]["output"]=[]
        self.assertIsNone(self.sample(18100))
        self.assertIsNone(self.sample(20600))

    def test_trickle_on_parallel_belt_does_not_mask_persistent_iron_deficit(self):
        w=self.w
        line=w.registry.projects[feeds.SHOP]
        line["forecast_rate"]=300
        for i in range(2):
            line["parts"].append(part("assembling-machine-2",10.5+4*i,6.5,recipe=feeds.RECIPE))
            w.registry.owned["extra"+str(i)]=dict(self.assembler,unit=i+25)
        self.assembler.update(status="working",input=[["iron-plate",1]])
        for t in (6000,8400):
            self.assembler["products_finished"]+=10
            self.assertIsNone(self.sample(t))
        self.assembler["products_finished"]+=10
        self.assertEqual(self.sample(10000),feeds.PROCESSOR)
        self.assembler["products_finished"]+=200
        self.assertIsNone(self.sample(11000))

    def test_bounded_delivery_after_first_launch(self):
        from unittest.mock import patch
        import asyncio
        from faiThink.plan.circuit_supply import service
        w=self.w
        b=self.bus
        b["oil_connected"]=True
        stage=feeds.PROCESSOR
        p=w.registry.projects[feeds.BANK]
        p.update(stage=stage,status="building",transport="belt",installed=None)
        b["stages"][stage]=[feeds.BANK]
        silo={}
        with patch("faiThink.plan.silo_stock.silo_order",return_value=silo), \
                patch("faiThink.plan.progress.safe_shift",return_value=True), \
                patch("faiThink.plan.circuit_supply.construct",return_value="build"):
            def turn():
                return asyncio.run(service(w,None))
            self.assertIsNone(turn())
            silo.update(departures=[{"first":True}])
            self.assertEqual(turn(),"build")
            silo.update(packing={"items":{}})
            self.assertIsNone(turn())
            del silo["packing"]
            w.status["server_tick"]+=5500
            self.assertIsNone(turn())
            self.assertGreater(b["feed_retry"],w.tick)
            w.status["server_tick"]+=5500
            self.assertEqual(turn(),"build")
            p["installed"]=w.tick
            self.assertIsNone(turn())
