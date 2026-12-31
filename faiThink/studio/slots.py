"""Reset only a dedicated Studio world and its matching ThinkLive memory."""
from datetime import datetime
import hashlib
import json
from pathlib import Path
import re
import subprocess
import tempfile

from faiThink.config import ROOT
from faiThink.core.session import control_lease
from faiThink.core.store import save_base
from faiThink.studio import PLAYER, SLOTS
from faiThink.tests.ingame.server import docker

RUN = ROOT / "run"


def paths(slot):
    if not isinstance(slot, str) or slot not in SLOTS:
        raise ValueError("请选择 A 档或 B 档")
    profile, port = SLOTS[slot]
    return RUN / "tests" / profile, save_base(dict(PLAYER, port=port), root=RUN)


def exists(slot):
    world, _ = paths(slot)
    return any((world / "saves").glob("*.zip"))


def info(slot):
    world, memory = paths(slot)
    saves = sorted((world / "saves").glob("*.zip"))
    # An old confirmation must never clear a new playthrough of the same slot.
    stamp = hashlib.sha256(slot.encode())
    populated = False
    for p in (world, memory, memory / "latest.json", *saves):
        try:
            stat = p.stat()
        except FileNotFoundError:
            continue
        populated = True
        stamp.update(f"{p.name}:{stat.st_ino}:{stat.st_mtime_ns}:{stat.st_size}".encode())
    return dict(saved=bool(saves), port=SLOTS[slot][1],
                revision=stamp.hexdigest() if populated else None)


def retire_server(world, port):
    """Only touch the exact dedicated container. A subsequent start must recreate it."""
    name = "fai-think-" + world.name
    cid = docker("container", "ls", "--all", "--no-trunc", "--filter", f"name=^/{name}$",
                 "--format", "{{.ID}}").stdout.strip()
    if not cid:
        return
    meta = json.loads(docker("container", "inspect", cid).stdout)[0]
    mounts = [m for m in meta["Mounts"] if m["Destination"] == "/factorio"]
    bindings = meta["HostConfig"]["PortBindings"].get("34197/udp")
    if (meta["Name"] != "/" + name or (meta["Config"].get("Labels") or {}).get("faiThink.local") != world.name
            or len(mounts) != 1 or mounts[0]["Type"] != "bind" or Path(mounts[0]["Source"]) != world
            or bindings != [{"HostIp":"127.0.0.1", "HostPort":str(port)}]):
        raise ValueError("直播服标记、端口或存档路径不匹配，已取消清空")
    if meta["State"]["Running"]:
        online = docker("exec", cid, "rcon", "/players online").stdout.strip()
        if not re.fullmatch(r"Online players \(0\):", online):
            raise ValueError("请先让所有玩家和观战角色退出该档，再清空")
        docker("stop", "-t", "60", cid)
    # No force and no volume deletion. The entire bind mount is backed up below.
    docker("container", "rm", cid)


def archive(slot, revision):
    world, memory = paths(slot)
    cleared = RUN / "cleared"
    for path in (world, memory, cleared):
        if path.resolve() != path or not path.is_relative_to(RUN) or (path.exists() and not path.is_dir()):
            raise ValueError("存档目录异常，已取消清空")
    if not revision or revision != info(slot)["revision"]:
        raise ValueError("存档已更新或已清空，请刷新页面后重新选择")
    try:
        retire_server(world, SLOTS[slot][1])
    except (OSError, subprocess.SubprocessError, json.JSONDecodeError, KeyError, IndexError, TypeError) as exc:
        raise ValueError("无法安全关闭对应直播服，请检查 Docker Desktop 后重试") from exc

    cleared.mkdir(exist_ok=True)
    prefix = world.name + datetime.now().strftime("-%Y%m%d-%H%M%S-")
    backup = Path(tempfile.mkdtemp(prefix=prefix, dir=cleared))
    # Keep both moves on the same drive. Never copy/delete a partially moved tree.
    try:
        if memory.exists():
            memory.rename(backup / "memory")
        if world.exists():
            world.rename(backup / "server")
    except OSError as exc:
        if (backup / "memory").exists():
            (backup / "memory").rename(memory)
        raise ValueError("存档仍被占用，请关闭相关程序后重试") from exc
    return backup.relative_to(RUN).as_posix()


def clear_slot(slot, revision):
    try:
        with control_lease(PLAYER["ctl"], RUN):
            return archive(slot, revision)
    except RuntimeError as exc:
        raise ValueError("另一个机器人正在使用直播档，请等它退出后再试") from exc
