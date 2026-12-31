"""Offline tests for input limits, blueprint preflight and the test stand."""
import copy
import json
import unittest
from unittest.mock import patch

import fb
import ingame_test
import integrity
import meter
import plan
import web
from export_examples import unpack
from supply_test import Deliveries, accrue, stability


class InputTests(unittest.TestCase):
    def test_chinese_and_budget(self):
        r = web.preview(dict(item="农业瓶", planet="gleba", per_min="60",
                             supply="玉玛果：100，果冻果:50,水:1600"))
        self.assertEqual(r["requested_per_min"], 60)
        self.assertEqual(r["per_min"], 51.559)
        self.assertEqual(set(r["constrained_inputs"]), {"yumako"})
        for name, q in r["input_budget"].items():
            self.assertEqual(q["reserve_pct"], 0 if name == "water" else 15)
            self.assertLessEqual(q["recommended"], q["limit"])
            self.assertGreaterEqual(q["spare"], 0)
        self.assertTrue(r["metered_output"])
        self.assertTrue(r["validation"]["ok"])

    def test_override_and_no_default_outside_gleba(self):
        for reserve, rate in [(None, 50), (0, 50), ("25", 40)]:
            p = fb.call("plan", item="铁齿轮", per_min=100, supply="铁板:100", reserve_pct=reserve)
            self.assertEqual(p["per_min"], rate)
            self.assertEqual(p["input_budget"]["iron-plate"]["recommended"], 100)

    def test_small_line_uses_measured_feed(self):
        q = dict(item="农业瓶", planet="gleba", per_min=10)
        caps = {"yumako": 28, "jellynut": 11, "water": 320}
        p = plan.plan(**q, supply=caps)
        self.assertEqual(p["per_min"], 10)
        self.assertEqual({k: v["recommended"] for k, v in p["input_budget"].items()}, caps)
        for requested in (10, 20, 60):
            r = plan.plan("农业瓶", requested, planet="gleba", supply={"yumako": 20})
            self.assertEqual(r["per_min"], 7.142)
            self.assertLessEqual(r["input_budget"]["yumako"]["recommended"], 20)
        self.assertEqual(plan.plan(**q, supply={"yumako": 20}, reserve_pct=0)["per_min"], 10)

    def test_limits_rejected(self):
        for text in ("铁板", "铁板:-1", "铁板:2,铁板:4", "铁板:1,iron-plate:2", "铁板:nan",
                     "铁板:inf", "not-a-real-ingredient:1"):
            with self.subTest(text=text), self.assertRaises(ValueError):
                fb.call("plan", item="铁齿轮", per_min=20, supply=text)
        for kwargs in (dict(per_min=0), dict(per_min=float("nan")), dict(reserve_pct=-1), dict(reserve_pct=101)):
            with self.assertRaises(ValueError):
                plan.plan("iron-gear-wheel", **kwargs)

    def test_empty_preflight_never_touches_world(self):
        for q in [dict(item="铁齿轮", supply="铁板:0"), dict(item="calcite", planet="vulcanus"),
                  dict(item="not-an-existing-product")]:
            r = web.preview(q)
            self.assertFalse(r["validation"]["ok"])
            self.assertEqual(r["entities"], [])
            with patch.object(ingame_test, "sc") as sc, patch.object(ingame_test, "use_surface") as use:
                with self.assertRaises(ValueError):
                    web.do_build(q)
                with self.assertRaises(ValueError):
                    ingame_test.build(web.prepare(q))
                sc.assert_not_called()
                use.assert_not_called()


class LayoutTests(unittest.TestCase):
    def test_mirrored_meter(self):
        d = fb.design("农业瓶", 60, planet="gleba", origin=(11, 22), flow="east", side="north")
        bp = unpack(d["blueprint"])["blueprint"]
        self.assertTrue(d["validation"]["ok"])
        meter_parts = {e["meter"]: e for e in d["place"] if "meter" in e}
        self.assertEqual(set(meter_parts), {"arm", "earn", "balance", "spent"})
        self.assertEqual(meter_parts["earn"]["arithmetic"]["first_constant"], 60000)
        self.assertEqual(meter_parts["spent"]["arithmetic"]["second_constant"], -meter.COST)
        self.assertEqual(meter_parts["arm"]["override_stack_size"], 3)
        ids = {}
        for e in bp["entities"]:
            ctrl = e.get("control_behavior", {})
            if e["name"].endswith("inserter") and ctrl.get("circuit_read_hand_contents"):
                ids["arm"] = e["entity_number"]
                self.assertEqual(ctrl["circuit_condition"]["first_signal"], meter.CREDIT)
            if e["name"] == "arithmetic-combinator":
                op = ctrl["arithmetic_conditions"]["operation"]
                ids[{"+": "earn", "*": "spent", "%": "balance"}[op]] = e["entity_number"]
        for a, i, b, j in meter.WIRES:
            self.assertIn([ids[a], i, ids[b], j], bp["wires"])

    def test_capacity_uses_final_belt(self):
        fast = plan.plan("农业瓶", 60, planet="gleba")
        slow = plan.plan("农业瓶", 60, planet="gleba", belt="transport-belt")
        self.assertEqual(fast["capacity_warnings"], [])
        self.assertTrue(any("nutrients" in n for n in slow["capacity_warnings"]))

    def test_tech_gate(self):
        r = web.preview(dict(item="农业瓶", planet="gleba", per_min=40, researched="min,logistics"))
        self.assertTrue(r["validation"]["ok"])
        self.assertEqual(r["count"]["biochamber"], sum(s["machines"] for s in r["stages"] if s["machine"] == "biochamber"))
        self.assertFalse(r["metered_output"])
        self.assertTrue(any("算术运算器" in n for n in r["notes"]))

    def test_cuts_and_blackouts(self):
        d = fb.design("iron-gear-wheel", 20)
        self.assertTrue(d["validation"]["ok"])
        def errors(keep):
            broken = dict(d, place=[e for e in d["place"] if keep(e)])
            issues = integrity.check(broken, d["plan"])["issues"]
            return {i["code"] for i in issues if "tile" in i}
        self.assertIn("power", errors(lambda e: e["item"] not in integrity.REACH))
        self.assertTrue({"unfed", "stranded"} <= errors(lambda e: (e["x"], e["y"]) != (-0.5, 0.5)))
        broken = copy.deepcopy(d)
        broken["ports"][0]["kind"] = "connect"
        issues = integrity.check(broken, d["plan"])["issues"]
        self.assertTrue({"input", "open_port"} <= {q["code"] for q in issues})

    def test_retry_and_underground(self):
        d = fb.design("chemical-science-pack", 20)
        self.assertTrue(d["validation"]["ok"])
        self.assertTrue(any("加宽" in n for n in d["notes"]))
        d["place"].remove(next(e for e in d["place"] if e.get("type") == "output"))
        issues = integrity.check(d, d["plan"])["issues"]
        self.assertIn("underground", {q["code"] for q in issues})

    def test_missing_stage(self):
        d = fb.design("iron-gear-wheel", 20)
        d["place"] = [e for e in d["place"] if not e.get("recipe")]
        self.assertIn("stage", {q["code"] for q in integrity.check(d, d["plan"])["issues"]})
        furnace = fb.design("iron-plate", 20)
        self.assertTrue(furnace["validation"]["ok"])

    def test_split_power_network(self):
        import layout
        b = layout.Build()
        i, j = (b.add("small-electric-pole", x, 0) for x in (1, 7))
        integrity.check_wires(b)
        self.assertTrue(b.notes)
        b.notes.clear()
        b.wires.append((i, j))
        integrity.check_wires(b)
        self.assertFalse(b.notes)

    def test_power_repair(self):
        d = fb.design("electromagnetic-science-pack", 20, planet="fulgora")
        self.assertTrue(d["validation"]["ok"])
        # A different choice of production machine can change the pole grid.
        # Test repair directly on a guaranteed gap as well as the whole line.
        import layout
        b = layout.Build()
        b.add("small-electric-pole", 0, 0)
        b.add("lightning-rod", 8, 0)
        integrity.repair_power(b)
        integrity.check_wires(b)
        self.assertTrue(any("补设" in n for n in b.notes))
        self.assertEqual(len(b.wires), 1)
        self.assertFalse(any("电网检查失败" in n for n in b.notes))

    def test_dry_stages_join_fruit_line(self):
        d = fb.design("biochamber", 20, planet="gleba")
        self.assertTrue(d["validation"]["ok"])
        self.assertFalse(any(q["kind"] == "connect" for q in d["ports"]))
        self.assertEqual({"yumako", "jellynut", "stone", "water"},
                         {q["item"] for q in d["ports"] if q["kind"] == "input"})
        self.assertEqual(set(d["plan"]["ore_lines"]), {"iron-ore", "copper-ore"})
        self.assertTrue({"iron-bacteria-cultivation", "copper-bacteria-cultivation"}
                        <= {e.get("recipe") for e in d["place"]})
        self.assertTrue({"electronic-circuit", "landfill"} <= {e.get("recipe") for e in d["place"]})


class StandTests(unittest.TestCase):
    def test_platform_feeders_share_limit(self):
        name = "metallic-asteroid-chunk"
        c = ingame_test.prepare("space-science-pack", 20, opts=dict(planet="space-platform", supply={name: 5}))
        with patch.object(ingame_test, "sc") as sc, patch("builtins.print"):
            ingame_test.build_space(c)
        self.assertEqual(set(c["metered"]), {name})
        self.assertEqual(len(c["metered"][name]["positions"]), 2)
        batches = [call.args[0] for call in sc.call_args_list if "r[1]=='asteroid-collector'" in call.args[0]]
        self.assertTrue(batches)
        self.assertTrue(all("if not limited[r[6][1]]" in text for text in batches))

    def test_shared_limit_and_no_backlog(self):
        self.assertEqual(accrue(15, 60, 0), (0, 0.25))
        self.assertEqual(accrue(15, 60, 0, True), (0.25, 0))
        d = Deliveries(dict(metered={"yumako": dict(fluid=False, positions=[[0, 1], [0, 2]])},
                            pl=dict(supply_limits={"yumako": 15})), 0)
        requests = []
        def send(lua):
            item, ports, n, offset, fluid, cap = json.loads(lua.split("[==[")[1].split("]==]")[0])[0]
            requests.append((n, offset))
            return json.dumps([[item, n if len(requests) > 1 else 0, 1]])
        for tick in range(60, 481, 60):
            d.step(tick, send)
        self.assertEqual(requests, [(1, 0), (1, 1)])
        self.assertEqual(d.report(8)["yumako"]["sent"], 1)

    def test_receipt_windows(self):
        def check(counts):
            return stability([(i*3600, n) for i, n in enumerate(counts)], 40)["status"]
        self.assertEqual(check([100, 140]), "insufficient")
        self.assertEqual(check([100, 139, 181]), "stable")
        self.assertEqual(check([100, 100, 180]), "variable")
        self.assertEqual(check([100, 120, 120]), "low")
        self.assertEqual(check([100, 160, 220]), "high")
        self.assertEqual(check([100, 99, 180]), "inventory_decreased")
