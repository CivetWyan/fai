"""Exercise a real local control socket, frame failures and frozen recovery."""
import sys
import threading
import unittest
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

from faiThink.config import CLIENT
from faiThink.core.runtime import Runtime
from faiThink.tests.offline.helpers import world


class Connection(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        sys.path.insert(0, str(CLIENT))
        try:
            import hp, hpd
            cls.hp, cls.hpd = hp, hpd
        finally:
            sys.path.pop(0)

    def test_one_live_daemon_and_immediate_reopen(self):
        hpd = self.hpd
        with hpd.Server(("127.0.0.1", 0), hpd.Handler) as server:
            address = server.server_address
            server.daemon = Mock()
            with self.assertRaises(OSError):
                with hpd.Server(address, hpd.Handler):
                    pass
            worker = threading.Thread(target=server.handle_request,daemon=True)
            server.timeout = 3
            worker.start()
            with patch.object(self.hp,"CTL",address[1]):
                self.assertTrue(self.hp.alive())
            worker.join(4)
            self.assertFalse(worker.is_alive())
        with hpd.Server(address,hpd.Handler):
            pass

    def test_stuck_docker_cleanup_cannot_block_mirror_start(self):
        import subprocess
        mirror = self.hpd.Mirror.__new__(self.hpd.Mirror)
        mirror.d, mirror.container = Mock(), "hp-mirror-local-test"
        with patch.object(self.hpd.subprocess, "run",side_effect=subprocess.TimeoutExpired("docker",8)) as run:
            mirror.release_name()
        self.assertTrue(mirror.container.startswith("hp-mirror-local-test-"))
        self.assertLessEqual(run.call_args.kwargs["timeout"],10)

    def test_read_error_invalidates_mirror_and_does_not_resync_clean_stop(self):
        with TemporaryDirectory() as folder:
            mirror = self.hpd.Mirror.__new__(self.hpd.Mirror)
            mirror.work, mirror.d, mirror.alive = folder, Mock(), True
            mirror.proc = Mock(stdout=[b'HPJ {"k":"view","empty":{},"entities":[{}]}\n'])
            with patch.object(self.hpd.json,"loads",side_effect=MemoryError):
                mirror.reader()
            self.assertFalse(mirror.alive)
            mirror.d.on_mirror_dead.assert_called_once()
            self.assertIn("MemoryError", mirror.d.on_mirror_dead.call_args.args[0])
            mirror.reader()
            mirror.d.on_perception.assert_called_once_with({"k":"view","empty":[],"entities":[[]]})
            mirror.d.on_mirror_dead.assert_called_once()


class FrozenRecovery(unittest.IsolatedAsyncioTestCase):
    async def test_only_restart_frozen_mirror_on_advancing_server(self):
        for server,mirror,expected in ((1200,100,True),(1200,200,False),(100,100,False)):
            with self.subTest(server=server,mirror=mirror):
                w=world()
                client=AsyncMock()
                client.ensure_running.return_value=dict(server_tick=100,mirror_tick=100)
                client.status.return_value=dict(server_tick=server,mirror_tick=mirror,net_state=7)
                perception=Mock(wm=w,client=client,start=AsyncMock(side_effect=TimeoutError))
                store=Mock()
                store.load.return_value=w.mem
                run=Runtime(perception,store,SimpleNamespace(minutes=None,attach=False))
                with self.assertRaises(TimeoutError):
                    await run.restore_checkpoint()
                self.assertEqual(client.send.await_count,int(expected))
                if expected:
                    client.send.assert_awaited_once_with("resync","resync",{},10)
                store.commit.assert_not_called()
