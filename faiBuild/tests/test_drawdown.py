"""Do not credit a spike created by spending existing upstream materials."""
import unittest
import json
from pathlib import Path
import throughput
import projects

class Drawdown(unittest.TestCase):
    def rows(self):
        return [dict(tick=i*3600,stock=0,removed=i*50,supplied={"iron-plate":100+80*i},buffers={"iron-plate":60-20*i})for i in range(3)]

    def measure(self,rows,**kw):
        return throughput.design("iron-gear-wheel",rows,per_min=50,exclusive=True,
                                 inputs_per_batch={"iron-plate":kw.pop("rate",2)},**kw)

    def test_stock_burst(self):
        q=self.measure(self.rows())
        self.assertEqual((q["observed_per_min"],q["credited_per_min"],q["target_met"]),(50,40,False))
        self.assertEqual(q["input_balance"]["materials"][0]["minutes_at_drain"],1)
        self.assertIn("stock_credit",{v["code"]for v in q['validation']['issues']})

    def test_counter_reset(self):
        rows=self.rows()
        rows[2]["supplied"]["iron-plate"]=140
        with self.assertRaisesRegex(ValueError,"回退"):self.measure(rows)
        rows[2].pop("buffers")
        rows[2]['supplied']={"iron-plate":200}
        with self.assertRaisesRegex(ValueError,"逐项"):self.measure(rows)
        rows[1]['buffers']["iron-plate"]=150
        with self.assertRaisesRegex(ValueError,"超过"):self.measure(rows)

    def test_supply_lost(self):
        rows=self.rows()
        for v in rows:v.pop("buffers")
        rows[-1]["supplied"]["iron-plate"]=180
        q=self.measure(rows,rate=20,batch_size=10)
        self.assertEqual(q["credited_per_min"],0)
        self.assertEqual(q["input_balance"]["materials"][0]["recent_per_min"],0)

    def test_after_settle(self):
        rows=self.rows()
        rows[0]["supplied"]["iron-plate"]=180
        rows.append(dict(tick=10800,stock=0,removed=150,supplied={"iron-plate":340},buffers={"iron-plate":0}))
        q=self.measure(rows,rate="2",settle_seconds=60)
        self.assertEqual(q["credited_per_min"],40)
        with self.assertRaises(ValueError):self.measure(rows,rate=0)
        with self.assertRaisesRegex(ValueError,"inputs_per_batch"):throughput.design("iron-gear-wheel",rows)

    def test_full_destination_does_not_prove_shortage(self):
        seq=[dict(tick=k*3600,received=20*k,supplied={"iron-plate":k,"copper-plate":k*2},
                  buffers={"iron-plate":50,"copper-plate":0})for k in range(5)]
        cfg=dict(item="electronic-circuit",samples=seq,inputs_per_batch={"iron-plate":1,"copper-plate":1.5},
                 buffer_capacity={"iron-plate":50,"copper-plate":50},exclusive=True)
        r=throughput.design(**cfg)
        self.assertEqual(r["input_balance"]["limiting_item"],"copper-plate")
        self.assertEqual(r["input_balance"]["lowest_meter"],"iron-plate")
        self.assertEqual(r["credited_per_min"],1)
        seq[0]["buffers"]["iron-plate"]=51
        with self.assertRaisesRegex(ValueError,"容量"):throughput.design(**cfg)

    def test_real_snapshot(self):
        req=json.loads((Path(__file__).parents[1]/"data"/"material_samples.json").read_text(encoding="utf8"))
        q=projects.plan(dict(kind="measure",**req))
        self.assertLessEqual(q["credited_per_min"],q["input_balance"]["supports_per_min"]+1e-5)
        self.assertGreater(q["observed_per_min"],q["credited_per_min"])
        self.assertGreater(q["batches"]["complete"],20)
        self.assertLess(q["credited_per_min"],305)
        self.assertGreater(q["credited_per_min"],265)
