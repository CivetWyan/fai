import json
from io import StringIO
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from faiBrain.evals import summary


class SummaryTests(TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory())).resolve()
        self.session = self.root / "session"
        self.session.mkdir()
        self.db = sqlite3.connect(self.session / "world.sqlite")
        self.addCleanup(self.db.close)
        self.db.executescript("""
            CREATE TABLE snapshot(id INTEGER PRIMARY KEY, data TEXT);
            CREATE TABLE journal(id INTEGER PRIMARY KEY, wall REAL, tick INTEGER, kind TEXT, data TEXT);
            INSERT INTO snapshot VALUES(1, '{"tick":11000,"goal_complete":false}');
        """)
        self.log(1000, "start", lag=0)

    def log(self, tick, kind, **data):
        return self.db.execute("INSERT INTO journal(wall,tick,kind,data) VALUES(?,?,?,?)",
                               (tick / 60, tick, kind, json.dumps(data))).lastrowid

    def test_stalls_merge_repeated_warnings_and_overlaps(self):
        self.log(2100, "industry_stalled", since=2000, reason="first")
        alert = self.log(2200, "industry_stalled", since=2000, reason="latest")
        self.log(4000, "industry_stalled", since=3500, reason="second")
        self.log(5000, "industry_resumed", since=2000)
        self.log(7000, "industry_resumed", since=3500)
        result = summary.build(self.db)
        self.assertEqual(result["stalled_pct"], 50.0)
        issues = {issue["reason"]: issue for issue in result["issues"]}
        self.assertEqual(set(issues), {"latest", "second"})
        self.assertEqual(issues["latest"]["id"], alert)
        self.assertEqual(issues["latest"]["occurrences"], 1)

    def test_repeated_failures_require_matching_tool_args_and_cause(self):
        failures = [
            ("walk_to", {"x": 1, "y": 2}, "blocked"),
            ("walk_to", {"y": 2, "x": 1}, "blocked"),
            ("walk_to", {"x": 2, "y": 2}, "blocked"),
            ("walk_to", {"x": 1, "y": 2}, "timeout"),
            ("mine", {"x": 1, "y": 2}, "blocked"),
        ]
        for index, (tool, args, cause) in enumerate(failures):
            tick = 2000 + 100 * index
            self.log(tick, "intent", step={"name": tool, "args": args})
            self.log(tick + 60, "result", sent_tick=tick, verified=False,
                     failure=cause, receipt={"secs": 1})
        result = summary.build(self.db)
        self.assertEqual(result["repeated_failures"], 1)
        self.assertEqual(result["most_repeated"]["tool"], "walk_to")
        self.assertEqual(result["intents"], "无")

    def test_default_destination_and_explicit_override(self):
        self.db.commit()
        self.enterContext(patch.object(summary, "RUN", self.root))
        self.enterContext(patch.object(summary, "profile", return_value=(self.root, {}, self.session)))
        for args, expected in [
            (["test-slot"], "evals/test-slot"),
            ([str(self.session / "world.sqlite")], "evals/session"),
            (["test-slot", "--out-dir", str(self.root / "custom")], "custom"),
        ]:
            with self.subTest(args=args), patch("sys.argv", ["summary", *args]), \
                    patch("sys.stdout", new_callable=StringIO) as text:
                summary.main()
                path = self.root / expected / "summary.json"
                self.assertEqual(json.loads(path.read_text())["through_tick"], 11000)
                self.assertLessEqual(len(text.getvalue().splitlines()), 30)
