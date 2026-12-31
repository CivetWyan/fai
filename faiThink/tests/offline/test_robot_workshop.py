"""Keep the first orbital workshop bill consistent across local blueprint imports."""
from unittest import IsolatedAsyncioTestCase

from faiThink.io.faibuild import FaiBuild
from faiThink.planners.orbit import decode
from faiThink.skills.base import part
from faiThink.skills.robots import construct
from faiThink.tests.offline.test_long_run import board,build,install


class RobotWorkshop(IsolatedAsyncioTestCase):
    def setUp(self):
        w=self.w=board()
        w.mem["goal"]="auto"
        w.mem["factory_bus"]["oil_connected"]=w.tick
        w.frames["research"]["researched"]=["electric-energy-distribution-1","steel-processing",
                                             "automation-science-pack","electronics"]
        w.frames["inv"]["main"].update(free=40,slots=[
            [1,"iron-plate",100],[2,"copper-plate",50],[3,"steel-plate",50],
            [4,"transport-belt",2],[5,"medium-electric-pole",2]])
        hub=build(w,"robot-port-1",[part("roboport",4,4)],kind="logistics",hub=[4,4])
        install(w,hub["id"],"roboport",[4,4],123,construction_radius=55)
        rows=[part("small-electric-pole",8.5,2.5),part("small-electric-pole",9.5,5.5),
              part("transport-belt",9.5,2.5),part("transport-belt",9.5,3.5)]
        self.p=build(w,"bus-space-platform-foundation",rows,kind="belt-line",transport="belt",
                     use_robots=hub["id"],original_count=len(rows))
        self.p.pop("installed")
        self.p.update(status="building")

    async def test_shelter_unbuilt_port_without_moving_an_installed_network(self):
        from unittest.mock import patch
        from faiThink.skills.robots import sheltered_port,in_radius
        w,p=self.w,self.p
        w.view["origin"]=[0,-80]
        w.me["pos"]=[70,22]
        w.local["nests"]={"east":dict(name="biter-spawner",pos=[150,30])}
        p["parts"]=[part("assembling-machine-2",84.5,17.5),part("assembling-machine-2",103.5,30.5)]
        p["bbox"]=[[84.5,17.5],[103.5,30.5]]
        install(w,"power","small-electric-pole",[54.5,8.5],700)
        for e in w.registry.local(w.surface,"small-electric-pole"):
            e.update(electric_net=1,last=w.tick)
        hub=w.registry.register("new-port",w.surface,w.tick,"logistics",
            [part("roboport",102,17),part("storage-chest",99.5,16.5),
             part("passive-provider-chest",99.5,17.5)],hub=[102,17])
        with patch.object(w,"fresh",return_value=True):
            hub["confirmed"]={"slot":"roboport"}
            self.assertIsNone(sheltered_port(w,p,hub))
            hub["confirmed"].clear()
            self.assertTrue(sheltered_port(w,p,hub))
            self.assertLess(hub["hub"][0],90)
            self.assertTrue(in_radius(dict(pos=hub["hub"],construction_radius=55),p["parts"]))
            self.assertEqual(hub["relocated"]["previous"],[102,17])
            self.assertIsNone(sheltered_port(w,p,hub))

    async def test_network_with_no_generation_gets_physical_bridge_before_import(self):
        from unittest.mock import patch
        from faiThink.skills.grid_repair import isolated_port
        from faiThink.skills.robots import workshop
        w,p=self.w,self.p
        w.mem["power"]=dict(network=5,networks=[dict(id=429,generation_kw=0)])
        port=w.registry.projects["robot-port-1"]
        hub=w.at(port["hub"],"roboport")
        hub.update(electric_net=429,status="low_power",logistic_net=1)
        p["bbox"]=[[8.5,2.5],[9.5,5.5]]
        with patch.object(w,"fresh",return_value=True):
            self.assertTrue(isolated_port(w,port))
            with patch("faiThink.skills.grid_repair.reconnect",return_value=object()) as fix:
                self.assertIs(await workshop(w,p),fix.return_value)
                fix.assert_called_once_with(w,port=port)
            w.mem["power"]["networks"][0]["generation_kw"]=5000
            self.assertFalse(isolated_port(w,port))
            w.mem["power"]["networks"][0]["generation_kw"]=0
            hub["electric_net"]=5
            self.assertFalse(isolated_port(w,port))

    async def test_blueprint_and_bill_agree_before_import(self):
        w,p=self.w,self.p
        ready,step=await construct(w,p,FaiBuild())
        self.assertFalse(ready)
        self.assertEqual(step.name,"import_blueprint")
        bp=decode(step.args["string"])
        self.assertEqual([d["name"] for d in bp["entities"]],[r["item"] for r in p["parts"]])
        self.assertEqual(p["parts"][0]["item"],"medium-electric-pole")
        self.assertEqual(bp["wires"],[[1,5,2,5]])
        w.frames["inv"]["cursor_bp"]=dict(label=step.expect["label"])
        _,step=await construct(w,p,FaiBuild())
        self.assertEqual(step.name,"place_blueprint")
        self.assertEqual(step.expect["targets"][0],[[8.5,2.5],"medium-electric-pole"])

    async def test_supply_trip_keeps_its_destination_outside_construction_view(self):
        from unittest.mock import patch
        from faiThink.skills.robots import workshop
        w,p=self.w,self.p
        p["bbox"]=[[8.5,2.5],[9.5,5.5]]
        action=object()
        with patch("faiThink.skills.robots.supply",return_value=(False,action)):
            self.assertEqual(await construct(w,p,FaiBuild()),(False,action))
            w.view["origin"]=[-250,-80]
            w.me["pos"]=[-130,1]
            self.assertEqual(await construct(w,p,FaiBuild()),(False,action))
        with patch("faiThink.skills.robots.supply",return_value=(True,None)):
            _,step=await construct(w,p,FaiBuild())
            self.assertEqual(step.name,"walk_to")
            self.assertNotIn("provisioning",p)
        p.pop("use_robots")
        with patch("faiThink.skills.robots.network",return_value=(False,action)) as net:
            self.assertIs(await workshop(w,p),action)
            net.assert_called_once_with(w,None,"robot-port-1")

    async def test_resupply_trip_can_cross_out_of_ghost_view_and_expires(self):
        from unittest.mock import patch
        w,p=self.w,self.p
        p["pasted"]={"at":w.tick-9000}
        p["robot_errand"]=dict(tick=w.tick,item="fast-inserter",count=1)
        w.view["origin"]=[-250,-80]
        w.me["pos"]=[-130,1]
        action=object()
        with patch("faiThink.skills.robots.supply",return_value=(False,action)) as procure:
            self.assertEqual(await construct(w,p,FaiBuild()),(False,action))
            procure.assert_called_once_with(w,{"fast-inserter":1},p["id"])
            self.assertNotIn("resupplied",p)
            p["robot_errand"]["tick"]-=7201
            _,step=await construct(w,p,FaiBuild())
            self.assertEqual(step.name,"walk_to")
            self.assertNotIn("robot_errand",p)
            self.assertEqual(procure.call_count,1)

    async def test_committed_wooden_poles_stay_unchanged(self):
        w,p=self.w,self.p
        w.frames["inv"]["main"]["slots"].append([6,"small-electric-pole",2])
        _,step=await construct(w,p,FaiBuild())
        self.assertEqual(step.name,"import_blueprint")
        w.frames["inv"]["main"]["slots"].pop()
        _,again=await construct(w,p,FaiBuild())
        self.assertEqual(p["parts"][0]["item"],"small-electric-pole")
        self.assertFalse(again and again.name=="place_blueprint")
