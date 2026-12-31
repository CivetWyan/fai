import unittest
from faiThink.skills.science import GREEN, RED, buffer_green, production_needed
from faiThink.skills.vulcanus import batch
from faiThink.tests.offline.helpers import world


class Buffers(unittest.TestCase):
    def test_green_can_consolidate_first_shortfall_without_ten_minutes_of_starvation(self):
        w=world("sorted_scrap")
        inlet,store=[e for e in w.view["entities"] if e["name"]=="steel-chest"][:2]
        for row in (inlet,store):
            row["items"]=[]
            w.registry.installed(w.surface,row,"green",w.tick)
        p=dict(surface=w.surface,product=GREEN,status="commissioning",id="green",
               inputs=[dict(pos=inlet["pos"],item="inserter",per_min=32)],started=w.tick-500)
        mall={"bins":{"inserter":{"pos":store["pos"]}}}
        w.registry.projects["green"]=p
        starter=dict(id="red",product=RED)
        self.assertTrue(production_needed(w,starter))
        buffer_green(w,p,mall)
        self.assertNotIn("staging",p)
        primary=w.registry.projects["red-main"]=dict(surface=w.surface,product=RED,target=32,
                                                     status="commissioning",started=w.tick)
        self.assertFalse(production_needed(w,starter))
        buffer_green(w,p,mall)
        self.assertEqual(p["staging"]["goal"],544)
        primary["status"]="degraded"
        self.assertTrue(production_needed(w,starter))
        primary.update(status="running",target=30)
        self.assertTrue(production_needed(w,starter))
        w.mem["finished"].append("M2.3")
        self.assertFalse(production_needed(w,starter))

    def test_installed_planet_line_is_sampled_between_supplies(self):
        w=world("sorted_scrap")
        e=next(r for r in w.view["entities"] if r["name"]=="steel-chest")
        w.registry.installed(w.surface,e,"island",w.tick)
        t=w.view["t"]
        p=dict(id="island",surface=w.surface,owner="self",status="installed",target=10,
               product="electromagnetic-science-pack",outlet=e["pos"],started=t-45000,
               meter_unit=e["unit"],baseline=[t-18000,3])
        w.registry.projects["island"]=p
        e["items"]=[[p["product"],63]]
        for state in ("building","degraded"):
            p["status"]=state
            w.registry.measure_visible(w)
            self.assertNotIn("windows",p)
        p["status"]="installed"
        w.registry.measure_visible(w)
        w.registry.measure_visible(w)
        self.assertEqual(len(p["windows"]),1)
        self.assertEqual(p["windows"][0]["per_min"],12)
        self.assertEqual(p["status"],"commissioning")

    def test_fulfilled_pickup_wont_divert_trip_to_ingredients(self):
        w=world("storm")
        p=dict(surface=w.surface,status="running",outlet=[905,9],inputs=[],withdrawn=600,product="holmium-plate",id="shop")
        self.assertEqual(batch(w,p,600),(True,None))
        complete,action=batch(w,p,601)
        self.assertFalse(complete)
        self.assertEqual(action.name,"walk_to")

    def test_green_low_windows_need_full_load_before_next_delivery(self):
        w=world("sorted_scrap")
        boxes=[e for e in w.view["entities"] if e["name"]=="steel-chest"]
        inlet,store=boxes[:2]
        for r in (inlet,store):
            r["items"]=[]
            w.registry.installed(w.surface,r,"green",w.tick)
        w.registry.refresh(w)
        p=dict(surface=w.surface,product=GREEN,status="commissioning",id="green",outlet=store["pos"],
               inputs=[dict(pos=inlet["pos"],item="inserter",per_min=32)],started=w.tick-70000,
               windows=[dict(per_min=17),dict(per_min=25)])
        w.registry.projects["green"]=p
        mall={"bins":{"inserter":{"pos":store["pos"]}}}
        self.assertIsNone(buffer_green(w,p,mall))
        self.assertEqual(p["staging"]["goal"],544)
        store["items"]=[["inserter",120]]
        request=buffer_green(w,p,mall)
        self.assertEqual((request.name,request.args["count"]),("take",120))
        inlet["items"]=[["inserter",544]]
        self.assertIsNone(buffer_green(w,p,mall))
        self.assertNotIn("staging",p)
        store["items"]=[[GREEN,800]]
        self.assertTrue(production_needed(w,p))
        w.mem["finished"].append("M2.3")
        self.assertFalse(production_needed(w,p))
        store["items"]=[[GREEN,599]]
        self.assertTrue(production_needed(w,p))
