import json
import unittest

from faiBrain import notebook
from faiBrain.inspect_tools import know
from faiBrain.model import BadFormat, tokens
from faiBrain.prompt import messages
from faiThink.config import settings
from faiThink.core.blackboard import World


class NotebookTests(unittest.TestCase):
    def setUp(self):
        self.state = dict(task="测试", history=[dict(step=1)], plan=[dict(goal="核验")])
        self.wm = World(settings())
        self.wm.frames = dict(self=dict(t=10, surface="nauvis"), research=dict(t=10, researched=[]),
                              view=dict(t=10, surface="nauvis", entities=[]))

    def test_time_stale_notes_and_single_deletion(self):
        s = self.state
        for text in ("steam-power 条件", "第二条", "第三条", "第四条", "第五条"):
            notebook.note(s, dict(text=text), 1)
        with self.assertRaises(BadFormat):
            notebook.note(s, dict(text="第六条"), 2)
        notebook.note(s, dict(delete=3), 3)
        notebook.note(s, dict(text="关联", techs=["steam-power"]), 4)
        self.assertEqual([n["id"] for n in s["notes"]], [1, 2, 4, 5, 6])
        self.wm.frames["research"]["researched"] = ["steam-power"]
        self.wm.me["t"] = 3601
        notebook.observe(self.wm, s)
        self.assertIn("写于 1.0 分钟前，之后发生了steam-power 已解锁", s["notes"][0]["update"])
        self.assertIn("update", s["notes"][-1])
        self.assertNotIn("update", s["notes"][1])
        self.wm.frames["research"] = {}
        notebook.observe(self.wm, s)
        prefix = messages(s, {}, "")
        self.assertNotIn("plan", prefix[1]["content"])
        self.assertEqual(json.loads(prefix[2]["content"]), s["history"][0])
        tail = json.loads(prefix[-1]["content"])
        self.assertEqual(tail["plan"], s["plan"])
        self.assertIn("steam-power 已解锁 ≤t10", tail["已办到"])
        self.assertNotIn("changes", tail["notes"][0])

    def test_only_owned_latest_machine_status_and_output(self):
        s, wm = self.state, self.wm
        row = dict(name="stone-furnace", pos=[1, 2], unit=123, status="working",
                   output=[["iron-plate", 5]], products_finished=8)
        wm.registry.installed(wm.surface, row, "brain", 10)
        wm.view["entities"] = [row, dict(row, unit=124, pos=[2, 3])]
        s.update(taken={"123": {"iron-plate": 3}})
        notebook.observe(wm, s)
        self.assertIn("stone-furnace#123@[1,2] working 累产8次 ≥iron-plate×8", s["已办到"])
        self.assertNotIn("#124", s["已办到"])
        notebook.note(s, dict(text="#123 工作中"), 10)
        wm.me["t"] = wm.view["t"] = 20
        row.update(status="no_fuel")
        notebook.observe(wm, s)
        self.assertIn("no_fuel", s["notes"][0]["update"])
        wm.view["entities"] = []
        notebook.observe(wm, s)
        self.assertIn("no_fuel", s["已办到"])
        wm.registry.owned.clear()
        wm.me["t"] = 30
        notebook.observe(wm, s)
        self.assertIn("已移除", s["notes"][0]["update"])
        self.assertNotIn("#123", s["已办到"])

    def test_caps_and_distinct_rate_keys(self):
        s = self.state
        for n in range(1, 25):
            params = dict(item="lab", per_min=n)
            notebook.remember(s, params, know(**params))
        self.assertEqual(len(s["references"]), 24)
        self.assertIn("24/分", s["已查到"])
        self.assertIn("copper-plate", s["已查到"])
        self.assertLessEqual(tokens(s["已查到"]), 300)
        notebook.unlocks(s, [f"technology-{i}" for i in range(100)], 10)
        notebook.observe(self.wm, s)
        self.assertLessEqual(tokens(s["已办到"]), 300)
