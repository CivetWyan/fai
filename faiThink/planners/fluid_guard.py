"""Prevent a workshop header from silently tapping a neighbouring oil line."""
from faiThink.config import prototypes
from faiThink.core.registry import contents,position
from faiThink.planners.bus_blocks import tile
from faiThink.planners.fluids import near
from faiThink.skills.base import DELTAS,direction,footprint

PIPES=("pipe","pipe-to-ground")


def input_only(rows):
    """Single-fluid, assembler-only blocks can be trimmed without losing a process outlet."""
    recipes=prototypes()["recipes"]
    machines=[r for r in rows if r.get("recipe")]
    ports=[r for r in rows if r.get("interface")]
    if (not machines or len(ports)!=1 or ports[0]["interface"]!="input"
            or any(not r["item"].startswith("assembling-machine-") for r in machines)):
        return
    fluid=ports[0].get("fluid")
    inputs=set()
    for r in machines:
        d=recipes.get(r["recipe"])
        if not d or any(q.get("type")=="fluid" for q in d.get("products",())):
            return
        inputs.update(q["name"] for q in d["ingredients"] if q.get("type")=="fluid")
    if inputs=={fluid}:
        return fluid


def outlets(r):
    x,y=tile(position(r))
    if r["item"]=="pipe":
        return near((x,y))
    u,v=DELTAS[r["direction"]]
    return {(x+u,y+v)}


def redundant(rows):
    """Peel only blind straight pipes. Preserve taps, elbows to buried mouths and machine ports."""
    if not input_only(rows):
        return []
    pipes={tile(position(r)):r for r in rows if r["item"] in PIPES}
    terminals=set()
    for r in rows:
        if r.get("recipe"):
            x,y=tile(position(r))
            if len(footprint(r))!=9:
                return []
            u,v=DELTAS[r["direction"]]
            terminals.add((x+2*u,y+2*v))
    removed=[]
    while True:
        for at,r in pipes.items():
            if r["item"]!="pipe" or r.get("interface") or at in terminals:
                continue
            if sum(at in outlets(pipes[q]) for q in near(at) if q in pipes)<=1:
                removed.append(pipes.pop(at))
                break
        else:
            return removed


def check_contacts(wm,rows):
    """Check the drawing itself, before routing a supply. Underground mouths have only one open side."""
    new={tile(position(r)):r for r in rows if r["item"] in PIPES}
    if not new:
        return
    boundary={(q,at) for at,r in new.items() for q in outlets(r) if q not in new}
    outside={q for q,_ in boundary}
    def conflict(at,fluid):
        if not fluid or new[at].get("fluid")!=fluid:
            raise ValueError("新产线管口会并入其他管网 "+str(at))
    for p in wm.registry.projects.values():
        if p.get("surface")!=wm.surface or p.get("status")=="abandoned":
            continue
        for r in p["parts"]:
            if r["item"] in PIPES and (q:=tile(position(r))) in outside:
                for at in outlets(r):
                    if (q,at) in boundary:
                        conflict(at,r.get("fluid"))
    for e in wm.view["entities"]:
        if not e.get("pos"):
            continue
        q=tile(e["pos"])
        if e["name"] in PIPES and q in outside:
            for at in near(q):
                if (q,at) not in boundary:
                    continue
                if e["name"]=="pipe-to-ground":
                    dx,dy=at[0]-q[0],at[1]-q[1]
                    if e.get("dir")!=direction(next(k for k,v in DELTAS.items() if v==(dx,dy))):
                        continue
                for name in contents(e,"fluid"):
                    conflict(at,name)
        for port in e.get("ports",()):
            if port.get("at") and port.get("to") and (tile(port["at"]),tile(port["to"])) in boundary:
                conflict(tile(port["to"]),None)


def needs_orientation(r,e):
    """Setting a recipe can reset an assembler to north. Rotate only a real liquid input."""
    return (r["item"].startswith("assembling-machine-") and r.get("recipe")
            and e.get("recipe")==r["recipe"] and "dir" in e and e["dir"]!=direction(r["direction"])
            and any(q.get("type")=="fluid" for q in prototypes()["recipes"].get(r["recipe"],{}).get("ingredients",())))
