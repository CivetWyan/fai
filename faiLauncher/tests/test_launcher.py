"""The public entry point must work with only Python and a checkout."""
from contextlib import redirect_stdout
import io
import json
import os
from pathlib import Path
import re
import signal
import socket
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
from urllib.request import build_opener, ProxyHandler

from faiLauncher import cli, game, services


class LauncherChecks(unittest.TestCase):
    def test_offline_doctor_hides_config_values(self):
        buf = io.StringIO()
        with patch.dict(os.environ, {"DEEPSEEK_API_KEY": "private-test-value"}), redirect_stdout(buf):
            cli.main(["doctor", "--view-port", "0", "--plan-port", "0", "--wiki-port", "0"])
        self.assertIn("离线检查通过", buf.getvalue())
        self.assertNotIn("private-test-value", buf.getvalue())
        self.assertNotIn(str(Path.home()), buf.getvalue())

    def test_occupied_port_prevents_partial_start(self):
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            sock.listen()
            args = cli.parse(["demo", "--view-port", "0", "--plan-port", "0",
                              "--wiki-port", str(sock.getsockname()[1])])
            with patch.object(services.subprocess, "Popen") as popen, self.assertRaisesRegex(SystemExit, "wiki-port"):
                services.launch(args)
            popen.assert_not_called()

    def test_check_rejects_unmatched_file_and_preserves_environment(self):
        cwd = Path.cwd()
        with patch.dict(os.environ, {"DEEPSEEK_API_KEY": "private-test-value"}):
            with self.assertRaisesRegex(SystemExit, "校验失败"):
                cli.main(["check", "--game", str(game.ROOT / "README.md")])
            self.assertEqual(os.environ["DEEPSEEK_API_KEY"], "private-test-value")
        self.assertEqual(Path.cwd(), cwd)

    def test_offline_subprocess_does_not_inherit_game_configuration(self):
        env = {key: "private-test-value" for key in ("DEEPSEEK_API_KEY", "HP_FACTORIO_EXE", "FACTORIO_EXE")}
        with patch.dict(os.environ, env), patch.object(services.subprocess, "Popen", side_effect=OSError) as spawn:
            with self.assertRaises(OSError):
                services.launch(cli.parse(["wiki", "--wiki-port", "0"]))
            self.assertFalse(set(env).intersection(spawn.call_args.kwargs["env"]))

    def test_play_without_key_cannot_start_a_server(self):
        args = cli.parse(["play", "--task", "测试"])
        with patch.object(game, "prepare") as prepare, self.assertRaisesRegex(SystemExit, "DEEPSEEK_API_KEY"):
            game.play(args, game.EXE, "")
        prepare.assert_not_called()

    def test_command_alias(self):
        args = [sys.executable, "-S", "-m", "faiWiki", "query", "铁板", "--kind", "生产设备", "--json"]
        result = json.loads(subprocess.check_output(args, cwd=game.ROOT, env=dict(os.environ, PYTHONUTF8="1")))
        self.assertEqual(result["seed"], "Iron plate")

    @unittest.skipUnless(os.name == "posix", "process group termination test uses POSIX signals")
    def test_clean_start_and_shutdown(self):
        # Use ephemeral ports and no proxy, site packages, game or model.
        args = [sys.executable, "-S", "-u", str(game.ROOT / "start.py"),
                "--view-port", "0", "--plan-port", "0", "--wiki-port", "0"]
        opener = build_opener(ProxyHandler({}))
        with tempfile.TemporaryDirectory() as directory, subprocess.Popen(
            args, cwd=directory, stdout=subprocess.PIPE, text=True, encoding="utf8",
            env=dict(os.environ, PYTHONUTF8="1"), start_new_session=True
        ) as proc:
            urls = []
            try:
                for _ in range(3):
                    line = proc.stdout.readline()
                    match = re.search(r"http://127[.]0[.]0[.]1:[0-9]+/", line)
                    self.assertIsNotNone(match, line)
                    urls.append(match[0])
                self.assertIn("Ctrl+C", proc.stdout.readline())

                def read(url):
                    with opener.open(url, timeout=10) as response:
                        self.assertEqual(response.status, 200)
                        return response.read()

                self.assertTrue(json.loads(read(urls[0] + "data"))["demo"])
                self.assertTrue(json.loads(read(urls[1] + "api/meta")))
                self.assertIn(b"Official Factorio Wiki", read(urls[2]))
                entry = json.loads(read(urls[2] + "api/query?q=Iron%20plate"))
                self.assertEqual(entry["seed"], "Iron plate")
                self.assertIn(b"<svg", read(urls[2].rstrip("/") + entry["nodes"][0]["icon"]))
            finally:
                proc.terminate()
                try:
                    proc.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    os.killpg(proc.pid, signal.SIGKILL)
                    raise
            self.assertEqual(proc.returncode, 0)
            for url in urls:
                port = int(url.rstrip("/").rsplit(":", 1)[1])
                with socket.socket() as sock:
                    self.assertNotEqual(sock.connect_ex(("127.0.0.1", port)), 0)
