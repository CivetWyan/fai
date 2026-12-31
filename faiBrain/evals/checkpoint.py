"""停服后运行 python -m faiBrain.evals.checkpoint {save,clone,list}。

检查点位于 faiThink/run/checkpoints。克隆沿用 Mac.player 的地图和记忆布局，
用 profile(档名) 获取服务器目录、连接参数和记忆根目录。tick 来自 AI 快照。
"""
import argparse
from contextlib import closing, contextmanager
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import socket
import sqlite3
import subprocess
import sys
from tempfile import TemporaryDirectory
import zipfile

if not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from faiThink.Mac import player


RUN = player.ROOT / "faiThink/run"
SLOTS = RUN / "tests"
CHECKPOINTS = RUN / "checkpoints"
PORTS = range(34300, 35000)
CONTROL_OFFSET = 48000 - PORTS.start
MAP = "saves/think.zip"
MEMORY = "world.sqlite"
PROFILE = "brain-profile.json"
SETTINGS = "config/server-settings.json"
GENERATION = "config/map-gen-settings.json"
EXTRAS = (GENERATION, "config/map-settings.json", "mods/mod-list.json")


def read(path):
    return json.loads(path.read_text(encoding="utf-8"))


def write(path, data):
    with path.open("x", encoding="utf-8") as stream:
        json.dump(data, stream, ensure_ascii=False, indent=2)
        stream.write("\n")


def component(value):
    if not isinstance(value, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,63}", value):
        raise ValueError("名称应以字母或数字开头，只能包含字母、数字、下划线和短横线")
    return value


def new_path(parent, name):
    dest = parent / component(name)
    if name in player.CASES or os.path.lexists(dest):
        raise ValueError(f"名称已占用：{name}")
    return dest


@contextmanager
def stopped():
    # 与 Mac.player.run 互斥，整个校验和复制期间持锁。
    RUN.mkdir(parents=True, exist_ok=True)
    with (RUN / "mac-run.lock").open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise RuntimeError("档位正在使用，请先结束会话") from None
        if player.docker("ps", "-q", "--filter", "name=^/fai-think-"):
            raise RuntimeError("请先停止游戏服务器")
        yield


def profile(slot):
    folder = SLOTS / component(slot)
    if slot.lower() in ("live-a", "live-b") or folder.resolve() != folder:
        raise ValueError("禁止操作正式档或链接目录")
    if slot in player.CASES:
        port, name, ctl = player.CASES[slot]
    else:
        info = read(folder / PROFILE)
        port, name, ctl = info["port"], component(info["name"]), info["ctl"]
        if info["slot"] != slot or port not in PORTS or ctl != port + CONTROL_OFFSET:
            raise ValueError("克隆档端口配置无效")
    server = dict(host="127.0.0.1", port=port, name=name, ctl=ctl)
    return folder, server, player.save_base(server)


def available(port, ctl):
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as game, socket.socket() as control:
        try:
            game.bind(("127.0.0.1", port))
            control.bind(("127.0.0.1", ctl))
        except OSError:
            return False
    return True


def allocate(name):
    for port in PORTS:
        ctl = port + CONTROL_OFFSET
        server = dict(host="127.0.0.1", port=port, name=name, ctl=ctl)
        base = player.save_base(server)
        if not os.path.lexists(base.parents[1]) and available(port, ctl):
            return server, base
    raise RuntimeError("没有可用的新档端口")


def sha256(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def copy(src, dst, expected=None):
    if not src.is_file() or src.resolve() != src:
        raise ValueError(f"文件缺失或为链接：{src.name}")
    dst.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(src, dst)
    digest = sha256(dst)
    if digest != (expected if expected is not None else sha256(src)):
        raise ValueError(f"SHA-256 校验失败：{src.name}")
    return digest


def snapshot_tick(memory):
    # 只读已关闭的主库，不在原档创建或改写 SQLite 共享内存文件。
    with closing(sqlite3.connect(memory.as_uri() + "?mode=ro&immutable=1", uri=True)) as db:
        if db.execute("PRAGMA quick_check").fetchall() != [("ok",)]:
            raise ValueError("记忆库校验失败")
        row = db.execute("SELECT data FROM snapshot WHERE id=1").fetchone()
        if not row:
            raise ValueError("缺少记忆快照")
        return json.loads(row[0])["tick"]


def save(name, slot):
    dest = new_path(CHECKPOINTS, name)
    folder, server, base = profile(slot)
    if not available(server["port"], server["ctl"]):
        raise RuntimeError("来源档端口正在使用")
    maps = list((folder / "saves").glob("*.zip"))
    if not maps or any(p.name.endswith(".tmp.zip") for p in maps):
        raise ValueError("地图缺失或尚未写完")
    game = max(maps, key=lambda p: p.stat().st_mtime_ns)
    session = player.latest(base)
    if session.parent != base or session.resolve() != session:
        raise ValueError("记忆目录无效")
    memory = session / MEMORY
    for suffix in ("-wal", "-journal"):
        log = session / (MEMORY + suffix)
        if log.exists() and log.stat().st_size:
            raise ValueError("记忆库仍有未合并日志，请先正常关闭")

    config = read(folder / SETTINGS)
    if any(config.get("visibility", {}).get(key, True) for key in ("lan", "public")):
        raise ValueError("只允许关闭公网和局域网发现的本地档")
    # 仅保留本地服务器设置，不带出 RCON 密码、账号或玩家数据。
    keys = ("visibility", "require_user_verification", "auto_pause",
            "autosave_interval", "autosave_slots", "allow_commands")
    CHECKPOINTS.mkdir(exist_ok=True)
    with TemporaryDirectory(dir=RUN) as tmp:
        root = Path(tmp) / "checkpoint"
        hashes = {MAP: copy(game, root / MAP)}
        with zipfile.ZipFile(root / MAP) as archive:
            if archive.testzip() is not None:
                raise ValueError("地图校验失败")
        hashes[MEMORY] = copy(memory, root / MEMORY)
        for path in EXTRAS:
            if path == GENERATION or (folder / path).is_file():
                hashes[path] = copy(folder / path, root / path)
        write(root / SETTINGS, {"name": "fai-local", **{k: config[k] for k in keys if k in config}})
        hashes[SETTINGS] = sha256(root / SETTINGS)
        seed = read(root / GENERATION)["seed"]
        if type(seed) is not int:
            raise ValueError("来源档缺少有效种子")
        meta = dict(name=name, source=slot, map=game.name, player=server["name"],
                    session=component(session.name), seed=seed, tick=snapshot_tick(root / MEMORY),
                    git=subprocess.check_output(["git", "rev-parse", "HEAD"],
                                                cwd=player.ROOT, text=True).strip(),
                    sha256=hashes)
        write(root / "manifest.json", meta)
        root.rename(dest)
    return meta


def clone(name, slot):
    dest = new_path(SLOTS, slot)
    if player.docker("ps", "-aq", "--filter", f"name=^/fai-think-{slot}$"):
        raise ValueError("目标容器已存在")
    root = CHECKPOINTS / component(name)
    meta = read(root / "manifest.json")
    hashes = meta["sha256"]
    if meta["name"] != name or not {MAP, MEMORY, GENERATION, SETTINGS} <= hashes.keys():
        raise ValueError("检查点清单无效")
    server, base = allocate(component(meta["player"]))
    session = component(meta["session"])
    with TemporaryDirectory(dir=RUN) as tmp:
        folder, brain = Path(tmp) / "server", Path(tmp) / "memory"
        for path in (MAP, MEMORY, SETTINGS, *EXTRAS):
            if path not in hashes:
                continue
            target = brain / session / MEMORY if path == MEMORY else folder / path
            copy(root / path, target, hashes[path])
        # Factorio 启动时要求有 description。原档的自由文本不进入检查点。
        settings = folder / SETTINGS
        settings.write_text(json.dumps({**read(settings), "description": ""}), encoding="utf-8")
        write(brain / "latest.json", {"dir": session})
        info = dict(slot=slot, checkpoint=name, **server)
        write(folder / PROFILE, info)
        # 先独占新端口的记忆目录，再发布地图。已有档位不会被复用。
        SLOTS.mkdir(exist_ok=True)
        base.parents[1].mkdir()
        base.parent.mkdir()
        brain.rename(base)
        folder.rename(dest)
    return info


def main():
    parser = argparse.ArgumentParser(description="停服复制地图和记忆")
    commands = parser.add_subparsers(dest="op", required=True)
    for op, help_text in (("save", "来源档"), ("clone", "新档")):
        cmd = commands.add_parser(op)
        cmd.add_argument("name", metavar="名称")
        cmd.add_argument("slot", metavar=help_text)
    commands.add_parser("list")
    args = parser.parse_args()
    try:
        with stopped():
            if args.op == "list":
                for path in sorted(CHECKPOINTS.glob("*/manifest.json")):
                    print(json.dumps(read(path), ensure_ascii=False))
            else:
                action = save if args.op == "save" else clone
                print(json.dumps(action(args.name, args.slot), ensure_ascii=False))
    except (OSError, RuntimeError, ValueError, KeyError, sqlite3.Error,
            zipfile.BadZipFile, subprocess.SubprocessError) as exc:
        parser.exit(1, f"检查点操作失败：{exc}\n")


if __name__ == "__main__":
    main()
