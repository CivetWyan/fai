"""Independent native viewer and isolated freeplay creation. No personal player data."""
import json
import os
import subprocess
import zipfile
from pathlib import Path

from faiThink.config import ROOT
from faiThink.studio import CAMERA, PLAYER, SLOTS

HERE = Path(__file__).parent
HOME = ROOT / "run" / "studio"
VIEW = HOME / "viewer"
MAP = ROOT / "run" / "tests" / "stream"


def create_map(folder, seed=None):
    # Only add the camera to a *new* local map. Never rewrite a running save.
    from faiThink.tests.ingame.server import docker, IMAGE
    if folder.resolve() not in {(MAP.parent / name).resolve() for name, _ in SLOTS.values()} | {MAP.resolve()}:
        raise ValueError("只能创建独立直播存档")
    saves = folder / "saves"
    saves.mkdir(exist_ok=True, parents=True)
    if any(saves.glob("*.zip")):
        if seed is not None:
            raise ValueError("已有存档不能改种子")
        return
    options = ["--map-gen-seed", str(seed)] if seed is not None else []
    docker("run", "--rm", "--network", "none", "-v", f"{folder}:/factorio",
           "--entrypoint", "/opt/factorio/bin/x64/factorio", IMAGE,
           "--create", "/factorio/think.zip", *options)
    new = saves / "think.tmp"
    script = (HERE / "camera.lua").read_bytes()
    with zipfile.ZipFile(folder / "think.zip") as src, zipfile.ZipFile(new, "w") as dst:
        if "think/control.lua" not in src.namelist():
            raise RuntimeError("新建地图缺少自由游戏脚本")
        for item in src.infolist():
            data = src.read(item)
            if item.filename == "think/control.lua":
                data += b"\n" + script + b"\n"
            dst.writestr(item, data)
    new.replace(saves / "think.zip")


def executable():
    paths = [Path(os.environ["FACTORIO_EXE"])] if os.environ.get("FACTORIO_EXE") else []
    return next((p for p in paths if p.name.lower() == "factorio.exe" and p.is_file()), None)


def launch(size="1920x1080", audio=True, port=PLAYER["port"]):
    exe = executable()
    if not exe:
        raise FileNotFoundError("请通过 FACTORIO_EXE 指定游戏程序")
    if size not in ("1280x720", "1600x900", "1920x1080", "2560x1440"):
        raise ValueError("分辨率无效")
    (VIEW/"mods").mkdir(exist_ok=True, parents=True)
    config = VIEW / "config.ini"
    if not config.exists():
        config.write_text(f"""[path]
read-data=__PATH__system-read-data__
write-data={VIEW.as_posix()}
[other]
enable-blueprint-storage-cloud-sync=false
bypass-library-sync=true
[interface]
show-tips-and-tricks-notifications=false
[graphics]
graphics-quality=high
full-screen=false
halt-rendering-when-minimized=false
[sound]
master-volume=0.25
""", encoding="utf-8")
    data = VIEW / "player-data.json"
    if not data.exists():
        data.write_text(json.dumps({"service-username": CAMERA}), encoding="utf-8")
    env = {k:v for k,v in os.environ.items() if k.upper() != "DEEPSEEK_API_KEY"}
    if len(exe.parents) > 4 and (exe.parents[4]/"appmanifest_427520.acf").is_file():
        env["SteamAppId"] = "427520"
    return subprocess.Popen([str(exe), "--config", str(config), "--mod-directory", str(VIEW/"mods"),
                             "--window-size", size, "--mp-connect", f"127.0.0.1:{port}",
                             "--nogamepad", *([] if audio else ["--disable-audio"])],
                            cwd=exe.parent, env=env, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                            stderr=subprocess.DEVNULL)
