"""faibuild web console: play the AI's side - ask the planner for a line with your own inputs / outputs, look at it,
then build it on the LOCAL TEST server (RCON, test server only) and watch it in your own client.

  python web.py [port]          then open http://127.0.0.1:8765

The test server is only used to set up the scene and check the result (same rules as ingame_test.py): the line is
placed with create_entity, fed by infinity chests + fast inserters, no event handler (clients can join).
Listens on 127.0.0.1 only."""
import sys, os, json, threading, traceback, io, contextlib, time, math
from pathlib import Path
from http.server import ThreadingHTTPServer, BaseHTTPRequestHandler

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
os.chdir(HERE)
import plan as P, geo, ingame_test as IT
import stand_state
from functools import lru_cache
from urllib.parse import parse_qs, urlsplit


@lru_cache(maxsize=1)
def project_catalog():
    """Keep large site captures out of the workbench startup response."""
    import project_web
    examples=project_web.examples()
    index=[{k:entry[k]for k in ("id","group","label")}for entry in examples]
    lookup={e["id"]:e["request"]for e in examples}
    if len(lookup)!=len(examples):raise ValueError("工程示例编号重复。")
    return examples,index,lookup

RECEIPT = None

PLANNING = threading.Lock()  # layout orientation and technology are shared by the generators
GAME = threading.Lock()          # one RCON job at a time
SCENE = threading.Lock()         # visits may run during measurement, never during a rebuild
JOB = {"id": 0, "kind": None, "running": False, "log": "", "result": None, "error": None, "started": 0}
LAST = {"ctx": None}             # the line built last (measure / teleport use it)
OX, OY = 400, 400                # where lines are built on the test server
VISIT_LUA = Path(HERE, "visit_line.lua").read_text(encoding="utf-8")

ZH = {"automation-science-pack": "红瓶", "logistic-science-pack": "绿瓶", "military-science-pack": "军事瓶",
      "chemical-science-pack": "蓝瓶", "production-science-pack": "紫瓶", "utility-science-pack": "黄瓶",
      "electronic-circuit": "绿电路板", "advanced-circuit": "红电路板", "processing-unit": "蓝电路板",
      "copper-cable": "铜线", "iron-gear-wheel": "铁齿轮", "iron-stick": "铁棒", "pipe": "管道", "engine-unit": "内燃机",
      "electric-engine-unit": "电动机", "flying-robot-frame": "机器人框架", "battery": "电池", "sulfur": "硫",
      "plastic-bar": "塑料", "steel-plate": "钢板", "iron-plate": "铁板", "copper-plate": "铜板", "stone-brick": "石砖",
      "rail": "铁轨", "inserter": "机械臂", "fast-inserter": "高速机械臂", "transport-belt": "传送带",
      "fast-transport-belt": "高速传送带", "underground-belt": "地下传送带", "splitter": "分流器",
      "electric-mining-drill": "电力采矿机", "assembling-machine-1": "组装机1", "assembling-machine-2": "组装机2",
      "assembling-machine-3": "组装机3", "stone-furnace": "石炉", "steel-furnace": "钢炉", "electric-furnace": "电炉",
      "small-electric-pole": "小电杆", "medium-electric-pole": "中电杆", "heavy-armor": "重甲", "rocket-fuel": "火箭燃料",
      "solid-fuel": "固体燃料", "petroleum-gas": "石油气", "light-oil": "轻油", "heavy-oil": "重油", "sulfuric-acid": "硫酸",
      "lubricant": "润滑油", "water": "水", "crude-oil": "原油", "low-density-structure": "轻质框架",
      "rocket-control-unit": "火箭控制单元", "speed-module": "速度插件", "productivity-module": "产能插件",
      "efficiency-module": "节能插件", "solar-panel": "太阳能板", "accumulator": "蓄电池", "lab": "研究中心",
      "pumpjack": "抽油机", "oil-refinery": "炼油厂", "chemical-plant": "化工厂", "pipe-to-ground": "地下管道",
      "long-handed-inserter": "长臂机械臂", "boiler": "锅炉", "steam-engine": "蒸汽机", "gun-turret": "机枪炮塔",
      "firearm-magazine": "标准弹匣", "piercing-rounds-magazine": "穿甲弹匣", "grenade": "手雷", "wall": "石墙",
      "stone-wall": "石墙", "concrete": "混凝土", "explosives": "炸药", "car": "汽车", "locomotive": "内燃机车",
      "cargo-wagon": "货运车厢", "iron-chest": "铁箱", "steel-chest": "钢箱", "wooden-chest": "木箱", "cryogenic-science-pack": "冰冻瓶"}
ZH.update({"space-platform-hub": "太空平台枢纽", "asteroid-collector": "小行星采集器", "crusher": "破碎机",
           "space-science-pack": "太空瓶", "metallic-asteroid-chunk": "金属小行星碎块", "carbonic-asteroid-chunk": "碳质小行星碎块",
           "oxide-asteroid-chunk": "氧化小行星碎块", "ice": "冰", "carbon": "碳", "iron-ore": "铁矿", "copper-ore": "铜矿",
           "space-platform-foundation": "太空平台地基", "thruster": "推进器"})


ZH.update({"agricultural-science-pack": "农业瓶", "biochamber": "生物舱", "pentapod-egg": "五足虫卵",
           "nutrients": "营养素", "bioflux": "生物通量", "yumako": "玉玛果", "jellynut": "果冻果",
           "arithmetic-combinator": "算术运算器", "yumako-processing": "玉玛果加工", "jellynut-processing": "果冻果加工", "decider-combinator": "判断运算器",
           "nutrients-from-spoilage": "变质物制营养素", "nutrients-from-bioflux": "生物通量制营养素",
           "nutrients-from-yumako-mash": "果泥制营养素"})


ZH.update({"ammoniacal-solution":"氨溶液", "ammonia":"氨", "fluorine":"氟", "heat-pipe":"热管",
           "lithium-brine":"锂盐水", "ammoniacal-solution-separation":"氨溶液分离", "ice-melting":"融冰"})
ZH.update({"lava": "岩浆", "scrap-recycling": "废料一次回收", "iron-gear-wheel-recycling": "铁齿轮回收",
           "low-density-structure-recycling": "轻质框架回收", "copper-cable-recycling": "铜线回收",
           "concrete-recycling": "混凝土回收", "recycler": "回收机"})
for name, entry in P.ref.WIKI.items():
    ZH.setdefault(name, entry["zh"])


def items():
    out = set().union(*P.resources.LOCAL.values())
    for rn, r in P.R.items():
        if rn.endswith("-unknown") or "recycling" in rn or r.get("category") == "recycling": continue
        for x in r.get("results", []):
            n = x.get("name") if isinstance(x, dict) else x
            if n: out.add(n)
    return sorted(out)


def _rate(v):
    if v in (None, "", "-"):
        return None
    # The number is part of the blueprint label and therefore its fingerprint.
    rate = float(v)
    return int(rate) if rate.is_integer() else rate


# Accept the labels shown in the item picker as well as Wiki names.
_LOCAL_ITEMS = {ZH[n]: n for n in items() if n in ZH}


def _item(name):
    return _LOCAL_ITEMS.get(name.strip(), P.ref.resolve(name))


def _base(s, planet="nauvis"):
    return ",".join(P.base_adjustments(s, _item)) if s else None


def _opts(q):
    return dict(researched=q.get("researched") or None, layout=q.get("layout") or "rows", tier=q.get("tier") or None,
                orient=q.get("orient") or "south-east", existing=bool(q.get("existing")), supply=q.get("supply") or None, reserve_pct=q.get("reserve_pct"),
                belt=q.get("belt") or None, build="place", planet=q.get("planet") or "nauvis")


def prepare(q):
    with PLANNING:
        return IT.prepare(_item(q["item"]), _rate(q.get("per_min")), OX, OY,
                          _base(q.get("base"), q.get("planet") or "nauvis"), _opts(q))


def preview(q):
    """what the planner makes of the request, in world tiles of the test server (no game access)"""
    c = prepare(q)
    import trial_evidence
    pl, fd = c["pl"], c["fd"]
    ents = []
    for e in fd["place"]:
        d = e["direction"]; dn = {"north": 0, "east": 4, "south": 8, "west": 12}.get(d, d)
        w, h = geo.size(e["item"], dn)
        ents.append({"item": e["item"], "x": e["x"], "y": e["y"], "w": w, "h": h, "dir": d, "recipe": e.get("recipe"),
                     "type": e.get("type"), "kind": geo.etype(e["item"]), "replaces": bool(e.get("replaces"))})
    if ents and (q.get("planet") or "") == "space-platform":     # the hub is already there (fixed, 8x8 round 0,0): show it
        ents.insert(0, {"item": "space-platform-hub", "x": 0, "y": 0, "w": 8, "h": 8, "dir": 0, "recipe": None,
                        "type": None, "kind": "space-platform-hub", "replaces": False, "existing": True})
    st = [{"recipe": s["recipe"], "machine": s["machine"], "machines": s["machines"],
           "machine_per_min": [round(load * 60, 2) for load in s.get("machine_crafts_per_s", [])],
           "per_min": round(s["crafts_per_s"] * 60, 2), "max_per_machine": round(s.get("max_crafts_per_machine", 0) * 60, 2) if s.get("max_crafts_per_machine") else None}
          for s in pl["stages"]]
    count = {}
    for e in fd["place"]: count[e["item"]] = count.get(e["item"], 0) + 1
    water = [{"recipe": s["recipe"], "per_min": round(60 * s["crafts_per_s"] *
              P.net_out(P.R[s["recipe"]], "water", P.BASE_PROD.get(s["machine"], 0)), 4)}
             for s in pl["stages"] if "water" in s["fluids_out"]]
    byproducts = sorted({port["item"] for port in fd["ports"]
                         if port["kind"] == "output" and port["item"] != pl["target"]})
    return {"item": c["item"], "fluid": P.is_fluid(c["item"]), "per_min": pl["per_min"], "stages": st, "why": fd.get("why") or pl.get("why", []),
            "notes": list(dict.fromkeys(pl.get("notes", []) + fd.get("notes", []))), "materials": fd.get("materials"),
            "tested": trial_evidence.match(fd, bool(c["exist"])),
            "validation": fd["validation"], "heating": fd.get("heating"), "requested_per_min": pl["requested_per_min"],
            "planet": pl["planet"], "water_production": water, "input_sources": pl["input_sources"],
            "light_oil_limit": next((s["light_oil_limit"] for s in pl["stages"] if s.get("light_oil_limit")), None),
            "test_limits": pl.get("test_limits") if fd["validation"]["ok"] and ents else None,
            "metered_inputs": sorted(set(pl["base_inputs"]) & set(pl["supply_limits"])),
            "unlimited_inputs": sorted(set(pl["base_inputs"]) - set(pl["supply_limits"])),
            "byproducts": byproducts, "last_build_note": (LAST["ctx"] or {}).get("source_note") or LAST.get("resume_note"),
            "source_only": pl["source_only"], "imports": pl["imports"], "imported_machines": pl["imported_machines"],
            "extra_inputs": pl["extra_inputs"], "scrap_budget": pl["scrap_budget"],
            "unused_limits": pl["unused_limits"] if ents or pl["source_only"] else [],
            "input_budget": pl["input_budget"], "constrained_inputs": pl["constrained_inputs"],
            "metered_output": any(e.get("meter") == "arm" for e in fd["place"]),
            "evidence": pl.get("evidence", []), "count": count, "entities": ents, "ports": fd["ports"], "base_inputs": pl.get("base_inputs"),
            "existing": (c["exist"] or {}).get("lanes", []), "researched": len(pl["researched"]) if pl.get("researched") is not None else None,
            "log": ""}


class _Tee(io.TextIOBase):
    def write(self, s):
        JOB["log"] += s; sys.__stdout__.write(s); return len(s)


def start(kind, fn):
    if not GAME.acquire(blocking=False): return {"error": "测试服正在执行上一个任务（%s），请等它结束" % JOB["kind"]}
    JOB.update(id=JOB["id"] + 1, kind=kind, running=True, log="", result=None, error=None, started=time.time())
    def go():
        try:
            with contextlib.redirect_stdout(_Tee()):
                JOB["result"] = fn()
        except Exception as e:
            JOB["error"] = str(e); JOB["log"] += traceback.format_exc()
        finally:
            JOB["running"] = False; GAME.release()
    threading.Thread(target=go, daemon=True).start()
    return {"ok": True, "id": JOB["id"]}


def build_info(c, visit=None):
    return {"item": c["item"], "built": c["built"], "feeds": c["feeds"], "sinks": c["sinks"],
            "input_sources": c["pl"]["input_sources"],
            "metered_inputs": sorted(c.get("metered", {})), "last_build_note": c.get("source_note"),
            "centre": list(centre(c)), "per_min": c["per_min"], "planet": c["o"]["planet"], "teleport": visit}


def enable_resume(port):
    """Call only at live console startup. Imported planners never open a game connection."""
    global RECEIPT
    RECEIPT=Path(HERE,"__pycache__",f"test-stand-{port}.json")
    if not RECEIPT.is_file():return False
    try:
        found=stand_state.restore(RECEIPT,prepare,IT.rcon_admin.cmd)
        if not found:return False
        c,job_id,started=found
        c.setdefault("source_note","已核对游戏里的上次产线。测产和传送使用上次实际建造的位置，新预览不会改变它。")
        LAST["ctx"]=c
        JOB.update(id=job_id,kind="建造",running=False,log="已从本机记录恢复，已核对测试区设备。",error=None,
                   started=started,result=build_info(c))
        return True
    except Exception as exc:
        LAST["resume_note"]="未恢复上次测试产线，测产和传送暂不可用。"+str(exc)
        print(LAST["resume_note"],flush=True)
        return False


def save_stand(c,q):
    if RECEIPT is None:return
    try:
        stand_state.save(RECEIPT,q,c,JOB,IT.rcon_admin.cmd)
    except Exception as exc:
        print("未能保存跨重启记录，本次建造仍可使用。",exc)


def do_build(q):
    c = prepare(q)
    if not c["fd"]["validation"]["ok"]:
        raise ValueError("建造前检查未通过，请先解决预览中标出的问题。")
    with SCENE:
        if RECEIPT is not None:
            stand_state.invalidate(RECEIPT)
        LAST.pop("resume_note",None)
        LAST["ctx"] = None
        c = IT.build(c)
        LAST["ctx"] = c
        save_stand(c,q)
        visit = teleport(c) if q.get("teleport") else {"status": "off", "moved": 0}
        print("visit:", json.dumps(visit, ensure_ascii=False))
    return build_info(c,visit)


def centre(c):
    xs = [e["x"] for e in c["d"]["place"]]; ys = [e["y"] for e in c["d"]["place"]]
    return round((min(xs) + max(xs)) / 2 + c.get("dx", 0)), round((min(ys) + max(ys)) / 2 + c.get("dy", 0))


def do_measure(q):
    c = LAST["ctx"]
    if not c: raise RuntimeError(LAST.get("resume_note") or "还没有建过产线")
    stand_state.check(c,IT.rcon_admin.cmd)
    secs,speed=float(q.get("secs") or 60),int(q.get("speed") or 4)
    pending=RECEIPT is not None and c.get("late_seed") and c.get("_receipt_request")
    if pending:
        # An interrupted run may already have inserted the startup stock.
        # Do not replay that action from a stale receipt.
        stand_state.invalidate(RECEIPT)
    res, exp = IT.measure(c,secs,speed)
    if pending:
        stand_state.check(c,IT.rcon_admin.cmd)
        save_stand(c,pending)
    return {"res": res, "target": c["item"], "last_build_note": c.get("source_note"),
            "expected": {k: round(v, 1) for k, v in exp.items()}}


def players():
    r = IT.rcon_admin.cmd("/sc local t,loc={},{} for _,p in pairs(game.connected_players) do t[#t+1]=p.name "
                          "local v=p.physical_position loc[#loc+1]={name=p.name,surface=p.physical_surface.name,"
                          "x=v.x,y=v.y,view=p.surface.name} end "
                          "rcon.print(helpers.table_to_json({players=t,locations=loc,tick=game.tick,speed=game.speed}))")
    result = json.loads(r)
    result["players"] = result.get("players") or []
    result["locations"] = result.get("locations") or []
    return result


def visit_point(c):
    """Aim at the finished product, even on long or rotated lines."""
    d, item = c["d"], c["item"]
    dx, dy = c.get("dx", 0), c.get("dy", 0)
    machines = [e for e in d["place"] if e.get("recipe") == item]
    if machines:
        # Keep the point on an actual machine when rows are far apart.
        e = machines[len(machines) // 2]
        return e["x"] + dx, e["y"] + dy
    for port in d.get("ports", []):
        if port["kind"] == "output" and port["item"] == item and port.get("belt_tile"):
            x, y = port["belt_tile"]
            return x + dx + 0.5, y + dy + 0.5
    return centre(c)


def visit_script(c):
    # The last completed build owns the destination. Never create a surface
    # or change IT.SURFACE just to visit it, including during measurement.
    surface = stand_state.surface(c["o"]["planet"])
    x, y = visit_point(c)
    return f"{surface} local x,y={float(x)},{float(y)}\n" + VISIT_LUA


def teleport(c):
    """A failed or unconfirmed transfer must never invalidate a successful build."""
    try:
        result = json.loads(IT.rcon_admin.cmd("/sc " + visit_script(c)))
        if result.get("error"):
            raise RuntimeError(result["error"])
        rows = result["players"] or []
        result["players"] = rows
        result["moved"] = sum(p["status"] == "moved" for p in rows)
        result["status"] = ("empty" if not rows else "failed" if any(p["status"] == "failed" for p in rows)
                            else "ok")
        return result
    except Exception as exc:
        return {"status": "failed", "moved": 0, "error": f"无法确认传送结果。{exc}"}


def visit_last():
    if not SCENE.acquire(blocking=False):
        return {"error": "正在建造，请在建好后再传送。"}
    try:
        c = LAST["ctx"]
        if not c:
            return {"error": LAST.get("resume_note") or "还没有建过产线"}
        try:stand_state.check(c,IT.rcon_admin.cmd)
        except Exception as exc:return {"error":str(exc)}
        return teleport(c)
    finally:
        SCENE.release()


class H(BaseHTTPRequestHandler):
    preview_only = False
    def log_message(self, *a): pass

    def _send(self, code, body, ctype="application/json; charset=utf-8"):
        b = body if isinstance(body, bytes) else json.dumps(body, ensure_ascii=False).encode("utf-8")
        self.send_response(code); self.send_header("Content-Type", ctype); self.send_header("Content-Length", str(len(b)))
        self.send_header("Cache-Control", "no-store"); self.end_headers(); self.wfile.write(b)

    def do_GET(self):
        p = self.path.split("?")[0]
        if self.preview_only and p not in ('/','/index.html','/projects','/projects.html','/api/projects','/api/meta'):
            return self._send(404, {'error':'本服务仅供本机规划。'})
        if p in ("/", "/index.html"):
            return self._send(200, Path(HERE,"web.html").read_bytes(), "text/html; charset=utf-8")
        if p in ("/projects", "/projects.html"):
            return self._send(200, Path(HERE,"projects.html").read_bytes(), "text/html; charset=utf-8")
        if p == "/api/projects":
            params=parse_qs(urlsplit(self.path).query,keep_blank_values=True)
            examples,index,lookup=project_catalog()
            if "example"in params:
                code=params["example"][0]
                if code not in lookup:return self._send(404,dict(error="没有这个示例，请重新载入页面。"))
                return self._send(200,dict(id=code,request=lookup[code]))
            select=index if params.get("index")==["1"] else examples
            return self._send(200,dict(examples=select,labels=ZH))
        if p == "/api/meta":
            return self._send(200, {"items": [{"name": n, "zh": ZH.get(n, "")} for n in items()], "labels": ZH,
                                    "default_base": sorted(P.DEFAULT_BASE), "origin": [OX, OY],"preview_only": self.preview_only,
                                    "planets": {k: P.resources.describe(k) for k in P.PLANET_BASE}})
        if p == "/api/job":
            j = dict(JOB); j["elapsed"] = round(time.time() - j["started"], 1) if j["started"] else 0
            return self._send(200, j)
        if p == "/api/players":
            try: return self._send(200, players())
            except Exception as e: return self._send(200, {"error": "连不上测试服 RCON: %s" % e})
        self._send(404, {"error": "not found"})

    def do_POST(self):
        p = self.path.split("?")[0]
        planning=("/api/project","/api/project-preview","/api/plan","/api/next")
        if self.preview_only and p not in planning:
            return self._send(403,{"error":"此服务不接受游戏操作。"})
        try:n = int(self.headers.get("Content-Length") or 0)
        except ValueError:return self._send(400,{"error":"请求长度无效。"})
        if n<0 or n>16*1024*1024 or (p in planning and n==0):
            return self._send(413,{"error":"请提交 16 MB 以内的 JSON 规划请求。"})
        try: q = json.loads(self.rfile.read(n) or b"{}")
        except Exception: return self._send(400, {"error": "bad json"})
        try:
            if p in ("/api/project","/api/project-preview"):
                import project_web
                with PLANNING:
                    result=(project_web.run(q) if p.endswith("-preview") else project_web.projects.call(q))
                return self._send(200,result)
            if p=="/api/next":
                import foreman
                if not isinstance(q,dict)or not isinstance(q.get('request'),dict):
                    return self._send(400,{"error":"请传入 request 和当前 state。"})
                with PLANNING:result=foreman.call(**q)
                return self._send(200,result)
            if p == "/api/plan": return self._send(200, preview(q))
            if p == "/api/build": return self._send(200, start("建造", lambda: do_build(q)))
            if p == "/api/measure": return self._send(200, start("测产量", lambda: do_measure(q)))
            if p == "/api/teleport": return self._send(200, visit_last())
            if p == "/api/speed":
                IT.sc("game.speed=%s" % max(0.25, min(10, float(q.get("speed", 1))))); return self._send(200, {"ok": True})
        except Exception as e:
            return self._send(200, {"error": str(e), "trace": traceback.format_exc()[-2000:]})
        self._send(404, {"error": "not found"})


class Preview(H):
    """Serve only planning calls. Keep live-game control on the original test endpoint."""
    preview_only=True


if __name__ == "__main__":
    import argparse
    cli=argparse.ArgumentParser()
    cli.add_argument("port",nargs="?",type=int,default=8765)
    cli.add_argument("--preview",action="store_true")
    args=cli.parse_args()
    with ThreadingHTTPServer(("127.0.0.1",args.port),Preview if args.preview else H)as server:
        if not args.preview:enable_resume(server.server_port)
        mode="只读规划"if args.preview else"测试服"
        print(f"faiBuild {mode} http://127.0.0.1:{server.server_port}",flush=True)
        server.serve_forever()
