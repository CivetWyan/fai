from collections import Counter
from types import SimpleNamespace
from unittest import TestCase

import perimeter as wall
from pipe_segments import component,extent


class WholeDistrict(TestCase):
    def test_two_ports_all_corners_and_rail_gates_on_all_sides(self):
        for n in (2,4):
            plan=wall.plan([-120,-128,131,161],spacing=n,
                           rails={"east":[-69,-59,-53],"south":[51,57],"north":[51,57],"west":[-69,-59,-53]})
            used=set()
            grid=SimpleNamespace(ents=[],occ={})
            for r in plan["parts"]:
                q=wall.cells(r)
                self.assertFalse(used&q)
                used.update(q)
                if r["item"] not in (wall.PIPE,wall.TUNNEL,wall.TOWER):
                    continue
                for pt in q:
                    grid.occ[pt]=len(grid.ents)
                x,y=map(min,zip(*q))
                grid.ents.append(dict(name=r["item"],d=4*wall.FACES.index(r["direction"]),tx=x,ty=y))
            self.assertEqual(len(component(grid,0)),len(grid.ents))
            self.assertTrue(max(extent(grid,range(len(grid.ents))))<=320)
            self.assertEqual(plan["counts"]["gate"],28)
            for row in plan["parts"]:
                if row["layer"]=="gun":
                    self.assertEqual(row["direction"],row["face"])
                if row["layer"]=="teeth":
                    self.assertEqual((row["x"]+row["y"])%2,1)
                    self.assertIn(row["depth"],range(2,6))
            self.assertEqual({next(iter(wall.cells(r))) for r in plan["parts"] if r["layer"]=="wall"},
                             {(x,y) for _,x,y in wall.perimeter(plan["bounds"])})
            self.assertEqual(len(plan["spare"])>0,n==4)
            if n==4:
                plugs={next(iter(wall.cells(r))) for r in plan["parts"] if r.get("reserved")}
                for tower in plan["spare"]:
                    self.assertEqual(len(plugs&wall.cells(tower)),2)

    def test_one_gap_wrong_way_dry_or_unprotected_machine_blocks_acceptance(self):
        d=wall.plan(wall.box([(-75,-21),(85,13)]))
        obs={(r["x"],r["y"]):dict(name=r["item"],direction=r["direction"],
                      fluid="crude-oil",amount=10) for r in d["parts"]}
        self.assertTrue(wall.audit(d,[[0,0]],obs)["complete"])
        self.assertFalse(wall.audit(d,[[150,0]],obs)["sealed"])
        row=next(a for a in d["parts"] if a["item"]==wall.TOWER)
        e=obs[row["x"],row["y"]]
        e["amount"]=0
        self.assertFalse(wall.audit(d,[],obs)["covered"])
        e.update(amount=5,direction="south")
        self.assertFalse(wall.audit(d,[],obs)["covered"])
        obs.pop(next((r["x"],r["y"]) for r in d["parts"] if r["item"]=="gate"))
        self.assertFalse(wall.audit(d,[],obs)["sealed"])
        self.assertEqual(sum(wall.audit(d,[],obs)["gaps"].values()),1)

    def test_no_network_larger_than_fluid_extent_or_gate_on_a_corner(self):
        for box,args in (([0,0,401,81],{}),([0,0,81,81],dict(rails={"east":[11]})),
                         ([0,0,81,81],dict(rails={"east":[44]}))):
            with self.assertRaises(ValueError):
                wall.plan(box,**args)
