"""Exercise Studio resets without touching any local game or Docker daemon."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import Mock, patch

from faiThink.studio import slots
from faiThink.studio.session import Studio, configuration


class Reset(TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.run_dir = Path(folder.name).resolve()
        self.enterContext(patch.object(slots, "RUN", self.run_dir))
        self.enterContext(patch("faiThink.studio.session.Video"))
        self.app = Studio()
        for slot in ("a", "b"):
            game, memory = slots.paths(slot)
            (game / "saves").mkdir(parents=True)
            (game / "saves" / "think.zip").write_bytes(slot.encode())
            (game / "saves" / "_autosave3.zip").write_bytes(b"auto")
            memory.mkdir(parents=True)
            (memory / "latest.json").write_bytes(b"old")
        self.form = dict(slot="a", confirm="a", revision=slots.info("a")["revision"])
        self.game, self.memory = slots.paths("a")
        self.meta = {"Name":"/fai-think-live-a", "Config":{"Labels":{"faiThink.local":"live-a"}},
                     "Mounts":[dict(Type="bind", Source=str(self.game), Destination="/factorio")],
                     "HostConfig":{"PortBindings":{"34197/udp":[dict(HostIp="127.0.0.1",HostPort="34241")]}},
                     "State":{"Running": True}}
        self.online = "Online players (0):"
        self.docker = self.enterContext(patch.object(slots,"docker",side_effect=self.command))

    def command(self,*args):
        if args[:2]==("container","ls"):
            return Mock(stdout="container-id\n")
        if args[:2]==("container","inspect"):
            return Mock(stdout=json.dumps([self.meta]))
        if args[0]=="exec":
            return Mock(stdout=self.online)
        if args[0]=="stop" or args[:2]==("container","rm"):
            return Mock(stdout="")
        raise AssertionError(args)

    def test_clear_resets_only_selected_map_and_player(self):
        other=slots.info("b")
        self.app.params={"slot":"a"}
        self.app.player={"deaths":12}
        result=self.app.clear(self.form)
        backup=self.run_dir/result["backup"]
        self.assertEqual((backup/"server/saves/_autosave3.zip").read_bytes(),b"auto")
        self.assertEqual((backup/"memory/latest.json").read_bytes(),b"old")
        self.assertFalse(self.game.exists() or self.memory.exists())
        self.assertFalse(slots.exists("a"))
        self.assertEqual(slots.info("b"),other)
        self.assertEqual(configuration(dict(slot="a",seed=0))[2]["seed"],0)
        self.assertEqual(self.app.player,{})
        self.assertEqual(self.app.status()["phase"],"idle")
        self.assertEqual(self.docker.call_args_list[-1].args,("container","rm","container-id"))
        with self.assertRaises(ValueError):
            self.app.clear(self.form)

    def test_invalid_stale_or_busy(self):
        for extra in ({"slot":"../"}, {"slot":["a"]}, {"confirm":"b"}, {"revision":None}, {"revision":"old"}):
            with self.assertRaises(ValueError):
                self.app.clear(self.form | extra)
        self.app.finished.clear()
        with self.assertRaises(ValueError):
            self.app.clear(self.form)
        self.app.finished.set()
        self.app.clearing="a"
        with self.assertRaises(ValueError):
            self.app.start({"slot":"a"})
        self.docker.assert_not_called()

    def test_foreign_server_and_online_players(self):
        self.online="Online players (1):\n  ThinkLive"
        with self.assertRaises(ValueError):
            self.app.clear(self.form)
        self.online="Online players (0):"
        self.meta["Mounts"][0]["Source"]=str(slots.paths("b")[0])
        with self.assertRaises(ValueError):
            self.app.clear(self.form)
        self.assertTrue(slots.exists("a") and self.memory.exists())
        self.assertFalse(any(c.args[0]=="stop" for c in self.docker.call_args_list))
        self.assertIsNone(self.app.clearing)

    def test_absent_container_and_failed_move_restore_memory(self):
        self.docker.side_effect=None
        self.docker.return_value=Mock(stdout="")
        rename=Path.rename
        def blocked(path,target):
            if path==self.game:
                raise PermissionError
            return rename(path,target)
        with patch.object(Path,"rename",blocked), self.assertRaises(ValueError):
            self.app.clear(self.form)
        self.assertTrue((self.memory/"latest.json").is_file())
        self.assertTrue(slots.exists("a"))
        self.app.clear(self.form)
        self.assertFalse(slots.exists("a"))
