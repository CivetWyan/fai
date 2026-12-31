"""No installed GUI, Docker, credentials, or model traffic needed."""
import json
import struct
import threading
import unittest
from http.client import HTTPConnection
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch

from faiThink.config import ROOT, settings
from faiThink.core.blackboard import World
from faiThink.llm.client import credential
from faiThink.studio import camera
from faiThink.studio.bili import Broadcast, HEADER, SLOT, program
from faiThink.studio.__main__ import Server
from faiThink.studio.feed import StudioStore, stage, targets
from faiThink.studio.session import configuration, probe_model


class Settings(unittest.TestCase):
    def test_safe_defaults(self):
        args, cfg, opts = configuration({})
        self.assertEqual((args.until, cfg["server"]["port"]), (None,34241))
        for goal in ("M1.6","M2.3","M2.5","M3.5"):
            self.assertEqual(configuration({"goal":goal})[0].until,goal)
        self.assertFalse(cfg["social"]["chat"])
        self.assertFalse(opts["llm"])
        self.assertIsNone(credential(cfg["llm"]))
        self.assertTrue(cfg["studio_camera"])

    def test_ephemeral_key_never_goes_to_public_options(self):
        key = "sk-" + "test"*8
        args, cfg, opts = configuration(dict(llm=True, key=key, slot="b", goal="auto"))
        self.assertIsNone(args.until)
        self.assertEqual(credential(cfg["llm"]), key)
        self.assertNotIn(key, json.dumps(opts))
        self.assertNotIn(key, str(vars(args)))
        self.assertEqual(cfg["llm"]["base_url"], "https://api.deepseek.com")

    def test_reject_invalid_options_and_saved_map_reseed(self):
        for bad in [dict(slot="../"),dict(size="800x400"),dict(minutes=-1),dict(goal="gear"),
                    dict(llm=True,fast="https://example.com"),dict(seed=True),dict(audio=1),
                    dict(llm=True,key="invalid"),dict(seed=2**32)]:
            with self.subTest(data=bad), self.assertRaises(ValueError):
                configuration(bad)
        with patch("faiThink.studio.session.exists",return_value=True),self.assertRaises(ValueError):
            configuration({"seed": 7})

    def test_only_isolated_slot_can_prepare_new_map(self):
        with self.assertRaises(ValueError):
            camera.create_map(ROOT/"run"/"tests"/"campaign")

    def test_probe_is_one_short_fixed_request(self):
        with patch("faiThink.studio.session.Client._post",
                   return_value={"choices":[{"message":{"content":"private"}}]}) as post:
            reply=probe_model(dict(key="sk-"+"x"*24))
            self.assertEqual(reply,{"ok":True})
            post.assert_called_once()
            payload=post.call_args.args[0]
            self.assertEqual(payload["messages"],[{"role":"user","content":"只回复 OK"}])
            self.assertNotIn("sk-",str(payload))

    def test_failed_probe_does_not_echo_exception_or_retry(self):
        with patch("faiThink.studio.session.Client._post",side_effect=OSError("private")) as post:
            with self.assertRaises(ValueError) as err:
                probe_model(dict(key="sk-"+"x"*24))
            self.assertNotIn("private",str(err.exception))
            post.assert_called_once()

    def test_mixed_game_still_protects_other_players(self):
        w = World(settings())
        viewer = dict(name="local viewer",connected=True,spectator=True)
        w.frames["world"] = dict(players=[viewer])
        self.assertTrue(w.players)
        w.cfg["studio_camera"] = True
        self.assertFalse(w.players)
        viewer["spectator"] = False
        self.assertTrue(w.players)


class Events(unittest.TestCase):
    def test_cancel_has_no_step_and_must_not_corrupt_real_action(self):
        with TemporaryDirectory() as d, StudioStore(d) as st:
            st.commit(10,"intent",dict(step={"name":"mine","reason":"采集木头"}))
            st.commit(11,"intent",dict(control=["cancel","stop_walk"],reason="危险或暂停"))
            st.commit(12,"result",dict(control="cancel",verified=True))
            self.assertEqual(st.events[0]["kind"],"control")
            self.assertIsNone(st.result)
            st.commit(13,"result",dict(verified=False,failure="interrupted"))
            self.assertEqual(st.result["reason"], "采集木头")
            self.assertFalse(st.result["ok"])
            self.assertEqual(st.db.execute("SELECT count(*) FROM journal").fetchone()[0],4)

    def test_public_feed_excludes_chat_private_data_and_raw_receipts(self):
        with TemporaryDirectory() as d, StudioStore(d) as st:
            st.record(5,"llm",dict(question="Q6",reason="private"))
            st.record(6,"event",dict(event=dict(kind="chat",text="private")))
            st.record(7,"result",dict(verified=True,receipt=dict(value="private")))
            st.record(8,"llm",dict(question="Q1",reason="sk-"+"x"*18,options=["private"]))
            data = str((st.events, st.advice, st.result))
            self.assertNotIn("private",data)
            self.assertNotIn("sk-",data)
            self.assertEqual(st.calls,2)

    def test_mine_count_is_not_ore_stock(self):
        w = World(settings())
        w.frames.update(inv={"main":{"slots":[[1,"coal",120]]}},self={"surface":"nauvis"})
        self.assertEqual(stage("M4.1")["total"],7)
        self.assertIn(["coal",0,2],targets(w,"M1.2"))
        self.assertEqual(stage("M2.1")["name"],"铁铜主干线")


class BiliLive(unittest.TestCase):
    def frame(self):
        return {"phase":"playing","elapsed":3682,"params":{"key":"private"},
                "note":"private","video":{"alive":True},
                "player":{"connected":True,"cameras":1,"surface":"nauvis","advice":"private",
                          "events":["private"],"action":{"reason":"采集 coal ×25","args":"private"},
                          "stage":stage("M1.2")}}

    def test_public_output_has_no_private_studio_fields(self):
        out = program(self.frame(), True)
        self.assertNotIn("private", json.dumps(out))
        self.assertEqual(out["action"],"采集 煤炭 ×25")
        self.assertEqual(out["clock"],"01:01:22")
        self.assertEqual(out["stage"],"M1.2")
        self.assertTrue(out["live"])
        self.assertFalse(program(self.frame(),False)["hud"])

    def test_loss_of_viewer_removes_game_feed(self):
        for phase in ("idle","joining","loading","lost","stopping","ended","error"):
            self.assertFalse(program(dict(self.frame(),phase=phase),True)["live"])
        frame = self.frame()
        frame["video"]["error"] = "private"
        out = program(frame,True)
        self.assertFalse(out["live"])
        self.assertNotIn("private",str(out))
        frame = self.frame()
        frame["player"]["cameras"] = 0
        self.assertFalse(program(frame,True)["live"])

    def test_two_frame_slots_are_alternated_and_pixels_never_overlap_captions(self):
        class Pixels(bytearray):
            shape=(1,2,4)
            nbytes=8
            itemsize=1
            flags=Mock(c_contiguous=True)
        b = Broadcast(None)
        b.child=Mock()
        b.child.poll.return_value=None
        b.mapping=bytearray(HEADER+SLOT+8)
        b.mapping[32:36]=b"test"
        b.publish(Pixels(b"12345678"))
        self.assertEqual(struct.unpack_from("<III",b.mapping), (1,2,1))
        b.publish(Pixels(b"abcdefgh"))
        self.assertEqual(struct.unpack_from("<III",b.mapping), (2,2,1))
        self.assertEqual(b.mapping[32:36],b"test")
        self.assertEqual(b.mapping[HEADER:HEADER+8],b"abcdefgh")
        self.assertEqual(b.mapping[HEADER+SLOT:],b"12345678")

    def test_subtitle_toggle_keeps_existing_process(self):
        b = Broadcast(None)
        b.child = Mock()
        b.child.poll.return_value = None
        b.mapping = object()
        with patch("faiThink.studio.bili.compile_window") as build:
            self.assertFalse(b.open(False)["hud"])
            self.assertTrue(b.open(True)["hud"])
            build.assert_not_called()
        self.assertEqual(b.status()["title"],"faiThink Live")
        self.assertEqual(b.status()["exe"],"faiThinkLive.exe")
        with self.assertRaises(ValueError):
            b.open("false")


class Web(unittest.TestCase):
    def setUp(self):
        self.app = Mock()
        self.app.status.return_value = {"phase":"idle"}
        self.app.bili.status.return_value = {"active":False,"hud":True}
        self.app.bili.hud = True
        self.admin = self.start_local(True)
        self.audience = self.start_local(False)

    def start_local(self, control):
        srv = Server(self.app,0,control)
        thread = threading.Thread(target=srv.serve_forever,kwargs={"poll_interval":.01},daemon=True)
        thread.start()
        self.addCleanup(srv.server_close)
        self.addCleanup(srv.shutdown)
        return srv

    def fetch(self, srv, path, method="GET", **headers):
        conn = HTTPConnection("127.0.0.1", srv.server_port,timeout=2)
        try:
            conn.request(method,path,b"{}" if method=="POST" else None,headers)
            res = conn.getresponse()
            return res.status,res.read()
        finally:
            conn.close()

    def test_audience_cannot_read_settings_or_control_bot(self):
        for path in ("/", "/clean", "/overlay"):
            code, page = self.fetch(self.audience,path)
            self.assertEqual(code,200)
            self.assertNotIn(b'type="password"', page)
            self.assertNotIn(self.admin.token.encode(),page)
        self.assertEqual(self.fetch(self.audience,"/api/setup")[0],404)
        self.assertEqual(self.fetch(self.audience,"/api/state")[0],200)
        self.assertEqual(self.fetch(self.audience,"/api/stop","POST")[0],403)
        self.app.command.assert_not_called()

    def test_control_needs_origin_token_and_right_host(self):
        headers = {"Content-Type":"application/json","X-Studio":self.admin.token,
                   "Origin":"http://"+self.admin.host}
        for wrong in ({"Origin":"http://example.invalid"},{"X-Studio":"bad"},{"Host":"localhost"},
                      {"Origin":"http://"+self.audience.host}):
            self.assertEqual(self.fetch(self.admin,"/api/pause","POST",**(headers|wrong))[0],403)
        self.app.command.assert_not_called()
        self.assertEqual(self.fetch(self.admin,"/api/pause","POST",**headers)[0],200)
        self.app.command.assert_called_once_with("pause")

    def test_output_only_controlled_from_operator_page(self):
        for srv in (self.audience,self.admin):
            headers = {"Content-Type":"application/json","X-Studio":srv.token,
                       "Origin":"http://"+srv.host}
            available = srv is self.admin
            self.assertEqual("bili" in json.loads(self.fetch(srv,"/api/state")[1]),available)
            self.assertEqual(self.fetch(srv,"/api/bili","POST",**headers)[0],200 if available else 403)
        self.app.bili.open.assert_called_once_with(True)
        self.app.start.assert_not_called()

    def test_only_local_operator_can_clear_a_slot(self):
        for srv in (self.audience,self.admin):
            headers = {"Content-Type":"application/json","X-Studio":srv.token,
                       "Origin":"http://"+srv.host}
            self.app.clear.return_value={"ok":True}
            self.assertEqual(self.fetch(srv,"/api/clear","POST",**headers)[0],200 if srv is self.admin else 403)
            self.assertEqual(b'id="clearSlot"' in self.fetch(srv,"/")[1],srv is self.admin)
        self.app.clear.assert_called_once_with({})

    def test_only_known_assets(self):
        for path in ("/../config.toml","/DeepseekAPIKEY.txt","/studio/session.py","/api/start"):
            self.assertEqual(self.fetch(self.admin,path)[0],404)
        self.assertIn(b"config",self.fetch(self.admin,"/")[1])
        self.assertNotIn(b"DEEPSEEK_API_KEY", self.fetch(self.admin,"/api/setup")[1])
