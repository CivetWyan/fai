"""Local, capture-friendly 1080p window. Never connects to Bilibili or reads its account."""
import hashlib
import json
import mmap
import os
import re
import secrets
import struct
import subprocess
import threading
import time
from pathlib import Path

from faiThink.studio.camera import HERE, HOME
from faiThink.studio.feed import clean

TITLE = "faiThink Live"
NAME = "faiThinkLive.exe"
HEADER = 4096
SLOT = 1920 * 1080 * 4
SIZE = HEADER + 2 * SLOT
STATE = {"idle":"等待入场", "server":"正在准备地图", "joining":"机器人正在入场",
         "loading":"正在连接观战镜头", "playing":"自主游玩", "paused":"已暂停",
         "lost":"等待镜头重连", "stopping":"正在保存进度", "ended":"本场已结束", "error":"等待重新连接"}
WORDS = {
    "gun-turret":"机枪炮塔","stone-wall":"石墙","repair-pack":"修理包","submachine-gun":"冲锋枪",
    "light-armor":"轻甲","heavy-armor":"重甲","firearm-magazine":"弹匣","raw-fish":"生鱼",
    "military":"军事学","military-2":"军事学 2","physical-projectile-damage-1":"实体弹药伤害 1",
    "physical-projectile-damage-2":"实体弹药伤害 2","weapon-shooting-speed-1":"武器射速 1",
    "weapon-shooting-speed-2":"武器射速 2","repair":"修理","catch_fish":"捕鱼","select_gun":"切换武器",
    "iron-plate":"铁板", "copper-plate":"铜板", "steel-plate":"钢材", "iron-ore":"铁矿石",
    "copper-ore":"铜矿石", "coal":"煤炭", "stone":"石头", "wood":"木材", "stone-furnace":"石炉",
    "burner-mining-drill":"热能采矿机", "electric-mining-drill":"电力采矿机",
    "iron-gear-wheel":"铁齿轮", "transport-belt":"传送带", "underground-belt":"地下传送带",
    "inserter":"机械臂", "copper-cable":"铜线", "electronic-circuit":"电子电路",
    "small-electric-pole":"小型电线杆", "pipe":"管道", "wooden-chest":"木箱",
    "steam-power":"蒸汽动力", "steam-engine":"蒸汽机", "assembling-machine-1":"组装机 1",
    "automation-science-pack":"红瓶", "logistic-science-pack":"绿瓶", "chemical-science-pack":"蓝瓶",
    "automation":"自动化", "logistics":"物流学", "electronics":"电子学", "lab":"实验室",
    "nauvis":"新地星", "fulgora":"雷神星", "vulcanus":"祝融星", "gleba":"句芒星", "aquilo":"玄冥星",
}


def label(value):
    ore = {"iron-ore":"铁矿", "copper-ore":"铜矿", "stone":"采石场", "coal":"煤矿"}
    text = re.sub(r"starter-([a-z-]+)-(\d+)",
                  lambda m: ore.get(m[1], m[1])+" "+m[2], clean(value, 70))
    return re.sub(r"[a-z][a-z0-9_-]*", lambda m: WORDS.get(m[0], m[0]), text)


def program(state, hud):
    """Explicit public fields. No user names, model text, notes, logs or controls."""
    phase = state["phase"]
    p = state.get("player", {})
    stage = p.get("stage") or {}
    goal = label(stage.get("goal"))
    if b:=p.get("bus"):
        goal=f"总线已安装 {b['placed']} / {b['total']} 件 · {b['done']} / {b['sections']} 段"
    action = label((p.get("action") or {}).get("reason")) or label(p.get("waiting")) or "规划下一步"
    if p.get("defending") and (report:=p.get("defense")):
        source=report.get("source")
        attack=report.get("attack")
        parts=["基地防御"]
        if attack:
            parts.append(f"受袭 {attack['waves']} 波，损失 {attack['lost']} 处")
        if source and source["pollution"]:
            parts.append(f"虫巢所在区块污染 {source['pollution']}")
        elif source:
            parts.append("侦察疑似虫巢")
        else:
            parts.append("巡查与补给")
        goal=" · ".join(parts)
    if phase == "paused":
        action = "工作暂停中"
    if (state.get("age") or 0) > 6 or p.get("connected") is False:
        action = "正在同步游戏状态"
    secs = int(state.get("elapsed", 0))
    live = bool(phase in ("playing", "paused") and p.get("cameras")
                and not state["video"].get("error") and state["video"].get("alive"))
    status = STATE.get(phase, "等待入场")
    if phase in ("playing", "paused") and not live:
        status = "等待游戏画面"
    return dict(
        status=status, hud=bool(hud), paused=phase == "paused", live=live,
        surface=label(p.get("surface")), stage=clean(stage.get("id"), 8),
        title=label(stage.get("name")), action=action, goal=goal,
        clock=f"{secs//3600:02}:{secs//60%60:02}:{secs%60:02}")


def compile_window():
    if os.name != "nt":
        raise ValueError("直播姬输出窗口需要 Windows")
    root = Path(os.environ["WINDIR"]) / "Microsoft.NET"
    csc = next((root/v/"v4.0.30319/csc.exe" for v in ("Framework64", "Framework")
                if (root/v/"v4.0.30319/csc.exe").is_file()), None)
    if not csc:
        raise ValueError("缺少 Windows .NET Framework 4 编译器")
    target = HOME / "bili"
    target.mkdir(parents=True, exist_ok=True)
    source = HERE / "BiliWindow.cs"
    exe, stamp = target / NAME, target / "build.sha256"
    def digest():
        return hashlib.sha256(source.read_bytes() + exe.read_bytes()).hexdigest()
    if exe.is_file() and stamp.is_file() and stamp.read_text() == digest():
        return exe
    try:
        build = subprocess.run([str(csc), "/nologo", "/optimize+", "/target:winexe", "/codepage:65001",
                                "/reference:System.Drawing.dll", "/reference:System.Windows.Forms.dll",
                                "/reference:System.Web.Extensions.dll", "/out:"+str(exe), str(source)],
                               cwd=target, capture_output=True, timeout=30)
    except subprocess.TimeoutExpired:
        raise ValueError("编译直播姬窗口超时，请重新打开") from None
    if build.returncode:
        (target / "build.log").write_bytes(build.stdout+build.stderr)
        raise ValueError("输出窗口编译失败，请查看 run/studio/bili/build.log")
    stamp.write_text(digest())
    return exe


class Broadcast:
    """A named mapping per child. Publish the last complete BGRA frame once, before JPEG."""
    def __init__(self, app):
        self.app = app
        self.lock = threading.RLock()
        self.child = self.mapping = None
        self.hud = True
        self.index = 0

    @property
    def active(self):
        child = self.child
        return child is not None and child.poll() is None and self.mapping is not None

    def status(self):
        with self.lock:
            return dict(active=self.active, hud=self.hud, title=TITLE, exe=NAME)

    def open(self, hud=True):
        if type(hud) is not bool:
            raise ValueError("请选择是否显示 AI 字幕")
        with self.lock:
            self.hud = hud
            if self.active:
                return self.status()
            self.close()
            exe = compile_window()
            tag = "Local\\faiThink-"+secrets.token_hex(16)
            mapping = mmap.mmap(-1, SIZE, tagname=tag, access=mmap.ACCESS_WRITE)
            try:
                env = {k:v for k,v in os.environ.items() if k.upper() != "DEEPSEEK_API_KEY"}
                child = subprocess.Popen([str(exe), tag, str(os.getpid())], cwd=HOME,
                                         stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                         stderr=subprocess.DEVNULL, env=env)
            except Exception:
                mapping.close()
                raise
            self.child, self.mapping = child, mapping
            self.index = 0
            threading.Thread(target=self.send_status, args=(child,), name="bili-status",daemon=True).start()
            return self.status()

    def send_status(self, child):
        number = 0
        while self.child is child and child.poll() is None:
            data = json.dumps(program(self.app.status(), self.hud), ensure_ascii=False,
                              separators=(",",":")).encode("utf-8")
            with self.lock:
                if self.child is not child or self.mapping is None:
                    return
                number += 1
                struct.pack_into("<I", self.mapping, 16, 2*number-1)
                self.mapping[32:32+len(data)] = data
                struct.pack_into("<I", self.mapping, 20, len(data))
                struct.pack_into("<I", self.mapping, 16, 2*number)
            time.sleep(.25)
        with self.lock:
            if self.child is child:
                self.close()

    def publish(self, pixels):
        height, width = pixels.shape[:2]
        if width > 1920 or height > 1080:
            import cv2
            scale = min(1920/width, 1080/height)
            width,height = int(scale*width),int(scale*height)
            pixels = cv2.resize(pixels,(width,height),interpolation=cv2.INTER_AREA)
        if pixels.shape != (height,width,4) or pixels.itemsize != 1 or not pixels.flags.c_contiguous:
            raise ValueError("无效游戏帧")
        with self.lock:
            if not self.active:
                return
            self.index += 1
            offset = HEADER + (self.index % 2)*SLOT
            self.mapping[offset:offset+pixels.nbytes] = memoryview(pixels).cast("B")
            struct.pack_into("<II",self.mapping,4,width,height)
            struct.pack_into("<I",self.mapping,0,self.index)

    def close(self):
        with self.lock:
            if self.mapping is not None:
                struct.pack_into("<I", self.mapping, 24, 1)
                if self.child and self.child.poll() is None:
                    try:
                        self.child.wait(timeout=2)
                    except subprocess.TimeoutExpired:
                        pass
                self.mapping.close()
                self.mapping = None
            self.child = None
