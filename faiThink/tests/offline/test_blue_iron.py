import unittest

from faiThink.planners import blue_iron as feed
from faiThink.skills.base import part
from faiThink.tests.offline.test_long_run import board,build,install


class ChemistryIron(unittest.TestCase):
    def setUp(self):
        w=self.w=board()
        w.mem["goal"]="auto"
        self.bus=bus=w.mem["factory_bus"]
        bus["stages"].update({"blue":[],"regional-iron-plate":[]})
        for i,k in enumerate((*feed.SOURCE,feed.INLET,feed.SHOP,feed.LAB,"bus-iron-plate")):
            build(w,k,[part("transport-belt",i+.5,1.5)])
        self.lab=install(w,feed.LAB,"lab",[4.5,1.5],901,status="missing_science_packs",
                         input=[["automation-science-pack",2],["logistic-science-pack",2]])
        self.bank=install(w,"bus-iron-plate","steel-furnace",[5.5,1.5],902,status="working")
        self.machine=install(w,feed.SHOP,"assembling-machine-2",[3.5,1.5],903,recipe="electronic-circuit",
                             input=[["copper-cable",7]],status="item_ingredient_shortage",products_finished=150)

    def sample(self,elapsed):
        w=self.w
        w.status["server_tick"]=w.tick+elapsed
        w.frames["world"]["t"]=w.view["t"]=w.tick
        w.registry.refresh(w)
        feed.observe(w,self.bus)
        return feed.due(w,self.bus)

    def test_observed_starvation_then_laboratory_recovers(self):
        self.assertFalse(self.sample(0))
        self.assertFalse(self.sample(600))
        self.assertFalse(self.sample(600))
        self.assertTrue(self.sample(2600))
        self.w.mem["shared"]=True
        self.assertFalse(feed.due(self.w,self.bus))
        self.w.mem["shared"]=False
        self.lab["input"].append(["chemical-science-pack",1])
        self.assertFalse(self.sample(600))

    def test_do_not_divert_iron_on_a_dead_bank_or_working_recipe(self):
        self.bank["status"]="no_fuel"
        for i in range(3):
            self.assertFalse(self.sample(1800))
        self.bank["status"]="working"
        for i in range(4):
            self.machine["products_finished"]+=1
            self.assertFalse(self.sample(1800))
        self.bus["survey"]={feed.STAGE:3}
        for i in range(3):
            self.assertFalse(self.sample(1800))
