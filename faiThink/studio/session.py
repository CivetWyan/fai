"""Single-owner local game lifecycle. Viewers never acquire a player control lease."""
import asyncio
import logging
import os
import re
import shutil
import subprocess
import threading
import time
import traceback
from urllib.error import HTTPError

from faiThink.config import settings
from faiThink.control import read_request
from faiThink.core.blackboard import World
from faiThink.core.runtime import Runtime
from faiThink.core.session import control_lease
from faiThink.core.store import atomic_json, save_dir
from faiThink.io.faido import FaiDo
from faiThink.io.perception import Perception
from faiThink.llm.client import Client, KEY_FILE, credential
from faiThink.main import options
from faiThink.studio import PLAYER, SLOTS, camera, capture
from faiThink.studio.bili import Broadcast
from faiThink.studio.feed import StudioStore
from faiThink.studio.slots import clear_slot, exists, info
from faiThink.tests.ingame.server import server

LOG = logging.getLogger("studio")
RESOLUTIONS = ("1280x720", "1600x900", "1920x1080", "2560x1440")
GOALS = ("M1.6", "M2.3", "M2.5", "M3.5", "auto", "fulgora")


def setup():
    llm = settings()["llm"]
    return dict(factorio=bool(camera.executable()), docker=bool(shutil.which("docker")),
                key=bool(os.environ.get("DEEPSEEK_API_KEY") or KEY_FILE.is_file()),
                fast=llm["fast"], deep=llm["deep"],
                slots={k: info(k) for k in SLOTS})


def configuration(form):
    slot, goal = form.get("slot", "a"), form.get("goal", "auto")
    size = form.get("size", "1920x1080")
    if slot not in SLOTS or goal not in GOALS or size not in RESOLUTIONS:
        raise ValueError("检查存档、目标和分辨率")
    profile, port = SLOTS[slot]
    seed = form.get("seed")
    if seed is not None and (type(seed) is not int or not 0 <= seed <= 4294967295 or exists(slot)):
        raise ValueError("种子只用于新局，范围 0 到 4294967295")
    minutes = form.get("minutes", 0)
    if type(minutes) is not int or not 0 <= minutes <= 1440:
        raise ValueError("本次时长应为 0 到 1440 分钟")
    for field in ("llm", "audio", "pause"):
        if type(form.get(field, False)) is not bool:
            raise ValueError("开关参数错误")
    args, cfg = options([])
    cfg["server"].update(PLAYER, port=port)
    cfg["studio_camera"] = True
    cfg["social"].update(chat=False, share_chat_context=False)
    args.until = None if goal in ("auto","fulgora") else goal
    args.destination = "fulgora" if goal=="fulgora" else None
    args.minutes = minutes or None
    llm = cfg["llm"]
    llm.update(enabled=form.get("llm", False), base_url="https://api.deepseek.com")
    if llm["enabled"]:
        for k in ("fast", "deep"):
            value = form.get(k, llm[k])
            if not isinstance(value, str) or not re.fullmatch(r"deepseek-[a-zA-Z0-9_.-]{1,48}", value):
                raise ValueError("请输入有效的 DeepSeek 模型名")
            llm[k] = value
        key = form.get("key", "")
        if not isinstance(key, str) or (key and not re.fullmatch(r"sk-[A-Za-z0-9_-]{15,240}", key)):
            raise ValueError("密钥格式错误，请检查输入")
        if key:
            llm["session_key"] = key
        if not credential(llm):
            raise ValueError("未找到 DeepSeek 密钥，请输入或关闭模型辅助")
    params = dict(profile=profile, slot=slot, goal=goal, size=size, audio=form.get("audio", True),
                  pause=form.get("pause", False), llm=llm["enabled"], minutes=minutes, seed=seed)
    return args, cfg, params


def probe_model(form):
    """One explicit, bounded request. No saved game state, retry or response text."""
    _, cfg, _ = configuration(dict(llm=True, key=form.get("key", ""),
                                   fast=form.get("fast", settings()["llm"]["fast"])))
    model = cfg["llm"]
    client = Client(model, lambda _: None, {})
    payload = dict(model=model["fast"], stream=False, max_tokens=12,
                   thinking={"type":"disabled"}, messages=[{"role":"user","content":"只回复 OK"}])
    try:
        data = client._post(payload, 12)
        if not data["choices"][0]["message"]["content"].strip():
            raise ValueError
    except HTTPError as exc:
        raise ValueError(f"DeepSeek 返回 HTTP {exc.code}，请检查密钥、余额和模型名") from None
    except (OSError, TimeoutError):
        raise ValueError("请求超时或网络不可用，请检查连接") from None
    except (KeyError, TypeError, IndexError, ValueError, AttributeError):
        raise ValueError("模型未返回可用文本，请检查日常决策模型") from None
    finally:
        model.pop("session_key", None)
        client.key = None
    return {"ok": True}


class Studio:
    def __init__(self):
        self.lock = threading.RLock()
        self.thread = None
        self.clearing = None
        self.slot_changes = 0
        self.stop = threading.Event()
        self.finished = threading.Event()
        self.finished.set()
        self.phase, self.note = "idle", "准备开播"
        self.player = {}
        self.params = {}
        self.folder = self.viewer = None
        self.birth = self.elapsed = self.updated = 0
        self.bili = Broadcast(self)
        self.video = Video(self)
        self.enable = threading.Event()
        self.last_probe = float("-inf")

    def probe(self, form):
        with self.lock:
            if not self.finished.is_set():
                raise ValueError("连接测试仅在待开播时可用")
            if time.monotonic()-self.last_probe < 12:
                raise ValueError("请稍候再测试")
            self.last_probe = time.monotonic()
        return probe_model(form)

    def status(self):
        with self.lock:
            return dict(phase=self.phase, note=self.note, player=self.player, params=self.params,
                        running=not self.finished.is_set(), clearing=self.clearing, slotChanges=self.slot_changes,
                        age=round(time.monotonic()-self.updated, 1) if self.updated else None,
                        elapsed=int(time.monotonic()-self.birth) if not self.finished.is_set() else self.elapsed,
                        video=self.video.status())

    def update(self, phase, note):
        with self.lock:
            self.phase, self.note = phase, note

    def require_idle(self):
        if self.clearing:
            raise ValueError("正在清空存档，请稍候")
        if not self.finished.is_set():
            raise ValueError("上一场还未退出")
        if self.viewer and self.viewer.poll() is None:
            raise ValueError("上一个观战客户端正在退出，请稍后再试")

    def clear(self, form):
        slot = form.get("slot")
        if not isinstance(slot, str) or slot not in SLOTS or form.get("confirm") != slot:
            raise ValueError("请确认要清空的档位")
        with self.lock:
            self.require_idle()
            self.clearing = slot
        try:
            backup = clear_slot(slot, form.get("revision"))
            with self.lock:
                if self.params.get("slot") == slot:
                    self.player, self.params = {}, {}
                    self.elapsed = self.updated = 0
                    self.video.reset()
                    self.update("idle", "准备开播")
                self.slot_changes += 1
            return dict(ok=True, backup=backup)
        finally:
            with self.lock:
                self.clearing = None

    def start(self, form):
        with self.lock:
            self.require_idle()
            args, cfg, params = configuration(form)
            if not camera.executable():
                raise ValueError("未找到原版客户端，请设置 FACTORIO_EXE 后重启直播台")
            self.stop.clear()
            self.finished.clear()
            self.enable.clear()
            self.video.reset()
            self.player, self.params, self.folder = {}, params, None
            self.birth, self.updated = time.monotonic(), 0
            self.update("server", "正在准备本机存档")
            self.thread = threading.Thread(target=self.run, args=(args, cfg), name="ThinkLive")
            self.thread.start()

    def command(self, name):
        with self.lock:
            if self.finished.is_set():
                raise ValueError("本场已结束")
            if name == "stop":
                self.stop.set()
                self.update("stopping", "正在保存进度并退出观战客户端")
            elif name in ("pause", "resume") and self.folder and not self.stop.is_set():
                if name == "resume":
                    if not self.player.get("cameras") or not self.viewer or self.viewer.poll() is not None:
                        raise ValueError("请等待观战客户端连接")
                    self.enable.set()
                else:
                    self.enable.clear()
                atomic_json(self.folder/"player.request", {"command": name})
            elif name == "camera" and self.folder and not self.stop.is_set():
                if self.viewer and self.viewer.poll() is None:
                    raise ValueError("观战窗口已在运行")
                self.launch()
            else:
                raise ValueError("当前阶段无法执行该操作")

    def launch(self):
        p = self.params
        self.viewer = camera.launch(p["size"], p["audio"], SLOTS[p["slot"]][1])
        self.launched_at = time.monotonic()
        self.video.reset()

    def run(self, args, cfg):
        failure = None
        try:
            with control_lease(PLAYER["ctl"]):
                server(self.params["profile"], seed=self.params["seed"])
                if not self.stop.is_set():
                    self.update("joining", "机器人正在连接游戏和本地镜像")
                    asyncio.run(self.play(args, cfg))
        except (Exception, SystemExit) as exc:
            frames = traceback.extract_tb(exc.__traceback__)[-5:]
            LOG.error("Studio failure in %s (%s) %s", self.phase, type(exc).__name__,
                      " > ".join(f"{f.name}:{f.lineno}" for f in frames))
            failure = {"server":"检查 Docker Desktop 是否已启动、游戏镜像与端口是否可用",
                       "joining":"连接失败，请检查 faiDo、镜像和控制端口 47940",
                       "loading":"无法打开游戏，请检查 Steam 和独立观战配置"}.get(
                           self.phase, "游戏连接或调度中断，进度已写入本地记录")
            if isinstance(exc, RuntimeError) and "占用" in str(exc):
                failure = "控制端口 47940 已占用，未接管已有角色"
        finally:
            cfg["llm"].pop("session_key", None)
            self.update("stopping", "正在关闭本场独立观战窗口")
            if self.viewer and self.viewer.poll() is None:
                try:
                    for _ in range(10):
                        capture.request_close(self.viewer)
                        try:
                            self.viewer.wait(timeout=2)
                            break
                        except subprocess.TimeoutExpired:
                            pass
                    if self.viewer.poll() is None:
                        failure = "请关闭本场观战窗口，机器人已停止"
                except OSError:
                    failure = "请检查本场观战窗口是否退出"
            with self.lock:
                self.video.reset()
                self.elapsed = int(time.monotonic()-self.birth)
                self.folder = None
                reached = args.until and args.until in self.player.get("finished", [])
                self.update("error" if failure else "ended", failure or
                            ("已达到 " + args.until if reached else "本场结束 · 已保留存档"))
                self.finished.set()

    async def play(self, args, cfg):
        client = FaiDo(cfg["server"])
        if await asyncio.to_thread(client.hp.alive):
            raise RuntimeError("控制端口已占用")
        try:
            status = await client.ensure_running()
            if self.stop.is_set():
                return
            folder = save_dir(cfg["server"], status["server_tick"])
            with StudioStore(folder) as store:
                wm = World(cfg, store.load())
                perception = Perception(client, wm)
                await perception.start()
                if self.stop.is_set():
                    return
                # A queued resume from a previous, interrupted broadcast must
                # not bypass the initial wait for this session's spectator.
                read_request(folder)
                wm.mem["paused"] = True
                self.update("loading", "正在启动原版观战客户端")
                self.launch()
                self.folder = folder
                runtime = Runtime(perception, store, args)
                task = asyncio.create_task(runtime.run())
                opened = False
                try:
                    while not task.done() and not self.stop.is_set():
                        try:
                            snapshot = store.public(runtime)
                        except MemoryError:
                            self.update("loading", "内存不足，等待刷新游戏状态")
                            await asyncio.sleep(1)
                            continue
                        with self.lock:
                            self.player, self.updated = snapshot, time.monotonic()
                        viewer_alive = self.viewer.poll() is None
                        if not opened and snapshot["cameras"] and viewer_alive:
                            opened = True
                            if not self.params["pause"]:
                                self.command("resume")
                        if not viewer_alive or (not snapshot["cameras"] and time.monotonic()-self.launched_at > 100):
                            if self.enable.is_set() and not snapshot["paused"]:
                                self.command("pause")
                            self.update("lost", "观战客户端未连接，可重新打开镜头")
                        elif not snapshot["cameras"]:
                            if opened and self.enable.is_set() and not snapshot["paused"]:
                                self.command("pause")
                            self.update("loading", "正在载入原版场景，等待观战角色")
                        elif runtime.recovering:
                            self.update("loading", "内存不足，正在从检查点恢复")
                        elif snapshot["paused"]:
                            self.update("paused", "已暂停普通工作 · 保留紧急避险")
                        else:
                            self.update("playing", "自主游玩中")
                        await asyncio.sleep(.35)
                    if not task.done():
                        runtime.cancel.set()
                        runtime.wake.set()
                        if runtime.executor.active:
                            try:
                                await asyncio.wait_for(runtime.executor.cancel("结束直播"), 5)
                            except (OSError, TimeoutError):
                                pass
                        await asyncio.wait({task}, timeout=6)
                    if task.done():
                        await task
                finally:
                    if not task.done():
                        task.cancel()
                        await asyncio.gather(task, return_exceptions=True)
                    self.player = store.public(runtime)
        finally:
            if client.started:
                await client.status()
                await client.send("stop", "stop", {}, 5)


class Video:
    """One encoder for all local viewers. No capture outside an active spectator session."""
    def __init__(self, studio):
        self.studio = studio
        self.cv = threading.Condition()
        self.serial = 0
        self.reset()
        threading.Thread(target=self.loop, name="camera", daemon=True).start()

    def reset(self):
        with self.cv:
            self.buf = self.size = None
            self.error = ""
            self.seen = self.fps = self.when = 0
            self.serial += 1
            self.cv.notify_all()

    def status(self):
        proc = self.studio.viewer
        return dict(alive=bool(proc and proc.poll() is None), size=self.size, fps=self.fps,
                    error=self.error, ready=bool(self.buf and time.monotonic()-self.when < 3))

    def next(self, previous):
        with self.cv:
            self.seen = time.monotonic()
            self.cv.notify_all()
            self.cv.wait_for(lambda: self.serial != previous and self.buf, timeout=2)
            return self.serial, self.buf

    def loop(self):
        start, count = time.monotonic(), 0
        while True:
            before = time.monotonic()
            s = self.studio
            native = s.bili.active
            with self.cv:
                jpeg = self.seen > 0 and before-self.seen <= 3
                if not jpeg and not native:
                    self.fps = 0
                    self.cv.wait(timeout=1)
                    continue
            proc = s.viewer
            if s.phase not in ("playing", "paused") or not s.player.get("cameras"):
                time.sleep(.15)
                continue
            try:
                buf, size = capture.frame(proc, s.bili.publish if native else None, jpeg)
                count += 1
                with self.cv:
                    if s.viewer is not proc or s.stop.is_set():
                        continue
                    self.serial += 1
                    self.buf, self.size, self.when, self.error = buf, size, time.monotonic(), ""
                    if self.when - start > 1:
                        self.fps = round(count / (self.when-start))
                        start, count = self.when, 0
                    self.cv.notify_all()
                target = 30 if native and not jpeg else 24
                time.sleep(max(.001, 1/target - (time.monotonic()-before)))
            except Exception as exc:
                self.error = str(exc) if isinstance(exc, RuntimeError) else "请检查 OpenCV 与游戏窗口"
                time.sleep(.5)
