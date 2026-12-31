"""The macOS supervisor must not mix edits with a running campaign."""
import sys
import tempfile
import unittest
from pathlib import Path


@unittest.skipUnless(sys.platform=="darwin","local macOS game supervisor")
class LocalController(unittest.TestCase):
    def test_mirror_uses_the_shared_game_path_from_a_staged_controller(self):
        import subprocess
        from faiThink.Mac.player import ROOT,controller_snapshot
        with controller_snapshot() as path:
            output=subprocess.check_output([sys.executable,"-c",
                "from faiThink.config import ROOT,CLIENT,BUILD;print(ROOT);print(CLIENT);print(BUILD)"],
                cwd=path,text=True)
            root,client,build=map(Path,output.splitlines())
            self.assertEqual(root,path.resolve()/"faiThink")
            self.assertEqual(client,ROOT/"faiDo"/"client")
            self.assertEqual(build,ROOT/"faiBuild")

    def test_lazy_import_and_survey_share_startup_sources_only(self):
        from faiThink.Mac.player import controller_snapshot
        with tempfile.TemporaryDirectory() as raw:
            root=Path(raw)
            for rel in ("faiThink/run","faiThink/plan","faiThink/knowledge","faiDo","faiBuild"):
                (root/rel).mkdir(parents=True)
            script=root/"faiThink/plan/oil.py"
            script.write_text("route=1")
            (root/"faiThink/config.toml").write_text("x=1")
            (root/"faiThink/knowledge/route.json").write_text("{}")
            (root/"faiThink/private.txt").write_text("not part of the code")
            with controller_snapshot(root) as path:
                script.write_text("route=2")
                self.assertEqual((path/"faiThink/plan/oil.py").read_text(),"route=1")
                self.assertFalse((path/"faiThink/private.txt").exists())
                self.assertTrue((path/"faiThink/knowledge/route.json").exists())
                (path/"faiThink/run/checkpoint").write_text("ok")
            self.assertFalse(path.exists())
            self.assertEqual((root/"faiThink/run/checkpoint").read_text(),"ok")
            with controller_snapshot(root) as path:
                self.assertEqual((path/"faiThink/plan/oil.py").read_text(),"route=2")
