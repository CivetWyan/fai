"""Differential tests for both A* implementations. The slow path is the reference."""
import random
import unittest
from unittest.mock import patch
import layout
import route_accel
import router


def routes(seed):
    rng=random.Random(seed)
    b=layout.Build()
    dirs=(0,4,8,12)
    a=b.add("pipe",-5,0)
    z=b.add("pipe",6,0)
    b.box=(-6,-5,7,5)
    tiles=[(x,y) for x in range(-6,8) for y in range(-5,6)
           if (x,y) not in b.occ and (x,y) not in [(-4,0),(5,0)]]
    rng.shuffle(tiles)
    for _ in range(rng.randrange(8,50)):
        x,y=tiles.pop()
        name=rng.choice(("pipe","transport-belt","underground-belt","pipe-to-ground","fast-underground-belt","small-electric-pole"))
        b.add(name,x,y,rng.choice(dirs),type=rng.choice(("input","output")))
    b.forbid={tiles.pop() for _ in range(rng.randrange(4,26))}
    r=router.Router(b,rng.choice(tuple(router.UG)))
    r.allow_ug=bool(seed%5)
    r.refresh()
    r.reserved.update(tiles.pop() for _ in range(4))
    r.block.update(tiles.pop()for _ in range(3))
    r.arm.update(tiles.pop()for _ in range(2))
    r.fluid_feed.update(tiles.pop()for _ in range(3))
    starts=[(tiles.pop(),rng.choice(dirs),rng.choice((0,1.5,3)),i)for i in range(1+seed%3)]
    goals={tiles.pop():rng.choice(dirs)for _ in range(1+seed%5)}
    def run(fast):
        with patch.object(route_accel,"enabled",fast):
            return (r.astar_belt(starts,goals),r.astar_pipe({a},{z},underground=bool(seed%4)),
                    r.astar_pipe({a},{z},end_tile=(5,0),start_tile=(-4,0),underground=bool(seed%3)))
    return run


class RouterTests(unittest.TestCase):
    @unittest.skipUnless(route_accel.available(),"optional native module not built")
    def test_irregular_and_forced_turns(self):
        for i in range(64):
            run=routes(i)
            with self.subTest(seed=i):self.assertEqual(run(False),run(True))

    def test_missing_library(self):
        run=routes(12)
        base=run(False)
        with patch.object(route_accel,"_load",return_value=None):
            self.assertEqual(run(True),base)

    def test_directional_underground_and_goal(self):
        b=layout.Build()
        b.box=(0,0,6,0)
        b.add("underground-belt",3,0,0,type="input")
        r=router.Router(b,"transport-belt")
        r.refresh()
        starts=[((0,0),4,0,"a")]
        end={(6,0):4}
        self.assertTrue(r.astar_belt(starts,end)[1])
        self.assertIsNone(r.astar_belt(starts,{(6,0):12})[1])
        b.ents[0]["d"]=4
        r.refresh()
        self.assertIsNone(r.astar_belt(starts,end)[1])
        self.assertFalse(route_accel.solve(r,[((-1,0),4,0,None)],end,4))

    def test_subclass_terrain_policy(self):
        class Interior(router.Router):
            def free(self,t):
                return super().free(t) and t[0]<3
        b=layout.Build()
        b.box=(0,0,6,1)
        b.add("pipe",3,1)
        r=Interior(b,"fast-transport-belt")
        r.refresh()
        with patch.object(route_accel,"solve",side_effect=AssertionError):
            self.assertEqual(r.astar_belt([((0,0),4,0,"a")],{(6,0):4}),(None,None))
