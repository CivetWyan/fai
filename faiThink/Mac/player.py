"""Bounded local runs. Keep each map, player and checkpoint paired."""
import argparse
from contextlib import contextmanager
import fcntl
import json
import os
from pathlib import Path
import signal
import socket
import sqlite3
import subprocess as sp
import sys
import tempfile
import time
import zipfile

from faiThink.control import request
from faiThink.core.store import latest, save_base
from faiThink.report import report

CASES = {
    "mini-check": (34263, "ThinkRoute", 47963),
    "longcheck": (34253, "ThinkRoute", 47953),
    "linecheck": (34252, "ThinkLive", 47952),
    "live-a": (34241, "ThinkLive", 47940),
    "live-b": (34242, "ThinkLive", 47940),
}
ROOT = Path(__file__).resolve().parents[2]
IMAGE = "factoriotools/factorio:2.1.26"
IMAGE_ID = "sha256:ef40c371eab42d6ca6ad8b17456933ef6e2e5df0123a0bf045c443b871f044a8"

def docker(*args, check=True):
    res = sp.run(["docker", *args], stdin=sp.DEVNULL, capture_output=True, text=True,
                 encoding="utf-8", errors="replace", timeout=130)
    if check and res.returncode:
        raise RuntimeError(res.stderr[-500:] or "Docker 命令失败")
    return res.stdout.strip()

def listening(port):
    try:
        with socket.create_connection(("127.0.0.1",port),timeout=1):
            return True
    except OSError:
        return False

def check_files(folder, base):
    saves = list((folder / "saves").glob("*.zip"))
    if not saves or any(f.name.endswith(".tmp.zip") for f in saves):
        raise ValueError("存档缺失或存在未写完的地图，请先核对")
    game = max(saves,key=lambda f:f.stat().st_mtime_ns)
    with zipfile.ZipFile(game) as z:
        if z.testzip() is not None:
            raise ValueError("地图校验失败")
    mem = latest(base) / "world.sqlite"
    if not mem.is_file() or mem.is_symlink():
        raise ValueError("记忆库缺失")
    db = sqlite3.connect(mem.resolve().as_uri()+"?mode=ro",uri=True)
    try:
        if db.execute("pragma quick_check").fetchall()!=[("ok",)]:
            raise ValueError("记忆库校验失败")
        state = json.loads(db.execute("select data from snapshot where id=1").fetchone()[0])
    finally:
        db.close()
    config=json.loads((folder/"config/server-settings.json").read_text())
    if any(config.get("visibility",{}).get(k,True) for k in ("public","lan")):
        raise ValueError("只允许运行已关闭公网和局域网发现的本地存档")
    print("地图",game.name,"记忆",mem.parent.name,"AI 帧",state["tick"])
    return game

def inspect_server(name, folder, port):
    records = json.loads(docker("inspect","--type","container",name))
    c=records[0]
    mounts=[m for m in c["Mounts"] if m["Destination"]=="/factorio"]
    ports=c["HostConfig"]["PortBindings"]
    if not (c["Image"]==IMAGE_ID and c["Config"]["Labels"].get("faiThink.local")==folder.name
            and len(mounts)==1 and mounts[0]["Source"]==str(folder)
            and ports=={"34197/udp":[{"HostIp":"127.0.0.1","HostPort":str(port)}]}
            and "DLC_SPACE_AGE=true" in c["Config"]["Env"]
            and "GENERATE_NEW_SAVE=false" in c["Config"]["Env"]
            and "LOAD_LATEST_SAVE=true" in c["Config"]["Env"]):
        raise ValueError("容器身份、挂载或端口与所选地图不符")
    return c

def ensure_server(folder, port):
    name="fai-think-"+folder.name
    if docker("image","inspect",IMAGE,"--format","{{.Id}}")!=IMAGE_ID:
        raise ValueError("请核对 Factorio 2.1.26 的镜像版本")
    if not docker("ps","-aq","--filter","name=^/"+name+"$"):
        docker("create","--name",name,"--label","faiThink.local="+folder.name,
               "-p",f"127.0.0.1:{port}:34197/udp","--mount",f"type=bind,source={folder},target=/factorio",
               "-e",f"PUID={os.getuid()}","-e",f"PGID={os.getgid()}","-e","DLC_SPACE_AGE=true","-e","GENERATE_NEW_SAVE=false",
               "-e","SAVE_NAME=think","-e","LOAD_LATEST_SAVE=true",IMAGE)
    c=inspect_server(name,folder,port)
    if c["State"]["Running"]:
        raise ValueError("所选容器已在运行，请检查现有会话")
    return c["Id"]

@contextmanager
def controller_snapshot(root=ROOT,*,llm=False):
    """Keep the running planner and its survey processes on one source revision.

    Only the Python package, local settings and planning tables are staged.
    The control lease and every checkpoint stay in the original run directory.
    """
    source=root/"faiThink"
    def read():
        files=[source/"config.toml",*source.glob("knowledge/*.json"),*source.glob("*.py")]
        for package in ("core","exec","io","llm","plan","planners","reflex","skills","social"):
            files.extend((source/package).rglob("*.py"))
        for pattern in ("*.py", "*.toml"):
            files.extend((root/"faiBrain").glob(pattern))
        return {p.relative_to(root):p.read_bytes() for p in files}
    with tempfile.TemporaryDirectory(prefix="fai-controller-") as tmp:
        path=Path(tmp)
        for _ in range(3):
            files=read()
            if files==read():
                break
        else:
            raise RuntimeError("控制器源文件正在连续变化，暂缓载入")
        for rel,content in files.items():
            dest=path/rel
            dest.parent.mkdir(exist_ok=True,parents=True)
            if dest.suffix==".py":
                compile(content,str(root/rel),"exec")
            dest.write_bytes(content)
        for rel in ("faiThink/run","faiDo","faiBuild"):
            (path/rel).symlink_to((root/rel).resolve(),target_is_directory=True)
        if (root/"faibuild.py").is_file():
            (path/"faibuild.py").write_bytes((root/"faibuild.py").read_bytes())
        if llm and (key:=root/"DeepseekAPIKEY.txt").is_file():
            # Only the ephemeral, private model session references the existing
            # key. No copied key, process argument or credential in a save.
            (path/key.name).symlink_to(key.resolve())
        yield path


def run(folder, server, base, minutes,*,llm=False,task=None):
    if not 0<minutes<float("inf"):
        raise ValueError("运行分钟数需为正数")
    if listening(server["ctl"]) or docker("ps","-q","--filter","name=^/fai-think-"):
        raise RuntimeError("已有活动游戏或控制器，请先结束原会话")
    game=check_files(folder,base)
    cid=ensure_server(folder,server["port"])
    abort=False
    def stop(*_):
        nonlocal abort
        abort=True
    for s in (signal.SIGINT,signal.SIGTERM,signal.SIGHUP):
        signal.signal(s,stop)
    with controller_snapshot(llm=llm or task is not None) as code:
        play(cid,game,folder,base,server,minutes,code,lambda:abort,llm=llm,task=task)


def play(cid,game,folder,base,server,minutes,code,stopping,*,llm=False,task=None):
    proc=None
    docker("start",cid)
    try:
        started=docker("inspect",cid,"--format","{{.State.StartedAt}}")
        for _ in range(90):
            log=sp.run(["docker","logs","--since",started,cid],capture_output=True,timeout=15)
            content=(log.stdout+log.stderr).decode(errors="replace")
            if "to(InGame)" in content:
                if "/saves/"+game.name not in content:
                    raise RuntimeError("实际载入地图与最新存档不一致，停止接入")
                break
            if stopping(): return
            if docker("inspect",cid,"--format","{{.State.Running}}")!="true":
                raise RuntimeError("游戏服务器提前退出")
            time.sleep(1)
        else:
            raise RuntimeError("游戏服务器未就绪")
        print("已载入",game.name,"，按 Ctrl+C 可提前保存退出。")
        if stopping(): return
        if isinstance(task, dict):
            # Pass the same validated content into the private controller snapshot.
            (code / "task.json").write_text(json.dumps(task, ensure_ascii=False), encoding="utf-8")
            goal = ["--task-file", "task.json"]
        else:
            goal=["--goal","brain","--task="+task] if task is not None else ["--goal","auto"]
        proc=sp.Popen([sys.executable,"-u","-m","faiThink","--server",f"127.0.0.1:{server['port']}",
                       "--name",server["name"],"--ctl",str(server["ctl"]),*goal,
                       "--minutes",str(minutes),*(["--llm"] if llm else [])], cwd=code, start_new_session=True)
        sent=False
        while proc.poll() is None:
            if stopping() and not sent:
                sent=bool(request(server,None,"stop").get("requested"))
            time.sleep(1)
        if proc.returncode:
            raise RuntimeError("控制器退出异常，请查看 faiDo/run 下的日志")
    finally:
        if proc and proc.poll() is None:
            request(server,None,"stop")
            proc.wait(timeout=150)
        stop_server(cid,server["ctl"])
        check_files(folder,base)

def stop_server(cid,ctl):
    for _ in range(30):
        if not listening(ctl):break
        time.sleep(1)
    if listening(ctl):
        raise RuntimeError("本地角色尚未退出，保留服务器以供核查")
    started=docker("inspect",cid,"--format","{{.State.StartedAt}}")
    docker("stop","--timeout","60",cid)
    tail=sp.run(["docker","logs","--since",started,"--tail","40",cid],capture_output=True,timeout=20)
    msg=(tail.stdout+tail.stderr).decode(errors="replace")
    for row in msg.splitlines():
        if any(k in row for k in ("Saving map","100.000000%","Goodbye")):print(row)
    if docker("inspect",cid,"--format","{{.State.ExitCode}}")!="0" or "Goodbye" not in msg or "Saving map" not in msg or "100.000000%" not in msg:
        raise RuntimeError("停服保存需要查看容器日志确认")

def resolve_profile(slot):
    if slot not in CASES:
        # Use the same slot, path and port checks as checkpoint save/clone.
        from faiBrain.evals.checkpoint import profile
        try:
            return profile(slot)
        except (FileNotFoundError, KeyError, TypeError, ValueError) as exc:
            raise ValueError(f"未知档位或克隆配置无效：{slot}") from exc
    port, name, ctl = CASES[slot]
    server = dict(host="127.0.0.1", port=port, name=name, ctl=ctl)
    return ROOT / "faiThink/run/tests" / slot, server, save_base(server)


def main():
    p=argparse.ArgumentParser()
    p.add_argument("op",choices=("run","status","stop","pause","resume","view","report","check"))
    p.add_argument("profile",default="mini-check",nargs="?",help="内置档位或检查点克隆档名")
    p.add_argument("--minutes",type=float,default=15)
    model=p.add_mutually_exclusive_group()
    model.add_argument("--llm",action="store_true",help="为本局启用 DeepSeek 游戏决策")
    model.add_argument("--task-file", type=Path, help="含 task 原文和固定 checks 的 JSON 文件")
    model.add_argument("--task",help="由 DeepSeek 自行规划执行的一句话任务")
    p.add_argument("--from-tick",type=int,default=0)
    a=p.parse_args()
    if a.task_file is not None:
        if a.op != "run":
            p.error("--task-file 仅用于 run")
        from faiBrain.agent import load_task
        try:
            a.task = load_task(a.task_file)
        except (OSError, ValueError) as exc:
            p.error(f"--task-file {exc}")
    elif a.task is not None and (a.op!="run" or not a.task.strip()):
        p.error("--task 仅用于 run，任务不能为空")
    folder,server,base=resolve_profile(a.profile)
    ctl=server["ctl"]
    if a.op=="run":
        (ROOT/"faiThink/run").mkdir(parents=True, exist_ok=True)
        with (ROOT/"faiThink/run/mac-run.lock").open("a") as f:
            fcntl.flock(f,fcntl.LOCK_EX|fcntl.LOCK_NB)
            if a.task is None:
                run(folder,server,base,a.minutes,llm=a.llm)
            else:
                run(folder,server,base,a.minutes,llm=a.llm,task=a.task)
    elif a.op=="check":
        check_files(folder,base)
    elif a.op=="view":
        os.environ["HP_CTL"]=str(ctl)
        os.execv(sys.executable,[sys.executable,"-u",str(ROOT/"faiView/view.py")])
    elif a.op=="report":
        print(json.dumps(report(base,a.from_tick),ensure_ascii=False,indent=2))
    else:
        if a.op!="status" and not listening(ctl):
            raise RuntimeError("该控制器未运行")
        print(json.dumps(request(server,None,a.op),ensure_ascii=False,indent=2))

if __name__=="__main__":
    try: main()
    except (OSError,ValueError,RuntimeError,sp.SubprocessError) as e:sys.exit(str(e))
