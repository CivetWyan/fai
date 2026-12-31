from math import dist
import unittest

from faiThink.core.registry import position
from faiThink.planners.oil_route import OIL, audit, booster, connect, extent, previous
from faiThink.skills.base import footprint, part
from faiThink.skills.oil_trunk import feed
from faiThink.tests.offline.test_long_run import board,build,install


def route(target):
    w=board()
    w.frames["research"].update(researched=["steam-power","fluid-handling","automation","logistics","engine"])
    a=build(w,"well-1",[part("pipe",.5,.5,fluid=OIL)],kind="well",tap=[.5,.5])
    b=build(w,"bus-petrochem",[part("pipe",*target,fluid=OIL,tap=OIL)])
    return w,a["parts"],b["parts"]


class OilRoute(unittest.TestCase):
    def test_short_header_checks_all_buried_pairs_and_output(self):
        goal=[48.5,1.5]
        w,a,b=route(goal)
        rows,end=connect(w,[.5,.5],goal,a)
        self.assertEqual(dist(end,goal),1)
        self.assertTrue(audit(a+rows+b,[.5,.5],goal))
        tube=next(r for r in rows if r["item"]=="pipe-to-ground")
        rows.remove(tube)
        self.assertFalse(audit(a+rows+b,[.5,.5],goal))

    def test_ordinary_pipes_can_reach_an_existing_inlet(self):
        goal=[3.5,.5]
        w,a,b=route(goal)
        w.frames["research"]["researched"]=[]
        rows,end=connect(w,[.5,.5],goal,a)
        self.assertEqual([position(r) for r in rows],[[1.5,.5],[2.5,.5]])
        self.assertTrue(audit(a+rows+b,[.5,.5],goal))

    def test_routes_around_water_or_tunnels_under_short_crossing(self):
        goal=[150.5,.5]
        for width in (6,22,48):
            w,a,b=route(goal)
            for j in range(-25,26):
                row=w.view["grid"][80+j]
                w.view["grid"][80+j]=row[:94]+"#"*width+row[94+width:]
            rows,end=connect(w,[.5,.5],goal,a)
            self.assertTrue(audit(a+rows,[.5,.5],end))
            self.assertTrue(all(w.tile(position(r))=="." for r in rows))
            if width==22:
                self.assertGreater(max(abs(r["y"]) for r in rows),25)
            if width==48:
                self.assertGreater(abs(end[1]),5)

    def test_powered_booster_splits_a_long_run(self):
        w,a,b=route([400.5,.5])
        self.assertIsNone(booster(w,[.5,.5],[400.5,.5]))
        install(w,"bus-grid","small-electric-pole",[.5,3.5],42,electric_net=1)
        w.registry.refresh(w)
        parts,end=booster(w,[.5,.5],[400.5,.5])
        self.assertEqual(footprint(parts[0]),{(1,0),(2,0)})
        self.assertEqual(parts[0]["direction"],"east")
        self.assertEqual(end,[3.5,.5])
        build(w,"bus-oil-1",parts,booster=True,end=end)
        w.mem["factory_bus"]["oil_segments"]=["bus-oil-1"]
        self.assertEqual(list(map(position,previous(w))),[end])

    def test_long_route_waits_for_a_pump_before_departing(self):
        w,a,b=route([400.5,.5])
        self.assertEqual(feed(w),(False,None))
        self.assertIn("发动机",w.mem["waiting"])
        self.assertFalse(w.mem["factory_bus"]["oil_segments"])

    def test_prepare_a_long_trip_with_paid_pairs_and_straight_pipes(self):
        from collections import Counter
        from unittest.mock import patch
        from faiThink.plan.economy import hand_bill
        from faiThink.skills.oil_trunk import pipe_order, stage
        w,_,_=route([530.5,.5])
        bill=hand_bill(pipe_order(530,True),Counter(),w.done)
        self.assertGreaterEqual(bill.missing["iron-plate"],937)
        self.assertLessEqual(bill.missing["iron-plate"],1100)
        container=w.frames["inv"]["main"]
        container.update(free=22,slots=[[1,"pump",2],[2,"small-electric-pole",5],[3,"iron-plate",100]])
        with patch("faiThink.skills.oil_trunk.fetch",side_effect=[None,"load"]) as get:
            self.assertEqual(stage(w,2,530),(False,"load"))
            self.assertEqual(get.call_args.kwargs["count"],bill.missing["iron-plate"]-100)
        self.assertNotIn("pipe_departure",w.mem["factory_bus"])
        container["slots"][2][2]=1000
        ready,step=stage(w,2,530)
        self.assertFalse(ready)
        self.assertEqual(step.args["recipe"],"pipe-to-ground")
        w.me["crafting_queue"]=[["pipe",100,True],["pipe-to-ground",10,False]]
        ready,step=stage(w,2,530)
        self.assertEqual(step.args["recipe"],"pipe")
        w.me["crafting_queue"].append(["pipe",18,False])
        self.assertEqual(stage(w,2,530),(True,None))
        w.me.update(pos=[-235.5,.5])
        w.mem["factory_bus"]["pipe_departure"]-=6000
        container["slots"][2][2]=90
        with patch("faiThink.skills.oil_trunk.fetch",return_value="retreat"):
            self.assertEqual(stage(w,2,355),(True,None))

    def test_return_to_town_during_short_segment_refills_for_remaining_route(self):
        from unittest.mock import patch
        w,a,b=route([1.5,.5])
        w.local["base"]=[0,0]
        w.registry.projects["well-1"]["tap"]=[-244.5,.5]
        pid="bus-oil-3"
        p=build(w,pid,[part("pipe",-243.5,.5,fluid=OIL)],kind="pipe-line",end=[-243.5,.5])
        p.pop("installed")
        p["status"]="building"
        w.mem["factory_bus"].update(oil_segments=[pid],pipe_departure=w.tick-6000)
        with patch("faiThink.skills.oil_trunk.stage",return_value=(False,"load")) as restock:
            self.assertEqual(feed(w),(False,"load"))
            self.assertEqual(restock.call_args.args[-1],246)

    def test_no_50_second_automatic_pipe_queue_before_a_booster_outlet(self):
        from faiThink.skills.oil_trunk import prefabricate
        from faiThink.plan.economy import hand_bill
        w,_,_=route([530.5,.5])
        for pipes in (0,12,43,67,98,110):
            w.frames["inv"]["main"].update(free=24,slots=[[1,"iron-plate",255],[2,"pipe",pipes]])
            step=prefabricate(w,400)
            self.assertEqual(step.args["recipe"],"pipe-to-ground")
            n=step.args["count"]
            self.assertLessEqual(hand_bill({"pipe-to-ground":2*n},w.stock,w.done).seconds,12)
            if pipes>=100:
                self.assertEqual(n,10)

    def test_nearly_empty_bin_allows_parallel_construction_before_long_trip(self):
        from unittest.mock import patch
        from faiThink.skills.oil_trunk import stage
        w,_,_=route([530.5,.5])
        inv=w.frames["inv"]["main"]
        inv.update(free=24,slots=[[1,"pump",2],[2,"iron-plate",107],[3,"small-electric-pole",4]])
        w.local["base"]=[0,0]
        with patch("faiThink.skills.oil_trunk.fetch",return_value=None):
            self.assertEqual(stage(w,2,530),(False,None))
            self.assertNotIn("pipe_departure",w.mem["factory_bus"])
            inv["slots"].append([4,"pipe",109])
            ready,step=stage(w,2,530)
            self.assertEqual((ready,step.args["recipe"],step.args["count"]),(False,"pipe-to-ground",10))
            self.assertNotIn("pipe_departure",w.mem["factory_bus"])
            inv["slots"].pop()
            w.mem["factory_bus"]["pipe_loading"]-=10801
            stage(w,2,530)
            self.assertIn("pipe_departure",w.mem["factory_bus"])

    def test_collecting_pole_wood_can_cross_the_home_radius(self):
        from unittest.mock import patch
        from faiThink.skills.oil_trunk import stage
        w,_,_=route([530.5,.5])
        w.frames["inv"]["main"].update(free=24,slots=[[1,"pump",2],[2,"iron-plate",107]])
        w.local["base"]=[0,0]
        with patch("faiThink.skills.oil_trunk.supply",return_value=(False,"wood")) as place_order, \
                patch("faiThink.skills.oil_trunk.fetch",return_value="iron") as pick:
            for pos in ([40,86],[37,121],[33,137]):
                w.me.update(pos=pos)
                self.assertEqual(stage(w,2,530),(False,"wood"))
                self.assertEqual(place_order.call_args.args[1],{"small-electric-pole":4})
            pick.assert_not_called()

    def test_pump_breaks_the_span_only_after_the_last_piece_is_installed(self):
        from unittest.mock import patch
        w,a,b=route([5.5,.5])
        p=build(w,"bus-oil-1",[part("pipe",4.5,.5,fluid=OIL)],
                kind="pipe-line",end=[4.5,.5],booster=True)
        w.mem["factory_bus"]["oil_segments"]=[p["id"]]
        p["status"]="building"
        with patch("faiThink.skills.oil_trunk.construct",return_value=None):
            self.assertEqual(feed(w),(False,None))
        with patch("faiThink.skills.oil_trunk.construct",side_effect=lambda w,p:p.update(status="installed")):
            self.assertEqual(feed(w),(True,None))

    def test_extent_is_inclusive_and_not_cumulative_length(self):
        self.assertEqual(extent([[.5,.5],[319.5,0],[130,300]]),320)
        self.assertEqual(extent([[.5,.5],[320.5,2.5]]),321)
