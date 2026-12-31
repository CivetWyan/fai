"""One-off sealed T2 replay. Start from an actual completed Fulgora test flight.

Only the cloned player's landing cargo and the ground rocket ingredients
are supplied here. No platform contents, surface, passenger or route is changed.
"""
import json
import shutil
import sqlite3
import sys

from faiThink.config import ROOT
from faiThink.core.store import Store, latest, save_base
from faiThink.skills.voyage import cargo
from faiThink.tests.ingame.server import docker,server,PROFILES


def prepare(clean=False):
    profile="passage-clean" if clean else "passage"
    port,admin=PROFILES[profile]
    src=dict(host="127.0.0.1",port=34236,ctl=47936,name="ThinkShip")
    dst=dict(src,port=port,ctl=port+13700)
    folder=ROOT/"run/tests"/profile
    target=folder/"saves/think.zip"
    state=save_base(dst)/"arrival"
    if save_base(dst).exists() or (target.exists() and target.read_bytes()!=(ROOT/"run/tests/thunder/saves/think.zip").read_bytes()):
        raise ValueError("隔离试验已存在，禁止再次注入起始物资")
    with sqlite3.connect((latest(save_base(src))/"world.sqlite").as_uri()+"?mode=ro",uri=True) as db:
        m=json.loads(db.execute("select data from snapshot where id=1").fetchone()[0])
    q=m["projects"]["orbit-inner-1"]
    if (m.get("pending") or not q.get("completed") or
            [v["location"] for v in q["visits"]]!=["fulgora","nauvis"]):
        raise ValueError("原试航没有完整到站凭据")
    if not target.exists():
        target.parent.mkdir(parents=True,exist_ok=True)
        shutil.copyfile(ROOT/"run/tests/thunder/saves/think.zip",target)
    server(profile)
    info=json.loads(docker("inspect","fai-think-"+profile).stdout)[0]
    if (info["Config"]["Labels"].get("faiThink.local")!=profile or
            info["NetworkSettings"]["Ports"]["27015/tcp"]!=[{"HostIp":"127.0.0.1","HostPort":str(admin)}]):
        raise ValueError("隔离测试服身份不符")
    sys.path.insert(0,str(ROOT.parent/"faiDo/client"))
    import rcon_admin
    from faiThink.io.faido import FaiDo
    import asyncio
    client=FaiDo(dst)
    asyncio.run(client.ensure_running())
    password=(folder/"config/rconpw").read_text().strip()
    kit=dict(cargo("fulgora"))
    if clean:
        kit.pop("processing-unit",None)
    kit["steel-chest"]+=5
    items=",".join("{'"+a+"',"+str(n)+"}" for a,n in kit.items())
    inputs=",".join("{'"+a["item"]+"',"+str(a["pos"][0])+","+str(a["pos"][1])+"}" for a in
                    m["projects"]["silo-1"]["inputs"])
    script=f"""
       if #game.connected_players~=1 or storage.passage_kit then error('in use') end
       local p=game.get_player('ThinkShip')
       if not p or not p.connected or p.physical_surface.name~='nauvis' or not p.character then error('bad pilot') end
       for _,k in ipairs({{{items}}}) do
           local n=math.max(0,k[2]-p.get_main_inventory().get_item_count(k[1]))
           if n>0 and p.insert{{name=k[1],count=n}}~=n then error('pilot full '..k[1]) end
       end
       for _,k in ipairs({{{inputs}}}) do
           local e=p.physical_surface.find_entity('steel-chest',{{k[2],k[3]}})
           if not e then error("missing silo inputs") end
           local n=math.max(0,math.min(1150,48*prototypes.item[k[1]].stack_size)-e.get_inventory(1).get_item_count(k[1]))
           if n>0 and e.insert{{name=k[1],count=n}}~=n then error('bad silo stock') end
           if k[1]=='rocket-fuel' then
               local a=p.physical_surface.create_entity{{name='fast-inserter',position={{k[2],k[3]+1}},direction=defines.direction.south,force=p.force}}
               local b=p.physical_surface.create_entity{{name='steel-chest',position={{k[2],k[3]+2}},force=p.force}}
               if not a or not b or b.insert{{name=k[1],count=250}}~=250 then error('aux fuel buffer') end
           end
       end
       storage.passage_kit=game.tick rcon.print('passage '..game.tick)
    """
    reply=rcon_admin.cmd("/sc "+" ".join(script.splitlines()),port=admin,pw=password).strip()
    if not reply.startswith("passage "):
        raise ValueError(reply[:300])
    print(reply)
    m.update(goal="auto" if clean else "voyage",goal_complete=False)
    state.mkdir(parents=True)
    with Store(state) as store:
        store.commit(m["tick"],"T2_clone",dict(origin=src["port"],preloaded=kit),m)
    (state.parent/"latest.json").write_text(json.dumps(dict(dir=state.name)),encoding="utf8")


def report(clean=False):
    """Read the recorded journey without opening a game client or issuing commands."""
    cfg=dict(host="127.0.0.1",port=34248 if clean else 34247,name="ThinkShip")
    db_path=latest(save_base(cfg))/"world.sqlite"
    from collections import Counter
    with sqlite3.connect(db_path.as_uri()+"?mode=ro",uri=True) as db:
        db.execute("begin")
        state=json.loads(db.execute("select data from snapshot where id=1").fetchone()[0])
        projects=state["projects"]
        q=projects["orbit-inner-1"]
        mission=q["mission"]
        crew=projects.get(mission["id"],{})
        flights=[d for d in projects[q["silo_id"]]["departures"]
                 if d["tick"]>=mission["created"] and d["index"]==q["index"]]
        sent=Counter()
        for row in flights:
            sent.update(row["cargo"])
        science={}
        for tick,data in db.execute("select tick,data from journal where kind='event' and tick>=? order by id",
                                    (mission.get("grounded") or state["tick"],)):
            event=json.loads(data).get("event",{})
            if event.get("kind")=="research_finished":
                science[event["name"]]=event.get("tick",tick)
    kit={k:n for k,n in mission["kit"].items() if k!="cargo-landing-pad"}
    visits=q.get("visits") or [{}]
    checkpoints=[mission["order"].get("provisioned"),crew.get("boarded"),visits[0].get("tick"),
                 mission.get("grounded"),q.get("parcel",{}).get("installed"),
                 mission.get("received"),mission.get("complete")]
    arrived=(visits[0].get("stage")=="arrived" and visits[0].get("location")==mission["planet"]
             and all(checkpoints) and checkpoints==sorted(checkpoints))
    return dict(scenario="T2",prepared=["ship","research","launch ingredients","landing supplies"],
                destination=mission["planet"],tick=state["tick"],launch_count=len(flights),
                manifest_ok=dict(sent)==mission["kit"],local_supply=mission.get("local_supply",{}),
                checkpoints=dict(zip(("provisioned","boarded","orbit","grounded","pad","received","complete"),
                                     checkpoints)),
                handed_over=bool(arrived and sent==Counter(mission["kit"]) and kit==mission.get("receipt")),
                received=mission.get("receipt"),research_events=science,deaths=len(state["deaths"]))


if __name__=="__main__":
    import argparse
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--report",action="store_true",help="仅读取本地雷神星航程及科研回执")
    parser.add_argument("--clean",action="store_true",help="独立连续运行存档，不向角色预发蓝电路")
    args=parser.parse_args()
    if args.report:
        print(json.dumps(report(args.clean),ensure_ascii=False,indent=2))
    else:
        prepare(args.clean)
