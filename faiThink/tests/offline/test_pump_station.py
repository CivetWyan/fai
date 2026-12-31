"""Pressure, reach and ownership for a split flamethrower feed."""
from unittest import TestCase

from faiThink.core.registry import position
from faiThink.plan.pump_station import refit,request
from faiThink.planners.flame import connected
from faiThink.planners.pump_station import station,exceeded,upstream
from faiThink.skills.base import direction,part
from faiThink.tests.offline.test_long_run import board,build,install


def scene():
    w=board()
    w.mem.update(goal="auto",failures={})
    w.frames["research"].update(researched=["fluid-handling"],researched_count=1)
    w.me.update(pos=[5.5,1.5])
    w.frames["inv"]["main"].update(free=10,slots=[[1,"pump",1],[2,"small-electric-pole",4]])
    w.view["fluid_networks"]=[dict(id=3,fluids=["crude-oil"],extent=[-25,-310,10,14.7])]
    rows=[part("pipe",.5,1.5),part("pipe-to-ground",.5,2.5),part("pipe-to-ground",.5,12.5,"south"),
          part("pipe",.5,13.5),part("flamethrower-turret",2,14.5,"south")]
    p=build(w,"front",rows,kind="flame",oil="crude-oil",mine_spur=[1,10],on_trunk=True,source=[.5,.5])
    build(w,"grid",[part("small-electric-pole",4.5,-2.5)])
    install(w,"grid","small-electric-pole",[4.5,-2.5],999,electric_net=5)
    next(iter(w.registry.local(w.surface,"small-electric-pole")))["electric_net"]=5
    for index,r in enumerate(rows):
        e=install(w,"front",r["item"],position(r),70+index,fluid_net=3,dir=direction(r["direction"]))
        if index in (1,2):
            e["pair"]=dict(pos=position(rows[3-index]))
    return w,p


class Pipeline(TestCase):
    def test_including_both_turret_bodies_exceeds_320(self):
        row=[part("flamethrower-turret",0,-1.5)]
        # North and south turrets turn a 318-row connection into a 322-row span.
        row.extend(part("pipe",1.5,i+.5) for i in range(-1,317))
        row.append(part("flamethrower-turret",0,317.5,"south"))
        self.assertFalse(connected(row))
        self.assertTrue(connected(row[:-1]))
        self.assertTrue(exceeded([-222.79,-77.7,95.7,244.7]))
        self.assertFalse(exceeded([0,0,320,320]))

    def test_one_mouth_cut_only_after_payment_and_observation(self):
        w,p=scene()
        self.assertIsNotNone(request(w))
        self.assertIsNone(refit(w))
        self.assertNotIn("cut",w.mem["factory_bus"]["booster_order"])
        step=refit(w)
        self.assertEqual(step.name,"pickup")
        self.assertEqual(step.args,dict(entity=71))
        self.assertEqual(len(p["parts"]),5)
        m=w.mem["factory_bus"]["booster_order"]["kit"]
        self.assertEqual([r["item"] for r in m[:2]],["pump","pipe-to-ground"])
        self.assertEqual(m[0]["direction"],"south")
        self.assertEqual(position(m[1]),[.5,4.5])
        self.assertTrue(connected([m[1],*p["parts"][2:]]))
        self.assertEqual(list(upstream([p["parts"][0],*m])),[p["parts"][0]])

    def test_no_cut_for_healthy_unverified_or_replaced_connections(self):
        w,p=scene()
        w.view["fluid_networks"][0]["extent"]=[0,0,20,15]
        self.assertIsNone(request(w))
        w.view["fluid_networks"][0]["extent"]=[-25,-310,10,14.7]
        w.at([.5,2.5])["unit"]=1234
        self.assertIsNone(refit(w))
        self.assertNotIn("booster_order",w.mem["factory_bus"])
        self.assertEqual(len(p["parts"]),5)
