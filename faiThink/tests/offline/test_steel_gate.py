"""Two-cell settings overlays must never authorize a general blueprint paste."""
from unittest import TestCase
from unittest.mock import patch

from faiThink.core.registry import position
from faiThink.exec.executor import observed
from faiThink.planners.orbit import decode
from faiThink.skills import steel_gate as gate
from faiThink.skills.base import part, direction
from faiThink.social.ownership import check
from faiThink.tests.offline.test_long_run import board, build


class SteelGate(TestCase):
    def setUp(self):
        w = self.w = board()
        w.mem["goal"] = "auto"
        w.frames["research"]["researched"] = ["circuit-network"]
        w.me["pos"] = [2, 21]
        self.p = build(w, gate.PID, [part("fast-inserter", -.5, 21.5, "east"),
                      part("transport-belt", -1.5, 21.5, "west", material=gate.STEEL)], transport="belt")
        self.pair = []
        for n, r in enumerate(self.p["parts"], 101):
            e = dict(unit=n, pos=position(r), name=r["item"], dir=direction(r["direction"]),
                     wires_checked=True, use_filters=False)
            w.registry.installed(w.surface, e, gate.PID, w.tick)
            w.by_pos[tuple(e["pos"])] = [e]
            self.pair.append(e)
        self.enterContext(patch.object(w, "fresh", return_value=True))

    def load(self):
        w = self.w
        step = gate.propose(w)
        self.assertEqual(step.name, "import_blueprint")
        self.assertIsNone(check(w, step))
        gate.dispatched(w, step)
        w.frames["inv"]["cursor_bp"] = dict(label=step.expect["label"], entity_count=2)
        self.assertTrue(observed(w, step))
        return decode(step.args["string"])

    def test_faibuild_overlay_needs_two_wires_and_the_actual_entire_belt_condition(self):
        w = self.w
        bp = self.load()
        self.assertEqual(len(bp["entities"]), 2)
        self.assertEqual(len(bp["wires"]), 1)
        self.assertEqual(bp["entities"][0]["control_behavior"]["circuit_contents_read_mode"], 2)
        self.assertEqual(bp["entities"][1]["control_behavior"]["circuit_condition"]["constant"], gate.LIMIT)
        step = gate.propose(w)
        self.assertEqual(step.args, dict(x=-1, y=21, mode="normal", direction="north"))
        self.assertIsNone(check(w, step))
        step.args["mode"] = "force"
        self.assertTrue(check(w, step))
        step.args["mode"] = "normal"
        gate.dispatched(w, step)
        self.assertFalse(observed(w, step))
        self.assertEqual(gate.propose(w).name, "stow_hand")
        arm, belt = self.pair
        arm["circuit"] = dict(enable_disable=True, condition=dict(first=["item", gate.STEEL],
                              cmp="<", constant=gate.LIMIT))
        belt["circuit"] = dict(read_contents=True, read_contents_mode=2)
        arm["circuit_wires"] = {"red": dict(wires=[dict(unit=102)])}
        self.assertFalse(observed(w, step))
        belt["circuit_wires"] = {"red": dict(wires=[dict(unit=101)])}
        self.assertTrue(observed(w, step))
        belt["circuit"]["read_contents_mode"] = 1
        self.assertFalse(observed(w, step))
        self.assertIsNone(check(w, gate.propose(w)))
        del w.frames["inv"]["cursor_bp"]
        self.assertIsNone(gate.propose(w))

    def test_three_foundation_arms_must_read_only_the_downstream_steel_tile(self):
        w=self.w
        self.p.update(steel_gate=dict(verified=[101,102]))
        arms=build(w,gate.HULL,[part("fast-inserter",9.5,y+.5,"east") for y in (37,36,38)],
                   transport="belt")
        bus=build(w,gate.FEED,[part("transport-belt",10.5,y+.5,"south",material=gate.STEEL)
                              for y in range(36,40)],transport="belt")
        rows=[]
        for p in (arms,bus):
            for r in p["parts"]:
                e=dict(unit=301+len(rows),pos=position(r),name=r["item"],dir=direction(r["direction"]),
                       wires_checked=True,use_filters=False)
                w.registry.installed(w.surface,e,p["id"],w.tick)
                w.by_pos[tuple(e["pos"])]=[e]
                rows.append(e)
        step=gate.propose(w)
        self.assertEqual(step.name,"import_blueprint")
        self.assertEqual(step.expect["units"],[301,302,303,307])
        self.assertIsNone(check(w,step))
        bp=decode(step.args["string"])
        self.assertEqual(len(bp["entities"]),4)
        self.assertEqual(len(bp["wires"]),3)
        self.assertEqual(bp["entities"][0]["control_behavior"]["circuit_contents_read_mode"],1)
        for e in bp["entities"][1:]:
            c=e["control_behavior"]["circuit_condition"]
            self.assertEqual((c["comparator"],c["constant"]),(">",0))
        gate.dispatched(w,step)
        w.frames["inv"]["cursor_bp"]=dict(label=step.expect["label"],entity_count=4)
        # Any outside wiring, even on only one arm, invalidates the whole operation.
        with patch.dict(rows[1],circuit_wires={"green":{}}):
            self.assertEqual(gate.propose(w).name,"stow_hand")
        paste=gate.propose(w)
        self.assertEqual(paste.name,"place_blueprint")
        self.assertIsNone(check(w,paste))
        gate.dispatched(w,paste)
        for arm in rows[:3]:
            arm["circuit"]=dict(enable_disable=True,condition=dict(first=["item",gate.STEEL],cmp=">",constant=0))
            arm["circuit_wires"]={"red":dict(wires=[dict(unit=307)])}
        rows[-1]["circuit"]=dict(read_contents=True,read_contents_mode=1)
        wires=[dict(unit=i) for i in (301,302)]
        rows[-1]["circuit_wires"]={"red":dict(wires=wires)}
        self.assertFalse(observed(w,paste))
        wires.append(dict(unit=303))
        self.assertTrue(observed(w,paste))
        bus["parts"][2]["direction"]="west"
        self.assertFalse(observed(w,paste))

    def test_wait_one_scan_after_arrival_but_do_not_ignore_nearby_enemies(self):
        from unittest.mock import Mock
        from faiThink.plan.scheduler import Job,Scheduler
        from faiThink.skills.base import walk
        w=self.w
        w.me["health"]=250
        w.mem.update(active_job=dict(name="steel-gate"),under_attack=w.tick-400)
        w.local["attacks"]=[dict(tick=w.tick-400,pos=[110,25])]
        sched=Scheduler(w,Mock())
        w.me["t"]=w.tick-1
        w.view["t"]=w.tick-75
        sched.completed(walk(w,[2,22],"检查",project=gate.HULL))
        job=Job("launch-repair",728,None)
        far=walk(w,[10,-50],"维修",project="other")
        self.assertTrue(sched.reading_site(job,far))
        self.assertFalse(sched.reading_site(job,walk(w,[3,24],"local",project="other")))
        w.view["enemies"]=[["medium-biter","unit",8,20]]
        self.assertFalse(sched.reading_site(job,far))
        w.view["enemies"]=[]
        w.view["t"]=w.me["t"]
        self.assertFalse(sched.reading_site(job,far))
        w.status["mirror_tick"]=w.tick-w.cfg["reflex"]["lag_caution_ticks"]
        self.assertTrue(sched.reading_site(job,far))
        self.assertTrue(sched.local_alarm())
        w.local["attacks"][0]["pos"]=[10,30]
        self.assertFalse(sched.reading_site(job,far))
        w.local["attacks"][0]["pos"]=[110,25]
        w.status["server_tick"]=w.tick+150
        w.status["mirror_tick"]+=150
        self.assertFalse(sched.reading_site(job,far))

    def test_urgent_pickup_has_one_scan_at_a_waypoint_only_for_lower_priority_trips(self):
        from unittest.mock import Mock
        from faiThink.plan.scheduler import Scheduler, Job
        from faiThink.skills.base import walk
        w=self.w
        w.me.update(health=250,t=w.tick-1)
        w.mem["active_job"]=dict(name="rail-network",priority=729)
        w.status["mirror_tick"]=w.tick-w.cfg["reflex"]["lag_caution_ticks"]
        s=Scheduler(w,Mock())
        trip=walk(w,[2,22],"领取发动机",project="train")
        trip.expect.update(pickup_item="engine-unit",destination=[52,84])
        s.completed(trip)
        far=walk(w,[10,-50],"补给",project="other")
        self.assertTrue(s.reading_site(Job("ammunition",723,None),far))
        self.assertFalse(s.reading_site(Job("launch-window",729,None),far))
        w.status["mirror_tick"]=w.tick-5
        self.assertFalse(s.reading_site(Job("ammunition",723,None),far))

    def test_preserve_existing_cursor_filters_unknowns_and_replacements(self):
        w = self.w
        e = self.pair[0]
        for k, value in (("use_filters", True), ("wires_checked", False), ("unit", 700),
                         ("dir", 0), ("circuit_wires", {"red": {}}), ("deconstruct", True)):
            with patch.dict(e, {k: value}):
                self.assertIsNone(gate.propose(w))
        with patch.dict(w.frames["inv"], cursor_bp={"label": "keep"}):
            self.assertIsNone(gate.propose(w))
        with patch.dict(w.mem, shared=True):
            self.assertIsNone(gate.propose(w))
        self.load()
        step = gate.propose(w)
        e["unit"] += 1000
        self.assertTrue(check(w, step))
        self.assertEqual(gate.propose(w).name, "stow_hand")
