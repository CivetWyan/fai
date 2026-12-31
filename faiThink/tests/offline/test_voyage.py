import unittest

from faiThink.exec.executor import observed
from faiThink.plan.milestones import met
from faiThink.planners.expedition import shuttle
from faiThink.skills.base import part
from faiThink.skills.landing import PAD
from faiThink.skills.orbit import stage_project
from faiThink.skills.parcel import POD, change, land_pad, pickup, request
from faiThink.skills.unload import unload
from faiThink.skills.voyage import activate, aboard_ready, cargo, occupied, return_manifest
from faiThink.social.ownership import check
from faiThink.tests.offline.helpers import world
from faiThink.tests.offline.test_expedition import ship_and_silo


def fleet(w):
    ship,silo = ship_and_silo(w)
    q = stage_project(w,silo,ship,{"stage":"inner","label":"test","rows":[part("pipe",6.5,7.5)]})
    q.update(started=400,status="running")
    return ship,q


class Voyage(unittest.IsolatedAsyncioTestCase):
    def test_return_freight_accounts_for_two_independent_rockets(self):
        for planet in ("vulcanus","fulgora"):
            bill = return_manifest(planet)
            self.assertEqual(occupied(bill),35)
            self.assertEqual(bill["processing-unit"],300)
            self.assertEqual(bill["low-density-structure"],100)
            self.assertEqual(bill["rocket-fuel"],100)
            self.assertNotIn("rocket-silo",bill)

    def test_freight_requires_new_stock_and_preserves_old_requests(self):
        w = world("landing")
        ship,q = fleet(w)
        ship.update(paused=True,schedule=None)
        row = w.at([42,8],PAD)
        p = w.registry.register("landing-nauvis","nauvis",0,"landing",[part(PAD,42,8)],outlet=[42,8])
        w.registry.installed(w.surface,row,p["id"],w.tick)
        q["parcel"] = dict(installed=200,unit=row["unit"])
        q["mission"] = dict(planet="nauvis",kind="return_silo",kit={"steel-plate":10})
        w.frames["inv"].update(main=dict(slots=[[1,"steel-plate",10]],free=79),opened=None)
        ship["hub"]["contents"] = [["steel-plate",10]]
        row["items"] = []
        self.assertEqual(unload(w,q).name,"set_request")
        ship["hub"]["contents"] = []
        row["items"] = [["steel-plate",10]]
        self.assertEqual(unload(w,q).name,"take")
        row["items"] = []
        w.frames["inv"]["main"]["slots"][0][2] = 20
        self.assertIsNone(unload(w,q))
        self.assertEqual(q["mission"]["receipt"],{"steel-plate":10})
        pack = "metallurgic-science-pack"
        ship["hub"]["contents"] = [[pack,100]]
        home = q["mission"]["home_delivery"] = dict(planet="nauvis",kind="export",
                                         kit={pack:100},pad_unit=row["unit"])
        white = dict(name="space-science-pack",slot=1,min=200)
        filters = row["request_sections"][0]["filters"] = [white]
        row["items"] = [["space-science-pack",120]]
        step = unload(w,q)
        self.assertEqual(step.args["slot"],2)
        self.assertIsNone(check(w,step))
        filters.append(dict(name=pack,slot=2,min=100))
        row["items"].append([pack,100])
        ship["hub"]["contents"] = []
        step = unload(w,q)
        self.assertEqual(step.name,"clear_request")
        self.assertEqual(step.args["slot"],2)
        self.assertIsNone(check(w,step))
        filters.pop()
        self.assertIsNone(unload(w,q))
        self.assertEqual(filters,[white])
        self.assertEqual(home["receipt"],{pack:100})

    async def test_reuse_compatible_ship_preserves_verified_round(self):
        w = world("cross_arrival")
        ship,q = fleet(w)
        q["plan"] = await shuttle(w.done)
        q.update(completed=381000,leg=2,visits=[
            dict(from_tick=295920,tick=305400,stage="arrived",location="vulcanus",weight=319600),
            dict(from_tick=371040,tick=381000,stage="arrived",location="nauvis",weight=319600)])
        self.assertEqual(occupied(cargo("vulcanus")),27)
        self.assertEqual(occupied(cargo("vulcanus","return_silo")),32)
        n = ship["hub"]["empty_slots"]
        ship["hub"]["empty_slots"] = 1
        with self.assertRaises(ValueError):
            activate(w,q,"vulcanus")
        self.assertTrue(q["completed"])
        ship["hub"]["empty_slots"] = n
        activate(w,q,"vulcanus")
        self.assertNotIn("completed",q)
        self.assertTrue(met(w,{"facility":"roundtrip"}))
        self.assertFalse(aboard_ready(w,q,ship))
        self.assertEqual(q["mission"]["kit"][PAD],1)
        with self.assertRaises(ValueError):
            activate(w,q,"vulcanus")

    def test_automated_drop_preserves_manual_section(self):
        w = world("cross_arrival")
        ship,q = fleet(w)
        ship["hub"]["contents"].append([PAD,1])
        ready,step = land_pad(w,q,"nauvis")
        self.assertFalse(ready)
        self.assertEqual(step.name,"remote_view")
        self.assertIsNone(check(w,step))
        ship["speed"] = 1
        self.assertIsNotNone(check(w,step))
        ship["speed"] = 0
        w.me.update(surface=ship["surface"],remote_view=True,controller="remote")
        w.frames["view"]["surface"] = ship["surface"]
        d = q["parcel"]
        sec = dict(index=1,active=False,manual=True,filters=[])
        inv = dict(name="hub_main",slots=[[1,PAD,1]])
        w.frames["inv"]["opened"] = dict(unit=q["hub"],name="space-platform-hub",
                        requests_enabled=True,requests=[sec],inventories=[inv])
        enable = change(w,q,d,ship)
        self.assertIsNone(check(w,enable))
        sec["active"] = True
        self.assertTrue(observed(w,enable))
        step = change(w,q,d,ship)
        self.assertIsNone(check(w,step))
        step.args["item"] = "iron-plate"
        self.assertIsNotNone(check(w,step))
        sec["filters"] = [request(d)]
        self.assertIsNone(change(w,q,d,ship))
        ship["hub"]["contents"].pop()
        inv["slots"] = []
        _,clear = land_pad(w,q,"nauvis")
        self.assertEqual(clear.name,"clear_request")
        self.assertIsNone(check(w,clear))
        sec["filters"] = []
        self.assertTrue(observed(w,clear))
        _,restore = land_pad(w,q,"nauvis")
        self.assertFalse(restore.args["active"])
        self.assertIsNone(check(w,restore))
        sec["active"] = False
        _,close = land_pad(w,q,"nauvis")
        self.assertEqual(close.name,"close_gui")
        self.assertIsNone(check(w,close))

    def test_refuse_wrong_pod_and_changed_contents(self):
        w = world("cross_arrival")
        ship,q = fleet(w)
        d = q["parcel"] = dict(planet="nauvis",old_pods=[55],sent=10,cleared=11)
        pod = dict(unit=55,type="temporary-container",name=POD,pos=[1.5,2.5])
        w.view["entities"].append(pod)
        self.assertIsNone(pickup(w,q,d))
        pod["unit"] = 56
        view = pickup(w,q,d)
        self.assertIsNone(check(w,view))
        view.args["entity"] = 55
        self.assertIsNotNone(check(w,view))
        slots = [[1,PAD,1]]
        w.frames["inv"]["opened"] = dict(unit=56,name=POD,inventories=[dict(name="chest",slots=slots)])
        take = pickup(w,q,d)
        self.assertIsNone(check(w,take))
        slots.append([2,"iron-plate",1])
        self.assertIsNotNone(check(w,take))

    def test_shipment_requires_our_empty_pad_and_explicit_requests(self):
        w = world("landing")
        ship,q = fleet(w)
        ship.update(paused=True,schedule=None)
        row = w.at([42,8],PAD)
        p = w.registry.register("landing-nauvis","nauvis",0,"landing",[part(PAD,42,8)],outlet=[42,8])
        w.registry.installed(w.surface,row,p["id"],w.tick)
        q["parcel"] = dict(installed=200,unit=row["unit"])
        q["mission"] = dict(planet="nauvis",kit={PAD:1,"steel-chest":20})
        w.frames["inv"].update(main=dict(slots=[],free=80),opened=None)
        ship["hub"]["contents"] = [["steel-chest",20]]
        row["items"] = []
        step = unload(w,q)
        self.assertEqual(step.name,"set_request")
        self.assertIsNone(check(w,step))
        step.args["count"] = 21
        self.assertIsNotNone(check(w,step))
        row["request_sections"][0]["filters"] = [dict(name="steel-chest",slot=1,min=20)]
        depart = unload(w,q)
        self.assertFalse(depart.args["stopped"])
        self.assertIsNone(check(w,depart))
        ship["schedule"] = dict(records=[dict(station="vulcanus")])
        self.assertIsNotNone(check(w,depart))
        ship.update(paused=False,schedule=None)
        self.assertIsNone(unload(w,q))
        self.assertNotIn("received",q["mission"])
        row["items"] = [["steel-chest",20]]
        ship["hub"]["contents"] = []
        stop = unload(w,q)
        self.assertTrue(stop.args["stopped"])
        ship["paused"] = True
        clear = unload(w,q)
        self.assertEqual(clear.name,"clear_request")
        self.assertIsNone(check(w,clear))
        row["request_sections"][0]["filters"] = []
        self.assertTrue(observed(w,clear))
        self.assertEqual(unload(w,q).name,"take")
        row["items"] = []
        w.frames["inv"]["main"]["slots"] = [[1,"steel-chest",20]]
        self.assertIsNone(unload(w,q))
        self.assertEqual(q["mission"]["receipt"],{"steel-chest":20})
