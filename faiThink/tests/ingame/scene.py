"""T2 setup and independent verification only. Bound to labelled private fixtures."""
import argparse
import json
import sys
from pathlib import Path

from server import PREFLIGHT, PROFILES, ROOT, docker

sys.path.insert(0, str(ROOT.parent / "faiDo" / "client"))
import rcon_admin


def run(scene, crossing=False, replay=None):
    if (crossing or replay) and not scene.startswith("ship-"):
        raise ValueError("只允许在试航副本上运行飞船场景")
    domain = scene.partition("-")[0]
    if replay and replay not in PREFLIGHT:
        raise ValueError("未知试航副本")
    profile = replay or (domain if domain in ("storm","garden","ice","edge","bus","builder") else
               "crossing" if crossing else "orbital" if scene.startswith("orbit-") else
               "expedition" if scene.startswith("ship-") else
               "frontier" if scene.startswith("planet-") else "trial")
    info = json.loads(docker("inspect", "fai-think-" + profile).stdout)[0]
    port = PROFILES[profile][1]
    mapping = info["NetworkSettings"]["Ports"]["27015/tcp"]
    if (info["Config"]["Labels"].get("faiThink.local") != profile
            or mapping != [{"HostIp": "127.0.0.1", "HostPort": str(port)}]):
        raise RuntimeError("只允许连接隔离试验服")
    password = (ROOT / "run" / "tests" / profile / "config/rconpw").read_text().strip()
    code = (Path(__file__).parent / "scenes" / (scene + ".lua")).read_text(encoding="utf-8")
    print(rcon_admin.cmd("/sc " + " ".join(code.splitlines()), port=port, pw=password))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("scene", choices=[p.stem for p in (Path(__file__).parent / "scenes").glob("*.lua")])
    parser.add_argument("--crossing",action="store_true")
    parser.add_argument("--replay",choices=PREFLIGHT)
    args = parser.parse_args()
    run(args.scene,args.crossing,args.replay)
