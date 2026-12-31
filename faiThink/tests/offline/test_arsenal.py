"""Inventory, targeting and perimeter regressions from the Bastion game tests."""
import unittest

from faiThink.exec.executor import observed
from faiThink.plan.security import supplies
from faiThink.planners import flame, sortie, threats
from faiThink.planners.branches import research_row
from faiThink.planners.industry_bus import military_inputs
from faiThink.reflex.reflex import emergency, fire_shelter
from faiThink.skills import arsenal, military as kit
from faiThink.skills.base import part, footprint
from faiThink.skills.storage import reserved
from faiThink.tests.offline.test_defense import base, tower


def equipped():
    w=base()
    w.frames["inv"]["guns"]["slots"] += [[2,arsenal.FLAME,1],[3,arsenal.ROCKET,1]]
    w.frames["inv"]["ammo"]["slots"] += [[2,"flamethrower-ammo",20],[3,"rocket",28]]
    w.frames["inv"]["main"]["slots"]=[[1,kit.PACK,10],[2,kit.AP,260],[3,"raw-fish",20],[4,kit.TOWER,3]]
    w.me["gun_index"]=2
    return w


class Arsenal(unittest.TestCase):
    def test_depart_counts_only_magazines_and_requires_whole_kit(self):
        for i in range(4):
            w=equipped()
            row=tower(w)
            row["ammo"]=[[kit.AMMO,60]]
            w.registry.refresh(w)
            w.local["nests"]={"a":dict(pos=[125,8],tick=w.tick,name="biter-spawner")}
            w.frames["charted"]=dict(surface=w.surface,t=w.tick,pollution=[[3,0,15]])
            report=threats.assess(w)
            self.assertEqual(kit.magazine_count(w),300)
            stack=w.frames["inv"]["main"]["slots"][i]
            stack[2]-=1
            sortie.depart(w,report)
            self.assertFalse(w.local.get("sortie"))
            stack[2]+=1
            self.assertEqual(sortie.depart(w,report).name,"walk_to")
            self.assertEqual(reserved(w)[kit.AP],300)

    def test_upgrade_and_mixed_magazines(self):
        w=equipped()
        s=kit.arm(w)
        self.assertEqual((s.args["src"],s.args["dst"]),("main:2","ammo:1"))
        self.assertNotIn("count",s.args)
        w.frames["inv"]["main"]["slots"].append([5,kit.URANIUM,50])
        self.assertEqual(kit.arm(w).expect["item"],kit.URANIUM)
        self.assertIsNone(kit.arm(w,urgent=True,standby=True))
        self.assertEqual(kit.arm(w,urgent=True).args["slot"],1)

    def test_craft_ap_from_existing_magazines(self):
        w=equipped()
        w.frames["research"]["researched"]+=["logistic-science-pack","military-2"]
        w.frames["inv"]["main"]["slots"][1][1]=kit.AMMO
        w.frames["inv"]["main"]["slots"]+=[[5,"steel-plate",10],[6,"copper-plate",20]]
        step=supplies(w)
        self.assertEqual((step.args["recipe"],step.args["count"]),(kit.AP,10))

    def test_rocket_stationary_only(self):
        w=equipped()
        x,y=w.pos
        nest=["biter-spawner","unit-spawner",x+31,y,350]
        w.view["enemies"]=[nest]
        self.assertEqual(arsenal.bombard(w,nest,"raid").args["slot"],3)
        w.me["gun_index"]=3
        s=arsenal.bombard(w,nest,"raid")
        self.assertTrue(s.args["hold_position"] and s.args["spawner_only"])
        self.assertFalse(observed(w,s))
        nest[4]=150
        self.assertTrue(observed(w,s))
        w.view["enemies"].append(["small-biter","unit",x+6,y,15])
        self.assertIsNone(arsenal.bombard(w,nest,"raid"))
        self.assertIsNone(arsenal.bombard(w,w.view["enemies"][-1],"raid"))
        self.assertTrue(sortie.armed(w))

    def test_flame_cone_and_close_range(self):
        w=equipped()
        x,y=w.pos
        w.view.update(entities=[],entities_total=0)
        w.view["enemies"]=[["small-biter","unit",x+10,y,15],["small-biter","unit",x+11,y,15]]
        self.assertIn("喷火枪",emergency(w).reason)
        w.view["entities"].append(dict(pos=[x+7,y],type="transport-belt"))
        self.assertEqual(emergency(w).args["slot"],1)
        w.view["entities"]=[]
        w.view["enemies"][0][2]=x+2
        self.assertEqual(emergency(w).args["slot"],1)

    def test_evacuate_flame_arc(self):
        w=equipped()
        x,y=w.pos
        pos=[x,y-6]
        w.registry.installed(w.surface,dict(name=flame.TURRET,pos=pos,unit=99),"fire",w.tick)
        w.registry.local(w.surface,flame.TURRET)[0]["dir"]=8
        self.assertIsNone(fire_shelter(w))
        w.view["enemies"]=[["small-biter","unit",x,y+20,15]]
        step=emergency(w)
        self.assertEqual(step.name,"walk_to")
        self.assertLess(step.args["y"],pos[1])

    def test_avoid_repairing_a_belt_in_a_loaded_turrets_fire_lane(self):
        from faiThink.planners.fire_path import firing_arcs,exposed,workshop_stance
        w=equipped()
        x,y=w.pos
        gun=dict(name=flame.TURRET,pos=[x,y-10],unit=99)
        w.registry.installed(w.surface,gun,"fire",w.tick)
        w.registry.local(w.surface,flame.TURRET)[0].update(dir=8,fluid=[["crude-oil",199]])
        arcs=firing_arcs(w)
        self.assertTrue(exposed(w.pos,arcs))
        self.assertIsNone(workshop_stance(w,w.pos,arcs))
        step=workshop_stance(w,[x,y-6],arcs)
        self.assertEqual(step.name,"walk_to")
        self.assertFalse(exposed(step.expect["pos"],arcs))
        w.view["enemies"]=[["medium-biter","unit",x,y+30,15]]
        w.me["health"]=85
        self.assertIn("射界",emergency(w).reason)

    def test_oil_and_wall_geometry(self):
        for u,v in ((1,0),(-1,0),(0,1),(0,-1)):
            towers,pipes,ends=flame.battery([10,18],u,v,-6,3,"crude-oil")
            cells=set().union(*(footprint(p) for p in towers+pipes))
            self.assertEqual(len(cells),22)
            self.assertEqual(len(pipes),4)
            self.assertEqual([abs(towers[1][k]-towers[0][k]) for k in ("x","y")],[4*abs(v),4*abs(u)])
            dense,tubes,tips=flame.battery([10,18],u,v,-6,5,"crude-oil",spacing=2)
            self.assertEqual(tips,ends)
            self.assertEqual(tubes,[])
            filled=set().union(*(footprint(d) for d in dense))
            self.assertEqual(len(filled),30)
            self.assertLessEqual(cells,filled)
            self.assertTrue(flame.connected([flame.pipe_at(tips[0],"crude-oil"),*dense,
                                             flame.pipe_at(tips[1],"crude-oil")]))
            self.assertFalse(cells.intersection(ends))
            for p in towers:
                self.assertEqual(len(footprint(p)),6)
            for end in ends:
                self.assertTrue(flame.near(end)&cells)
        w=equipped()
        self.assertEqual(w.cfg["reflex"]["wall_layers"],3)

    def test_through_ports_match_build_model_in_all_four_directions(self):
        for u,v in ((1,0),(-1,0),(0,1),(0,-1)):
            towers,pipes,ends=flame.battery([10,18],u,v,-6,3,"crude-oil")
            tiles=[flame.pipe_at(pt,"crude-oil") for pt in ends]
            full=tiles[:1]+list(flame.interleave(towers,pipes))+tiles[1:]
            self.assertTrue(flame.connected(full))
            self.assertTrue(flame.connected(full[::-1]))
            self.assertFalse(flame.connected(full[:2]+full[3:]))
            full[1]["direction"]={0:"south",8:"north",4:"west",12:"east"}[
                {(-1,0):12,(1,0):4,(0,1):8,(0,-1):0}[u,v]]
            self.assertFalse(flame.connected(full))

    def test_prior_branches_count_towards_extent_and_remote_hits_need_gun_cover(self):
        from faiThink.tests.offline.test_long_run import board,install
        from faiThink.planners.defense import primary_fronts
        spine=[flame.pipe_at((x,0),"crude-oil") for x in range(319)]
        self.assertTrue(flame.connected([flame.pipe_at((319,0),"crude-oil")],spine))
        self.assertFalse(flame.connected([flame.pipe_at((319,0),"crude-oil"),flame.pipe_at((320,0),"crude-oil")],spine))
        w=board()
        w.mem["factory_bus"]["station_guard"]=dict(pos=[10,4],u=1,v=0)
        w.local["breaches"]=[dict(pos=[15,8],tick=w.tick,lost=12,waves=3)]
        self.assertEqual(primary_fronts(w),[])
        install(w,"guard-power",kit.TOWER,[14,5],5194,ammo=[[kit.AP,9]],type="ammo-turret")
        w.registry.refresh(w)
        self.assertEqual(primary_fronts(w),[([26,8],"front-power",[],1,0)])

    def test_unfed_tower_never_counts_as_running(self):
        w=base()
        p=w.registry.register("test",w.surface,w.tick,"flame",[part(flame.TURRET,0,.5)],oil="crude-oil")
        p["status"]="installed"
        flame.service(w,p)
        self.assertNotEqual(p["status"],"running")

    def test_lab_retrofit_all_four_orientations(self):
        for turn in range(4):
            block=research_row(2).move(turn,0,0)
            free={(i,j) for i in range(-20,21) for j in range(-20,21)}-block.cells(False)
            extra=next(military_inputs(block,free))
            self.assertTrue(extra.cells()<=free)
            self.assertEqual(extra.ports[0]["item"],arsenal.BLACK)
            self.assertEqual(extra.rows[0]["item"],"long-handed-inserter")
