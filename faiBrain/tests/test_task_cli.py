"""Exercise the task launch path without a server or credentials."""
from contextlib import redirect_stderr, redirect_stdout
import io
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from faiThink.Mac import player
from faiThink.main import options


class TaskCLI(unittest.TestCase):
    def test_task_selects_brain(self):
        args, cfg = options(["--task", "完成一项任务"])
        self.assertEqual((args.goal, args.task), ("brain", "完成一项任务"))
        self.assertTrue(cfg["llm"]["enabled"])
        self.assertFalse(args.llm)
        self.assertIsNone(options(["--goal", "brain"])[0].task)
        with redirect_stderr(io.StringIO()):
            for other in (["--llm"], ["--goal", "observe"], ["--until", "M1.6"]):
                with self.assertRaises(SystemExit):
                    options(["--task", "任务", *other])
            with self.assertRaises(SystemExit):
                options(["--task", "  "])

    def test_task_file(self):
        path = Path(__file__).parents[1] / "evals" / "tasks"
        for i in range(1, 6):
            file = str(path / f"T{i}.json")
            args, cfg = options(["--task-file", file])
            self.assertTrue(cfg["llm"]["enabled"])
            self.assertEqual(args.goal, "brain")
            self.assertEqual(any(c.get("working") for c in args.checks), i in (2, 4))
        with TemporaryDirectory() as temp, redirect_stderr(io.StringIO()):
            invalid = Path(temp) / "bad.json"
            for data in ('{}', '{"task":"test","checks":[]}',
                         '{"task":"test","checks":[{"kind":"working","name":"fake-id"}]}'):
                invalid.write_text(data)
                with self.assertRaises(SystemExit):
                    options(["--task-file", str(invalid)])
            with self.assertRaises(SystemExit):
                options(["--task-file", file, "--task", "another"])

    def test_snapshot_includes_task_controller(self):
        with TemporaryDirectory() as temp:
            root = Path(temp)
            for rel in ("faiThink/config.toml", "faiBrain/agent.py", "faiBrain/model.toml"):
                (root / rel).parent.mkdir(exist_ok=True)
                (root / rel).touch()
            key = root / "DeepseekAPIKEY.txt"
            key.touch()
            with player.controller_snapshot(root) as code:
                self.assertFalse((code / key.name).exists())
            with player.controller_snapshot(root, llm=True) as code:
                self.assertTrue((code / key.name).is_symlink())
                self.assertTrue((code / "faiBrain/model.toml").is_file())
                self.assertTrue((code / "faiBrain/agent.py").is_file())

    def test_player_forwards_single_argument(self):
        task = "任务 里面有 空格"
        with (redirect_stdout(io.StringIO()), patch.object(player, "docker"), patch.object(player, "stop_server"),
              patch.object(player, "check_files"), patch.object(player.sp, "run") as logs,
              patch.object(player.sp, "Popen") as popen):
            logs.return_value.stdout = b"loaded /saves/game.zip to(InGame)"
            logs.return_value.stderr = b""
            popen.return_value.returncode = 0
            player.play("id", Path("game.zip"), None, None,
                        dict(port=34199, name="Test", ctl=47000), 5, ".", lambda: False, task=task)
            args, cfg = options(popen.call_args.args[0][4:])
            self.assertEqual((args.goal, args.task), ("brain", task))
            self.assertTrue(cfg["llm"]["enabled"])
