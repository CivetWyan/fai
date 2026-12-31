"""隔离运行目录和端口，使用真实 ZIP 与 SQLite 文件验证检查点。"""
from contextlib import closing
from io import StringIO
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch
import zipfile

from faiBrain.evals import checkpoint as ck


class CheckpointTests(TestCase):
    def setUp(self):
        root = Path(self.enterContext(TemporaryDirectory())).resolve()
        self.enterContext(patch.multiple(ck, RUN=root, SLOTS=root / "tests",
                                         CHECKPOINTS=root / "checkpoints"))
        self.enterContext(patch.object(ck.player, "CASES", {"sample": (34200, "Tester", 47900)}))
        self.enterContext(patch.object(ck.player, "docker", return_value=""))
        self.enterContext(patch.object(ck, "available", return_value=True))
        self.enterContext(patch.object(ck.subprocess, "check_output", return_value="test-commit"))

        def save_base(server):
            return root / str(server["port"]) / server["name"] / "default"

        self.enterContext(patch.object(ck.player, "save_base", save_base))
        folder, _, base = ck.profile("sample")
        (folder / "saves").mkdir(parents=True)
        with zipfile.ZipFile(folder / "saves/sample.zip", "w") as archive:
            archive.writestr("sample/level.dat", b"test map")
        (folder / "config").mkdir()
        ck.write(folder / ck.SETTINGS, {"visibility": {"public": False, "lan": False}})
        ck.write(folder / ck.GENERATION, {"seed": 123})
        self.memory = base / "0-1234" / ck.MEMORY
        self.memory.parent.mkdir(parents=True)
        ck.write(base / "latest.json", {"dir": self.memory.parent.name})
        with closing(sqlite3.connect(self.memory)) as db:
            db.execute("CREATE TABLE snapshot(id INTEGER, data TEXT)")
            db.execute("""INSERT INTO snapshot VALUES (1, '{"tick":42}')""")
            db.commit()

    def test_save_and_clone_never_overwrite(self):
        meta = ck.save("one", "sample")
        self.assertEqual((meta["seed"], meta["tick"]), (123, 42))
        with self.assertRaisesRegex(ValueError, "占用"):
            ck.save("one", "sample")
        ck.clone("one", "copy")
        with self.assertRaisesRegex(ValueError, "占用"):
            ck.clone("one", "copy")
        folder, _, base = ck.profile("copy")
        self.assertEqual(ck.sha256(folder / ck.MAP), meta["sha256"][ck.MAP])
        self.assertEqual(ck.sha256(ck.player.latest(base) / ck.MEMORY), ck.sha256(self.memory))

    def test_player_routes_clone_commands_to_new_server(self):
        ck.save("one", "sample")
        ck.clone("one", "copy")
        folder, server, base = ck.profile("copy")
        self.assertEqual(ck.player.resolve_profile("copy"), (folder, server, base))
        self.assertEqual(ck.player.resolve_profile("sample")[1]["port"], 34200)
        (ck.RUN / "faiThink/run").mkdir(parents=True)
        with patch.object(ck.player, "ROOT", ck.RUN), patch.object(ck.player, "run") as run, \
                patch("sys.argv", ["player", "run", "copy", "--minutes", "5"]):
            ck.player.main()
            run.assert_called_once_with(folder, server, base, 5, llm=False)
        for op in ("status", "stop"):
            with self.subTest(op=op), patch("sys.argv", ["player", op, "copy"]), \
                    patch.object(ck.player, "listening", return_value=True), \
                    patch.object(ck.player, "request", return_value={}) as request, \
                    patch("sys.stdout", new_callable=StringIO):
                ck.player.main()
                request.assert_called_once_with(server, None, op)

    def test_player_rejects_missing_or_mismatched_profile(self):
        folder = ck.SLOTS / "copy"
        folder.mkdir()
        with self.assertRaises(ValueError):
            ck.player.resolve_profile("copy")
        ck.write(folder / ck.PROFILE, dict(slot="other", port=34300, ctl=48000, name="Tester"))
        with self.assertRaises(ValueError):
            ck.player.resolve_profile("copy")

    def test_unmerged_wal(self):
        with closing(sqlite3.connect(self.memory)) as db:
            db.execute("PRAGMA journal_mode=WAL")
            db.execute("""UPDATE snapshot SET data='{"tick":43}'""")
            db.commit()
            with self.assertRaisesRegex(ValueError, "未合并"):
                ck.save("unsafe", "sample")
        self.assertFalse((ck.CHECKPOINTS / "unsafe").exists())

    def test_bad_hash_does_not_publish_clone(self):
        for name, path in (("map", ck.MAP), ("memory", ck.MEMORY)):
            with self.subTest(path=path):
                ck.save(name, "sample")
                (ck.CHECKPOINTS / name / path).write_bytes(b"changed")
                with self.assertRaisesRegex(ValueError, "SHA-256"):
                    ck.clone(name, "damaged")
                self.assertFalse((ck.SLOTS / "damaged").exists())
                self.assertFalse((ck.RUN / str(ck.PORTS.start)).exists())
