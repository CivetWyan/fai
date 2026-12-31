"""Generate a portable read-only plan. No connection to Factorio or a model."""
import argparse
import gzip
import json
from collections import Counter
from pathlib import Path

from faiThink.config import ROOT, settings
from faiThink.core.blackboard import World
from faiThink.planners.bus_audit import audit
from faiThink.planners.bus_layout import EXTEND, plan
from faiThink.skills.base import direction, footprint


def preview_world(path, forecast=True):
    raw=path.read_bytes()
    frame=json.loads(gzip.decompress(raw) if raw.startswith(b"\x1f\x8b") else raw)
    wm=World(settings())
    wm.observe(**frame)
    # This archived solo snapshot contains the starter buildings but no
    # ownership receipts. They remain physical obstacles on the preview.
    if path.resolve()==(ROOT/"tests"/"fixtures"/"red.json.gz").resolve():
        wm.cfg["social"]["keep_distance"]=0
    missing=[]
    if forecast:
        missing=sorted({"automation","logistics","electric-mining-drill","fast-inserter",
                        "logistic-science-pack"} - wm.done)
        researched=sorted(wm.done | set(missing))
        for k in ("research","research_full"):
            wm.frames.setdefault(k,{}).update(researched=researched,researched_count=len(researched))
    return wm,missing


def drawing(wm, blocks, edges, report, forecast=()):
    features=[]
    for b in blocks:
        for r in b.rows:
            cells=footprint(r)
            w=len({x for x,y in cells})
            h=len({y for x,y in cells})
            features.append([r["item"],r["x"],r["y"],w,h,direction(r.get("direction"))//4,
                             r.get("type",""),r.get("recipe",""),b.key,r.get("section",""),
                             report["materials"][len(features)]])
    return dict(entities=features,lanes=[lane for b in blocks for lane in b.lanes],
                taps=[t for b in blocks for t in b.taps],edges=edges,underground=report["underground"],
                issues=report["issues"],extension=EXTEND,forecast=list(forecast),
                ore=[[r["name"],[[x,y] for x,y,_ in r["tiles"]]] for r in wm.view.get("resources",[])],
                grid=wm.view["grid"],origin=wm.view["origin"],tick=wm.view["t"])


def export(wm, blocks, edges, dest, forecast=()):
    report=audit(blocks)
    if report["issues"]:
        raise ValueError(str(report["issues"][:8]))
    content=drawing(wm,blocks,edges,report,forecast)
    data=json.dumps(content,ensure_ascii=False,separators=(",",":")).replace("<","\\u003c")
    html=(ROOT/"io"/"bus_preview.html").read_text(encoding="utf-8")
    dest.parent.mkdir(parents=True,exist_ok=True)
    dest.write_text(html.replace("<!--BUS_DATA-->",data),encoding="utf-8")
    return content


if __name__=="__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("--frame",type=Path,default=ROOT/"tests"/"fixtures"/"red.json.gz")
    parser.add_argument("--out",type=Path,default=ROOT/"run"/"previews"/"bus.html")
    parser.add_argument("--current-tech",action="store_true")
    args=parser.parse_args()
    wm,forecast=preview_world(args.frame,not args.current_tech)
    blocks,edges=plan(wm)
    d=export(wm,blocks,edges,args.out,forecast)
    print(args.out,len(d["entities"]),Counter(r[0] for r in d["entities"]))
