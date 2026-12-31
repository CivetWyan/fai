from unittest import TestCase
from unittest.mock import patch
from faiThink.core.registry import slot_key
from faiThink.plan import flight_supply as depot,space_program
from faiThink.plan.director import view
from faiThink.skills.base import part
from faiThink.tests.offline.test_long_run import board,build


class FlightSupply(TestCase):
    def setUp(self):
        w=self.w=board()
        w.mem["goal"]="auto"
        w.me.update(health=250,max_health=250)
        w.frames["research"]["researched"]=["rocket-silo","space-platform","electric-engine","processing-unit"]
        for i,name in enumerate((depot.FLOOR,depot.ELECTRIC,depot.LDS,depot.CPU)):
            q=[10.5+i*4,5.5]
            key=slot_key(w.surface,q)
            point=build(w,"bus-pickup-"+name,[part("iron-chest",*q)],kind="pickup",transport="belt",
                        bins={name:dict(pos=q,index=0,limit=2)},missing_units={key:42+i},confirmed={key:"iron-chest"})
            point["status"]="degraded"

    def test_small_residual_and_large_flight_have_different_dependencies(self):
        w=self.w
        self.assertEqual(len(depot.outages(w)),4)
        self.assertEqual(depot.outages(w,{depot.FLOOR:3}),[])
        self.assertEqual([k for _,k,_ in depot.outages(w,{depot.FLOOR:15,depot.LDS:10})],
                         [depot.FLOOR,depot.LDS])
        w.frames["inv"]["main"]["slots"]=[[1,depot.LDS,10]]
        self.assertEqual([k for _,k,_ in depot.outages(w,{depot.FLOOR:15,depot.LDS:10})],[depot.FLOOR])
        w.me["crafting_queue"]=[[depot.FLOOR,10,False]]
        self.assertEqual(depot.outages(w,{depot.FLOOR:15}),[])
        w.mem["shared"]=True
        self.assertEqual(depot.outages(w),[])

    def test_show_real_flight_bottleneck_before_nearby_outlet(self):
        w=self.w
        bill={depot.FLOOR:10,depot.ELECTRIC:30,depot.LDS:20}
        self.assertEqual([(k,n) for _,k,_,n in depot.for_manifest(w,bill)],
                         [(depot.ELECTRIC,30),(depot.LDS,20),(depot.FLOOR,10)])
        w.frames["inv"]["main"]["slots"]=[[1,depot.ELECTRIC,30]]
        self.assertTrue(all(k!=depot.ELECTRIC for _,k,_,_ in depot.for_manifest(w,bill)))

    def test_appointment_is_scoped_and_requires_a_fresh_vote(self):
        w=self.w
        _,choices=view(w,{"stores"})
        self.assertEqual([c["target"]for c in choices],[depot.FLOOR,depot.ELECTRIC])
        w.takeoff_target=depot.ELECTRIC
        with patch.object(space_program,"materials",return_value=(False,"move")) as act:
            self.assertFalse(depot.selected(w))
            w.commanded=("stores",)
            self.assertEqual(depot.selected(w),"move")
            act.assert_called_once_with(w,depot.ELECTRIC)
            w.mem["decision_stop"]={"at":w.tick}
            self.assertFalse(depot.selected(w))
            w.mem.pop("decision_stop")
            w.registry.projects["bus-pickup-"+depot.ELECTRIC]["owner"]="player"
            self.assertFalse(depot.selected(w))

    def test_dry_finished_bin_does_not_prevent_small_paid_lot(self):
        from faiThink.skills.logistics_self import supply
        w=self.w
        item=depot.FLOOR
        key=slot_key(w.surface,[6.5,4.5])
        q=build(w,"bus-"+item,[part("assembling-machine-2",6.5,4.5)],kind="belt-line",
                transport="belt",missing_units={key:72})
        w.commanded=("launch",)
        w.frames["research"]["researched"].append("electronics")
        w.frames["inv"]["main"].update(free=40,slots=[[1,"copper-plate",40],[2,"steel-plate",80]])
        cargo={item:15}
        self.assertFalse(depot.portable(w,{item:50}))
        self.assertEqual(depot.portable(w,cargo),{item})
        self.assertFalse(depot.for_manifest(w,cargo))
        done,step=supply(w,cargo,"silo-1",portable={item})
        self.assertFalse(done)
        self.assertEqual(step.name,"craft")
        self.assertEqual(step.args["recipe"],item)
        self.assertIn(step.args["count"],range(1,5))
        w.mem["decision_stop"]={"at":w.tick}
        self.assertFalse(depot.portable(w,cargo))
        w.mem.pop("decision_stop")
        q["missing_units"].clear()
        self.assertFalse(depot.portable(w,cargo))
