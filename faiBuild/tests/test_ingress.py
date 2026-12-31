"""Regression cases for hidden feed tiles and construction manifests."""
import unittest

import ingress
import integrity
import projects
import yard


class IngressTests(unittest.TestCase):
    def trial(self,blocked=None,extra=None,**plan):
        entries={(0,0):dict(n="transport-belt",d=8),(0,-2):dict(n="pipe",d=0),
                 (1,-1):dict(n="pipe",d=0),(-1,-1):dict(n="pipe",d=0)}
        for point in blocked or []:entries[point]=dict(n="pipe",d=0)
        entries.update(extra or {})
        port=[dict(kind="input",item="coal",feed_from=[.5,-.5],belt=[.5,.5])]
        return ingress.solve(port,{p:j for j,p in enumerate(entries)},list(entries.values()),plan)

    def test_reach(self):
        joins,missed=self.trial()
        self.assertFalse(missed)
        self.assertEqual(joins[0]["belt"],"underground-belt")
        self.assertEqual(joins[0]["entry"],[0,-3])
        self.assertEqual(joins[0]["feed_from"],[0,-4])
        self.assertFalse(self.trial(researched=[])[0])
        self.assertFalse(self.trial(blocked=[(0,-t)for t in range(3,16)])[0])
        joins,_=self.trial(blocked=[(0,-t)for t in range(3,7)])
        self.assertEqual(joins[0]["belt"],"fast-underground-belt")

    def test_no_hijack(self):
        extra={(0,-2):dict(n="underground-belt",d=8,type="output"),
               (0,-4):dict(n="underground-belt",d=8,type="input")}
        self.assertFalse(self.trial(extra=extra)[0])
        extra={(0,-2):dict(n="underground-belt",d=0,type="output"),
               (0,-4):dict(n="underground-belt",d=0,type="input")}
        self.assertNotEqual(self.trial(extra=extra)[0][0]["belt"],"underground-belt")
        extra={(0,-2):dict(n="underground-belt",d=4,type="output"),
               (-3,-2):dict(n="underground-belt",d=4,type="input")}
        self.assertEqual(self.trial(extra=extra)[0][0]["belt"],"underground-belt")

    def test_world_coordinates(self):
        for flow in ("north","south","east","west"):
            with self.subTest(flow=flow):
                x0,y0=17,-25
                result=projects.plan(kind="line",item="lithium",planet="aquilo",per_min=30,
                                     origin=[x0,y0],flow=flow,side='west' if flow=='north' else None)
                d=result['design']
                self.assertTrue(result['validation']['ok'])
                self.assertFalse(d["heating"]["uncovered"])
                s=d["connectors"][0]
                self.assertEqual(s["item"],"holmium-plate")
                self.assertEqual(s["direction"],flow)
                bp=yard.decode(d["blueprint"])
                new=bp["entities"][-2:]
                for e,pos in zip(new,(s["entry"],s["exit"])):
                    self.assertEqual((e["position"]["x"]+x0,e["position"]["y"]+y0),(pos[0]+.5,pos[1]+.5))
                    self.assertEqual(e["name"],s["belt"])
                self.assertEqual([e["type"]for e in new],["input","output"])
                self.assertEqual(d["materials"][s["belt"]],sum(e["name"]==s["belt"]for e in bp["entities"]))
                self.assertEqual(d["heating"]["by_item"][s["belt"]],s["heating_kw"])
                self.assertTrue(integrity.check(d,d["plan"])["ok"])

    def test_reference(self):
        q=projects.plan(kind="line",item="electromagnetic-science-pack",per_min=45,planet="fulgora")
        self.assertTrue(q["validation"]["ok"])
        d=q["design"]
        self.assertEqual(len(d["place"]),1372)
        self.assertTrue(any(p.get("turn")and p["item"]=="copper-cable"for p in d["connectors"]))
        import district
        self.assertEqual(district.blocked_ports(d),[])
        p=next(p for p in d["ports"] if p["item"]=="holmium-ore")
        e=next(e for e in d["place"]if [e["x"],e["y"]]==p["belt"])
        self.assertEqual((e["item"],e["type"]),("underground-belt","input"))
        self.assertNotIn("water",q["feed_per_min"])

    def test_belt_inventory(self):
        import district
        q=projects.plan(kind="line",planet="vulcanus",item="turbo-transport-belt",per_min=20)
        self.assertEqual(district.blocked_ports(q["design"]),[])
        self.assertEqual({s["item"]for s in q["connectors"]},{"coal","tungsten-ore"})
        self.assertTrue(q["validation"]["ok"])

    def test_ore_window(self):
        args=dict(kind="line",planet="gleba",item="copper-ore",per_min=840)
        q=projects.plan(args)
        self.assertEqual(q["ore_windows"]["copper-ore"]["stop_at"],28)
        self.assertEqual(q["ore_windows"]["copper-ore"]["overflow_at"],56)
        for s,n in ((0,6),(1,14),(4,40)):
            z=projects.plan(dict(args,ore_window_s=s))
            self.assertEqual(z["ore_windows"]["copper-ore"]["stop_at"],n)
            conditions=[e["circuit"].get("enable_if")for e in z["design"]["place"]if e.get("circuit")]
            self.assertIn(["copper-ore","<",n],conditions)
            self.assertIn(["copper-ore",">=",2*n],conditions)
        for s in (False,-1,7,"2"):
            self.assertEqual(projects.call(dict(args,ore_window_s=s))["status"],"blocked")
