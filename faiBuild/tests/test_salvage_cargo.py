"""Conservative stock calculations over random recycler returns and discrete launches."""
import unittest
from pathlib import Path
import sys
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import cargo
import industry as I
import projects
import project_web
import salvage
import throughput
import yard


class Salvage(unittest.TestCase):
    def test_flow(self):
        for rpm,f in zip((150,300,450,600),I.DIR):
            q=projects.plan(kind="salvage",per_min=rpm,flow=f,origin=[121,-221])
            self.assertTrue(q['validation']['ok'])
            d=q["design"]
            self.assertEqual(sum(e["item"]=="recycler"for e in d["place"]),24+rpm//150)
            self.assertEqual(len(q["buffer_positions"]),12)
            self.assertEqual([p['item']for p in d['ports']],['scrap'])
            ids={(e["item"],e["x"],e["y"])for e in d["place"]}
            for r in q['streams']:
                self.assertIn((q["storage"],*r['chest']),ids)
                self.assertEqual(len(r['recyclers']),2)
                for v in r['recyclers']:self.assertIn(('recycler',*v),ids)
                self.assertLessEqual(r['pair_usage'],.9)
            bp=yard.decode(d["blueprint"])
            self.assertEqual(sum(1 for e in bp["entities"] if e.get("control_behavior",{}).get("circuit_enabled")),12)

    def test_budget(self):
        self.assertEqual(salvage.capacity('steel-plate'),28.125)
        q=projects.plan(kind="salvage",per_min=2400,stock={"ice":503})
        self.assertEqual(q["stock_per_block"]["ice"],126)
        self.assertEqual(q["copies"],4)
        self.assertEqual(q["total_materials"]["recycler"],4*28)
        q=projects.plan(kind="salvage",per_min=600,productivity_pct=50)
        self.assertEqual(q["copies"],2)
        self.assertLess(max(r["pair_usage"]for r in q["streams"]),.9)
        self.assertIn("logistics",q["requires"])
        self.assertEqual(next(x for x in q["streams"]if x["item"]=="ice")["mean_per_min"],45)

    def test_invalid(self):
        for cfg in (dict(stock={"water":20}),dict(stock={"ice":999999}),dict(planet="gleba"),
                    dict(researched=[]),dict(area={"rows":["."*8]*8}),dict(logistics="no")):
            q=projects.call(dict(kind="salvage",**cfg))
            self.assertEqual(q["status"],"blocked")
            self.assertFalse(q.get('design',{}).get("blueprint"))


class Receive(unittest.TestCase):
    def test_storage(self):
        for n,fits in ((59,5),(79,7),(99,8)):
            q=cargo.pack({"iron-plate":8000},hub=dict(slots=n,empty_slots=n,contents=[]))
            self.assertEqual(q["launches"],8)
            a=q["receiving"]
            self.assertEqual(a["complete_loads"],fits)
            self.assertEqual(q["validation"]["ok"],fits==8)
            self.assertEqual(a['additional_bays'],(99-n)//20)
            if fits<8:self.assertEqual(a["first_blocked"]["launch"],fits+1)

    def test_separate_quality(self):
        inv=dict(slots=59,empty_slots=0,contents=[['iron-plate',5850]])
        self.assertTrue(cargo.pack({"iron-plate":50},hub=inv)['validation']['ok'])
        new=cargo.pack([dict(item='iron-plate',count=10,quality="rare")],hub=inv)
        self.assertFalse(new["validation"]["ok"])
        inv["contents"].append(['...',1])
        self.assertFalse(cargo.pack({"iron-plate":1},hub=inv)['validation']['ok'])
        inv.pop("empty_slots")
        with self.assertRaises(ValueError):cargo.pack({"iron-plate":1},hub=inv)

    def test_rocket(self):
        q=projects.plan(kind="rocket",payload={"iron-plate":8000},hub=dict(slots=59,empty_slots=54))
        self.assertEqual(q['status'],'blocked')
        self.assertEqual(q["payload"]["receiving"]["complete_loads"],5)
        q=projects.plan(kind="rocket",per_min={"iron-plate":100},period_min=5,hub=dict(slots=59,empty_slots=6),spare_slots=2)
        self.assertEqual(q["payload"]["receiving"]["shortage"],1)
        self.assertEqual(q["status"],"blocked")
        with self.assertRaises(ValueError):cargo.pack({},hub=dict(slots=59,empty_slots=59,contents=[["ice",1]]))

    def test_flight(self):
        q=projects.plan(kind="flight",mission="cargo",payload={"ice":100},hub=dict(slots=59,empty_slots=0))
        self.assertFalse(q["validation"]["ok"])
        self.assertGreater(q["payload"]["receiving"]["shortage"],0)
        self.assertNotIn("blueprint",q)

    def test_cadence(self):
        samples=[dict(tick=60*i,received=i//125)for i in range(601)]
        q=throughput.design('fusion-reactor',samples,planet='aquilo',per_min=.48,exclusive=True)
        self.assertEqual(q['cadence']['events'],4)
        self.assertEqual(q['cadence']['per_min'],.48)
        self.assertTrue(q['cadence']['lower_per_min']<.48<q['cadence']['upper_per_min'])
        self.assertEqual(q['credited_per_min'],.4)
        self.assertFalse(q["target_met"])
        self.assertIsNone(throughput.cadence([(i*10,i)for i in range(10)]))


if __name__=='__main__':unittest.main()
