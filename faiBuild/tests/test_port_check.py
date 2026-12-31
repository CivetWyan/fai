"""Observed circuit-free junctions are allowed only with a confirmed direction."""
import unittest
import copy
import foreman
import diagnose
import projects
import geo


def facility(name,pos,n,**kwargs):
    return dict(name=name,pos=pos,unit=n,type=geo.etype(name),**kwargs)


class ExistingPorts(unittest.TestCase):
    def setUp(self):
        self.plan=dict(planet='nauvis',kind='line',item="iron-plate",per_min=60,design=dict(
            place=[dict(item="transport-belt",x=3.5,y=2.5,direction="east")],
            ports=[dict(kind="input",item="iron-ore",belt=[3.5,2.5],feed_from=[2.5,2.5])]))
        self.d=self.plan['design']
        self.t=facility("transport-belt",[3.5,2.5],9,dir=4)
        self.s=facility("transport-belt",[2.5,2.5],7,dir=4)
        self.t["belt_in"]=[dict(self.s)]
        self.s["belt_out"]=[dict(unit=9,pos=self.t['pos'],name=self.t["name"])]
        self.v=dict(surface="nauvis",origin=[0,0],t=240,grid=["."*9]*7,entities=[self.t,self.s])

    def check(self,status,blocked=0,rescan=False):
        site=foreman.inspect_site(self.d,self.v)
        self.assertEqual(site["interface_counts"],{status:1})
        self.assertEqual(site["conflicts"],blocked)
        self.assertEqual(bool(site["rescan"]),rescan)
        diag=diagnose.analyze(self.plan,[self.v])
        self.assertEqual(diag['interface_counts'],{status:1})
        return diag

    def test_existing_input(self):
        self.check("connected")
        self.s.update(dir=12)
        self.assertEqual(self.check("direction",1)['stage'],'configuration')
        self.s.update(dir=4,unit=15)
        self.check("changed",1)
        self.s.update(unit=7,force="other")
        self.check("foreign",1)
        self.s.update(force="player",upgrade_to="fast-transport-belt")
        self.check("pending",1)

    def test_details(self):
        self.s.update(summary=True)
        self.t.update(summary=True)
        self.assertEqual(self.check("details",rescan=True)["stage"],"site")
        self.s.pop("summary")
        self.check("connected")
        self.s.update(belt_out=[],dir=4)
        self.check("disconnected",1)
        self.v["entities"]=[self.s]
        self.check("occupied",1)

    def test_output_bend(self):
        self.d['ports'][0]=dict(kind="output",item="iron-plate",belt=[3.5,2.5],flow="east")
        self.s.update(pos=[4.5,2.5],dir=8,belt_in=[dict(unit=9)])
        self.t.update(belt_out=[dict(unit=7)])
        self.check("connected")
        self.s["belt_in"]=[]
        self.check("disconnected",1)

    def test_lagged_links(self):
        fresh=copy.deepcopy(self.v)
        fresh.update(t=420,origin=[3,0],entities=[self.t])
        self.v=dict(views=[fresh,self.v])
        self.check("time",rescan=True)

    def test_water(self):
        self.d["place"][0].update(item="pipe")
        self.d['ports'][0]=dict(kind="input",item="water",pipe=[3.5,2.5],feed_from=[2.5,2.5],fluid=True)
        self.s.update(name="pipe",type="pipe",fluid=[["water",100]])
        self.t.update(name="pipe",type="pipe",links={"W":dict(name="pipe",unit=7,pos=self.s["pos"])})
        self.check("connected")
        self.s["fluid"]=[["steam",18]]
        self.assertEqual(self.check("fluid",1)["stage"],"configuration")
        self.s["fluid"]=[]
        self.s["ports"]=[dict(flow="input",connected=dict(self.t))]
        self.check("direction",1)

    def test_tower_role(self):
        q=projects.plan(kind="line",planet="gleba",item="copper-ore",per_min=120)
        towers=[s for s in q["design"]["place"]if s["item"]=="heating-tower"]
        self.assertTrue(towers)
        self.assertTrue(all(z.get("duty")=="organic_overflow"for z in towers))
        d=self.d
        d["ports"]=[]
        z=d["place"][0]
        z.update(item="heating-tower",duty="organic_overflow")
        self.t.update(name="heating-tower",type="burner-generator",status="no_fuel")
        self.v["entities"]=[self.t]
        report=diagnose.analyze(self.plan,[self.v])
        self.assertEqual(report["status_counts"]["overflow_idle"],1)
        self.assertEqual(report["stage"],"observe")
        del z["duty"]
        self.assertEqual(diagnose.analyze(self.plan,[self.v])["stage"],"fuel")
