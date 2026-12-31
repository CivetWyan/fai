"""Check physical donor geometry and capacity fallback without running a controller."""
from unittest import TestCase
from unittest.mock import Mock, patch

from faiThink.planners import industry_bus as ib
from faiThink.planners.bus_blocks import tile
from faiThink.skills.base import DELTAS
from faiThink.tests.offline.test_long_run import board


class Workshops(TestCase):
    def test_foundation_uses_spare_smelter_exits_before_rocket_workshop_inputs(self):
        from faiThink.skills.base import part
        from faiThink.tests.offline.test_long_run import build
        w=board()
        b=w.mem["factory_bus"]
        b["stages"]["regional-copper-plate"]=["bus-regional-copper-plate"]
        build(w,"bus-second-copper-plate",[part("transport-belt",2.5,4.5)])
        busy,spare,steel,cable,lds=(2,4),(7,4),(8,4),(12,4),(14,4)
        def pick(attempts,visible):
            b["survey"]={ib.FLOOR:attempts}
            points={ib.COPPER:[busy,spare,cable],ib.STEEL:[steel,lds]}
            ib.foundation_sources(w,points,visible)
            return points
        outlets={busy,spare,steel}
        self.assertEqual(pick(0,outlets),{ib.COPPER:[spare],ib.STEEL:[steel]})
        self.assertEqual(pick(2,{busy,steel})[ib.COPPER],[busy])
        self.assertEqual(pick(3,outlets)[ib.COPPER],[busy,spare])
        with self.assertRaisesRegex(ValueError,"steel-plate"):
            pick(4,{spare})
        self.assertEqual(pick(5,set())[ib.STEEL],[steel,lds])

    def test_processor_circuit_line_uses_the_actual_green_circuit_recipe(self):
        from faiThink.io.faibuild import FaiBuild
        from faiThink.planners.expedition import FULGORA_TECH
        b=ib.drawing(FaiBuild(),sorted(FULGORA_TECH),ib.CPU_GREEN)
        self.assertEqual(b.key,ib.CPU_GREEN)
        self.assertTrue(all(p["block"]==b.key for p in b.ports))
        self.assertEqual({p["item"]:p["feed_per_min"] for p in b.ports},
                         {ib.GREEN_CHIP:150,ib.IRON:150,ib.COPPER:225})
        self.assertTrue(any(r.get("recipe")==ib.GREEN_CHIP for r in b.rows))
        self.assertFalse(any(r.get("recipe")==b.key or "chest" in r["item"] for r in b.rows))

    def test_dedicated_processor_input_preserves_the_high_volume_cable_lane(self):
        from collections import Counter
        from faiThink.io.faibuild import FaiBuild
        from faiThink.planners.expedition import FULGORA_TECH
        w=board()
        w.frames["research"]["researched"]=[*FULGORA_TECH,"logistics-2"]
        w.mem["power"]=dict(capacity_kw=30600)
        self.assertEqual(ib.rates(w,ib.CPU_GREEN),(150,))
        w.mem["factory_bus"]["stages"]["regional-iron-plate"]=["bus-regional-iron-plate"]
        self.assertEqual(ib.rates(w,ib.CPU_GREEN),(300,240,150))
        b=ib.drawing(FaiBuild(),sorted(w.done),ib.CPU_GREEN,300)
        self.assertEqual({p["item"]:p["feed_per_min"] for p in b.ports},
                         {ib.GREEN_CHIP:300,ib.IRON:300,ib.COPPER:450})
        counts=Counter(r["item"] for r in b.rows)
        self.assertGreater(counts[ib.FAST],0)
        self.assertGreater(counts[ib.BELT],counts[ib.FAST])
        pins={tile(p["belt"]):p["item"] for p in b.ports}
        for row in b.rows:
            cell=tile((row["x"],row["y"]))
            if cell in pins:
                self.assertEqual(row["item"],ib.FAST if pins[cell]==ib.IRON else ib.BELT)
        w.mem["power"]["capacity_kw"]=18000
        self.assertEqual(ib.rates(w,ib.CPU_GREEN),(150,))

    def test_parallel_pickups_only_draw_from_certified_adjacent_cells(self):
        for along in ((1,0),(0,1),(-1,0),(0,-1)):
            u,v=along
            for demand,count in ((150,1),(225,2),(360,3)):
                donors={(u*i,v*i) for i in (-1,0,1)}
                free={(u*i+v*j,v*i-u*j) for i in range(-4,5) for j in range(1,6)}
                tap=ib.side_tap("plant",ib.COPPER,donors,(4*v,-4*u),free,[],demand=demand)
                self.assertTrue(tap.cells()<=free)
                self.assertGreaterEqual(tap.ports[0]["feed_per_min"],demand)
                junction=tile(tap.ports[0]["belt"])
                arms=[r for r in tap.rows if r["item"]=="fast-inserter"]
                outlets={tile([r["x"],r["y"]]):r for r in tap.rows if r["item"]==ib.BELT}
                self.assertEqual(len(arms),count)
                self.assertEqual(len(outlets),count)
                pole=next(r for r in tap.rows if r["item"]=="small-electric-pole")
                for arm in arms:
                    x,y=tile([arm["x"],arm["y"]])
                    dx,dy=DELTAS[arm["direction"]]
                    self.assertIn((x+dx,y+dy),donors)
                    self.assertLessEqual(max(abs(pole["x"]-x-.5),abs(pole["y"]-y-.5)),2)
                    cell=x-dx,y-dy
                    facing=DELTAS[outlets[cell]["direction"]]
                    if cell!=junction:
                        self.assertEqual(tuple(a+b for a,b in zip(cell,facing)),junction)

    def test_stone_brick_pickup_can_turn_in_two_tiles(self):
        free={(1,0),(2,0),(2,1),(2,2),(1,-1)}
        tap=ib.side_tap("workshop",ib.BRICK,[(0,0)],(2,7),free,[],demand=30)
        self.assertTrue(tap.cells()<=free)
        self.assertEqual(tile(tap.ports[0]["feed_from"]),(2,1))
        arm=next(r for r in tap.rows if r["item"]=="fast-inserter")
        self.assertEqual((arm["x"],arm["y"],arm["direction"]),(1.5,.5,"west"))
        self.assertEqual(tap.ports[0]["flow"],"south")
        for cells,demand in ((free-{(2,1)},30),(free,161)):
            with self.assertRaises(ValueError):
                ib.side_tap("workshop",ib.BRICK,[(0,0)],(2,7),cells,[],demand=demand)

    def test_full_lab_row_reserves_both_lanes_for_each_new_pack(self):
        from faiThink.planners.branches import research_row
        from faiThink.skills.base import footprint
        for turns in range(4):
            b=research_row(12,expand=True).move(turns,12,20)
            b.cells()
            ports={p["item"]:p for p in b.ports}
            self.assertEqual({k for k,p in ports.items() if p.get("spare")},
                             {ib.BLACK,ib.YELLOW,ib.PURPLE})
            cells={t:r for r in b.rows for t in footprint(r)}
            for pair in ((ib.BLUE,ib.YELLOW),(ib.BLACK,ib.PURPLE)):
                starts=[]
                for k in pair:
                    row=ports[k]
                    d=DELTAS[row["flow"]]
                    starts.append(tuple(i+j for i,j in zip(tile(row["belt"]),d)))
                self.assertEqual(starts[0],starts[1])
                p=starts[0]
                self.assertEqual(cells[p]["material"],"packs")
                served=set()
                while p in cells and cells[p]["item"]==ib.BELT:
                    for r in b.rows:
                        if r["item"] not in ("inserter","long-handed-inserter"):
                            continue
                        x,y=tile([r["x"],r["y"]])
                        dx,dy=DELTAS[r["direction"]]
                        n=1 if r["item"]=="inserter" else 2
                        if (x+dx*n,y+dy*n)==p:
                            lab=cells[(x-dx*n,y-dy*n)]
                            self.assertEqual(lab["item"],"lab")
                            served.add((lab["x"],lab["y"]))
                    p=tuple(i+j for i,j in zip(p,DELTAS[cells[p]["direction"]]))
                self.assertEqual(len(served),12)

    def test_narrow_donor_cannot_claim_high_throughput(self):
        for demand in (161,360,451):
            with self.assertRaises(ValueError):
                ib.side_tap("plant",ib.IRON,[(0,0)],(0,3),{(0,y) for y in range(1,6)},
                            [(2.5,1.5)],demand=demand)

    def test_downgrade_when_blocked_or_power_limited(self):
        w=board()
        self.assertEqual(ib.rates(w,ib.CPU),(12,8,4))
        with patch.object(ib,"foundation",return_value=Mock()), patch.object(
                ib,"workshop",side_effect=[ValueError("无双取料位"),("ok",[])]) as planner:
            self.assertEqual(ib.expand(w,ib.CPU),("ok",[]))
            self.assertEqual([call.args[-1] for call in planner.call_args_list],[12,8])
        with patch.object(w.registry,"local",return_value=[dict(status="low_power")]*3):
            self.assertEqual(ib.rates(w,ib.CPU),(4,))
