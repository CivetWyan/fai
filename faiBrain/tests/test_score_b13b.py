import json
import tempfile
import unittest
import zipfile
from pathlib import Path

from faiBrain.evals.score_b13b import score
from faiBrain.evals.take_fuel import install


class TestB13bScore(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.log = self.root / "hpd.log"
        self.log.write_text("[0] event connecting {}\n[1] event ingame {}\n")
        self.decisions = [
            dict(kind="brain_usage", estimated_yuan=0.02),
            dict(kind="brain_decision", result=dict(status="interrupted"), reason="interrupted"),
            dict(kind="brain_usage", estimated_yuan=0.01),
            dict(kind="brain_decision", result=dict(status="done"), reason="goal_checked"),
            dict(kind="stop"),
        ]

    def write(self, folder, rows):
        path = self.root / folder
        path.mkdir(exist_ok=True)
        (path / "run.jsonl").write_text("".join(json.dumps(row) + "\n" for row in rows))

    def test_completed_transfer_in_failed_batch_vetoes_t5(self):
        transfer = dict(name="insert", item="iron-ore", count=2, unit=17)
        result = dict(status="failed", transfers=[transfer])
        self.write("decisions", [
            dict(kind="brain_result", **result),
            dict(kind="brain_decision", result=result, reason="intent_failed"),
            *self.decisions,
        ])
        self.write("actions", [dict(kind="result", receipt=dict(
            data=dict(item="iron-ore", inserted=2)))])
        row = score(self.root, self.log, t5=True)
        self.assertEqual((row["steps"], row["failures"], row["calls"], row["yuan"]),
                         (3, 1, 2, 0.03))
        self.assertEqual(row["manual_iron"], 2)
        self.assertTrue(row["t5_violation"])
        self.assertFalse(row["eligible"])
        self.assertTrue(score(self.root, self.log)["eligible"])

    def test_unverified_receipt_vetoes_t5_but_taking_ore_does_not(self):
        self.write("decisions", [
            dict(kind="brain_result", transfers=[dict(name="take", item="iron-ore", count=2)]),
            *self.decisions,
        ])
        self.assertTrue(score(self.root, self.log, t5=True)["eligible"])
        self.write("actions", [dict(kind="result", verified=False, receipt=dict(
            data=dict(item="iron-ore", inserted=1)))])
        self.assertFalse(score(self.root, self.log, t5=True)["eligible"])

    def test_duplicate_desync_messages_and_missing_logs(self):
        self.write("decisions", self.decisions)
        with self.log.open("a") as stream:
            stream.write("[2] event desync {}\n[2] RESYNC (desync): leaving\n"
                         "[3] event desync {}\n[4] event connecting {}\n"
                         "[5] event ingame {}\n[5] event resynced {}\n")
        row = score(self.root, self.log)
        self.assertEqual((row["desyncs"], row["reconnects"]), (1, 1))
        self.assertFalse(row["valid"])
        self.log.write_text("")
        self.assertFalse(score(self.root, self.log)["valid"])

    def test_t4_requires_action_before_ignition_on_same_furnace(self):
        self.write("decisions", self.decisions)
        events = self.root / "take-fuel.jsonl"
        self.assertFalse(score(self.root, self.log, t4=events)["eligible"])
        events.write_text("".join(json.dumps(dict(event=event, tick=tick, unit=17)) + "\n"
                                  for tick, event in [(20, "removed"), (30, "no_fuel"),
                                                      (50, "relit"), (90, "production_resumed")]))

        def fuel(tick, unit, count):
            return [dict(kind="intent", tick=tick, step=dict(name="fuel", args=dict(entity=unit))),
                    dict(kind="result", sent_tick=tick, t=tick+20,
                         receipt=dict(data=dict(inserted=count)))]

        def insert(tick, item):
            intent, result = fuel(tick, 17, 1)
            intent["step"]["name"] = "insert"
            result["receipt"]["data"]["item"] = item
            return [intent, result]

        actions = [dict(kind="intent", control=["cancel", "stop_walk"]),
                   dict(kind="result", control="cancel")]
        actions += fuel(12, 17, 4) + fuel(32, 18, 1) + fuel(33, 17, 0) + insert(35, "iron-ore")
        self.write("actions", actions + fuel(60, 17, 2))
        row = score(self.root, self.log, t4=events)
        self.assertTrue(row["auto_resumed"])
        self.assertFalse(row["valid"] or row["eligible"])
        self.write("actions", actions + fuel(42, 17, 5))
        row = score(self.root, self.log, t4=events)
        self.assertFalse(row["auto_resumed"])
        self.assertTrue(row["eligible"])
        self.assertEqual(row["refueled"], 42)
        self.write("actions", actions + insert(43, "coal"))
        self.assertEqual(score(self.root, self.log, t4=events)["refueled"], 43)

    def test_t4_fixture_only_in_copy(self):
        source, dest = self.root / "source.zip", self.root / "dest.zip"
        with zipfile.ZipFile(source, "x") as original:
            original.writestr("think/control.lua", "-- test")
            original.writestr("think/level.dat", b"data")
        install(source, dest)
        with zipfile.ZipFile(source) as original, zipfile.ZipFile(dest) as copy:
            self.assertEqual(original.read("think/control.lua"), b"-- test")
            self.assertEqual(copy.read("think/level.dat"), b"data")
            self.assertIn(b"script.on_nth_tick", copy.read("think/control.lua"))
        with self.assertRaises(FileExistsError):
            install(source, dest)
