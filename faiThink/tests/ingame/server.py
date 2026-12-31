"""Start or stop an isolated, loopback-only Space Age test server. Never touches fai-do-test."""
import argparse
import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT.parent / "faiDo" / "client"))
import nowin  # noqa: F401

IMAGE = "factoriotools/factorio:2.1.26"
PROFILES = {"sandbox": (34265, None), "trial": (34221, 27121), "campaign": (34222, None), "second": (34223, None),
            "varied": (34224, None), "orbital": (34225, 27125),
            "advice": (34226, None), "control": (34227, None),
            "expedition": (34228, 27128), "frontier": (34229, 27129),
            "crossing": (34230, 27130), "settlement": (34231, None),
            "storm": (34232, 27132), "garden": (34233, 27133),
            "ice": (34234, 27134), "edge": (34235, 27135),
            "thunder": (34236, 27136), "flora": (34237, 27137),
            "marathon": (34238, None), "bus": (34239, 27139), "stream": (34240, None),
            "live-a": (34241, None), "live-b": (34242, None),
            "recovery": (34243, None), "factory": (34244, None), "works": (34245, 27145),
            "builder": (34246, 27146), "passage": (34247, 27147), "passage-clean": (34248, 27148),
            "bastion": (34249, 27149)}
CAMERAS = {"live-a", "live-b", "stream"}
PREFLIGHT = {"crossing":"vulcanus","thunder":"fulgora","flora":"gleba"}


def docker(*args, check=True):
    return subprocess.run(["docker", *args], check=check, text=True, encoding="utf-8",
                          errors="replace", capture_output=True, timeout=120)


def server(profile, stop=False, seed=None):
    name = "fai-think-" + profile
    udp, admin = PROFILES[profile]
    folder = ROOT / "run" / "tests" / profile
    marker = f"faiThink.local={profile}"
    found = docker("container", "inspect", name, check=False)
    if found.returncode == 0:
        info = json.loads(found.stdout)[0]
        if info["Config"]["Labels"].get("faiThink.local") != profile:
            raise SystemExit(f"Refusing to control unrelated container {name}")
        if profile == "sandbox":
            mounts = [m["Source"] for m in info["Mounts"] if m["Destination"] == "/factorio"]
            expected = {"34197/udp": [{"HostIp": "127.0.0.1", "HostPort": str(udp)}]}
            if mounts != [str(folder)] or info["HostConfig"]["PortBindings"] != expected:
                raise SystemExit("已有同名容器属于另一个工作区或端口配置不同。")
            if not stop and info["State"]["Running"]:
                raise SystemExit("该练习服已在运行，拒绝接管。")
        if stop:
            docker("stop", "-t", "60", name)
            return
        if seed is not None:
            raise SystemExit("A seed can only be set on the first run of a new profile.")
        if not info["State"]["Running"]:
            docker("start", name)
    elif stop:
        return
    else:
        if profile in ("recovery","passage","passage-clean") and (seed is not None or not (folder/"saves"/"think.zip").is_file()):
            raise ValueError("恢复测试必须使用独立复制的 think.zip")
        if profile in PREFLIGHT:
            source = folder.parent/"flight-baselines"/"think-before-trial.zip"
            if not source.is_file() or seed is not None:
                raise ValueError("航线试验只接受起飞前单独复制的试航存档")
            target = folder/"saves"/"think.zip"
            target.parent.mkdir(parents=True,exist_ok=True)
            if not target.exists():
                shutil.copyfile(source,target)
        config = folder / "config"
        config.mkdir(parents=True, exist_ok=True)
        settings = dict(name=name, description="Private integration test",
                        visibility=dict(public=False, lan=False), require_user_verification=False,
                        auto_pause=profile!="works", autosave_interval=5, autosave_slots=3,
                        allow_commands="admins-only" if admin else "false")
        (config / "server-settings.json").write_text(json.dumps(settings), encoding="utf-8")
        if seed is not None or profile in ("settlement","factory","builder"):
            world = {"peaceful_mode":profile in ("settlement","factory","builder")}
            if seed is not None:
                world["seed"] = seed
            (config / "map-gen-settings.json").write_text(
                json.dumps(world), encoding="utf-8")
        if profile in CAMERAS:
            if not __package__:
                sys.path.insert(0, str(ROOT.parent))
            from faiThink.studio.camera import create_map
            create_map(folder, seed)
        ports = ["-p", f"127.0.0.1:{udp}:34197/udp"]
        if admin:
            ports.extend(["-p", f"127.0.0.1:{admin}:27015/tcp"])
        if profile == "sandbox":
            # Use a Linux filesystem for temporary map copies on shared host directories.
            ports.extend(["--tmpfs", "/factorio/temp:rw,mode=1777,size=1g"])
        if profile == "sandbox" and hasattr(os, "getuid") and os.getuid() != 0:
            ports.extend(["-e", f"PUID={os.getuid()}", "-e", "PGID=1000"])
        docker("run", "-d", "--name", name, "--label", marker, *ports,
               "-e", "DLC_SPACE_AGE=true", "-e", "GENERATE_NEW_SAVE="+("false" if profile in PREFLIGHT or profile in CAMERAS or profile in ("recovery","passage","passage-clean") else "true"),
               "-e", "SAVE_NAME=think", "-e", "LOAD_LATEST_SAVE=true",
               "-v", f"{folder}:/factorio", IMAGE)
    for _ in range(60):
        state = json.loads(docker("inspect", name).stdout)[0]["State"]
        if not state["Running"]:
            raise RuntimeError(f"{name} stopped. Check docker logs {name}")
        log = docker("logs", "--since", state["StartedAt"], name)
        if "to(InGame)" in log.stdout + log.stderr:
            print(f"{name} ready at 127.0.0.1:{udp}")
            return
        time.sleep(1)
    raise TimeoutError(name)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("profile", choices=PROFILES)
    parser.add_argument("--stop", action="store_true")
    parser.add_argument("--seed", type=int)
    args = parser.parse_args()
    try:
        server(args.profile, args.stop, args.seed)
    except subprocess.CalledProcessError as exc:
        raise SystemExit(exc.stderr)
