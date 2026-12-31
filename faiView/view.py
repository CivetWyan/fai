"""faiview — live web view of what the AI player perceives inside a small area (e.g. a 21x21 test floor).

Reads ONLY the daemon's perception (hp.call("state")), i.e. exactly what the AI sees. No RCON.

  export HP_CTL=47891
  python view.py [--port 8765] [--area x0,y0,w,h]
  open http://127.0.0.1:8765/

Without --area (or ?area= in the page URL) the area is the largest connected patch of
concrete-like ground the AI sees (falls back to 21x21 around the AI).
"""
import argparse
import gzip
import json
import os
import sys
import time
from collections import deque
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse, parse_qs

HERE = os.path.dirname(os.path.abspath(__file__))
CLIENT = os.environ.get("FAIDO_CLIENT", os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "faiDo", "client"))
sys.path.insert(0, CLIENT)
import hp  # noqa: E402

GD = json.load(open(os.path.join(CLIENT, "gamedata.json"), encoding="utf-8"))["entities"]


def box(name, direction):
    e = GD.get(name) or {}
    b = e.get("collision_box") or e.get("selection_box") or [[-0.4, -0.4], [0.4, 0.4]]
    (l, t), (r, bt) = b
    if direction in (4, 12):         # east / west: rotate 90 deg
        l, t, r, bt = t, l, bt, r
    return [l, t, r, bt]


def find_area(v, size=21):
    ground, legend = v.get("ground") or [], v.get("ground_legend") or {}
    x0, y0 = v["origin"]
    chars = {c for c, n in legend.items() if "concrete" in n}
    best = None
    if chars:
        H = len(ground)
        seen = set()
        for j in range(H):
            for i, c in enumerate(ground[j]):
                if c in chars and (i, j) not in seen:
                    q = deque([(i, j)]); seen.add((i, j)); cells = []
                    while q:
                        a, b = q.popleft(); cells.append((a, b))
                        for da, db in ((1, 0), (-1, 0), (0, 1), (0, -1)):
                            na, nb = a + da, b + db
                            if 0 <= nb < H and 0 <= na < len(ground[nb]) and (na, nb) not in seen \
                                    and ground[nb][na] in chars:
                                seen.add((na, nb)); q.append((na, nb))
                    if not best or len(cells) > len(best):
                        best = cells
    if best and len(best) >= 9:
        xs = [a for a, _ in best]; ys = [b for _, b in best]
        return [x0 + min(xs), y0 + min(ys), max(xs) - min(xs) + 1, max(ys) - min(ys) + 1], "auto"
    return None, "none"


# `hp.py map` chars of the not-live layers -> state names for the page
MEMSTATE = {",": "mem_free", "%": "mem_block", "~": "mem_water", ":": "charted", " ": "fog",
            ".": "mem_free", "#": "mem_block", "w": "mem_water", "@": "mem_free",
            "b": "mem_building", "B": "mem_building"}


# the daemon gives `rows` (what is on the ground, same symbols in sight or remembered) and `sight`
# ('o' in sight / 'x' out of sight / ' ' never seen): fold them into one char per tile for the page
OUT = {".": ",", "#": "%", "w": "~", "B": "b", "?": ":"}


def fold(m):
    rows, sight = m.get("rows") or [], m.get("sight")
    if not sight:
        return rows
    return ["".join(OUT.get(c, c) if (sg != "o") else c for c, sg in zip(r, s)) for r, s in zip(rows, sight)]


def bigmap(r):
    """the three map layers around the AI (live / remembered / charted-unknown / fog), straight from `hp.py map`"""
    st = hp.call("state", kinds=["self", "world", "p"])
    me, p = st.get("self") or {}, st.get("p") or {}
    pos = p.get("pos") or me.get("pos") or [0, 0]
    m = hp.call("map", x=pos[0], y=pos[1], r=r)
    players = [{"name": q["name"], "pos": q["pos"]} for q in ((st.get("world") or {}).get("players") or [])
               if q.get("pos") and q.get("surface") == me.get("surface")]
    return {"ok": True, "origin": m["origin"], "rows": fold(m), "me": pos, "players": players,
            "surface": me.get("surface"), "t": me.get("t")}


def snapshot(area_arg, frames=None):
    # A fixture has no daemon or historical map. Never merge it with live state.
    st = frames if frames is not None else hp.call("state", kinds=["view", "self", "p"])
    v = st.get("view") or {}
    me = st.get("self") or {}
    p = st.get("p") or {}
    if not v.get("origin"):
        return {"ok": False, "error": "no view perception yet"}
    src = "manual"
    area = area_arg
    if not area:
        area, src = find_area(v)
    if not area:
        pos = p.get("pos") or me.get("pos") or [0, 0]
        area, src = [int(pos[0]) - 10, int(pos[1]) - 10, 21, 21], "around-me"
    ax, ay, aw, ah = area
    vx, vy = v["origin"]
    VW, VH = v["size"]
    legend = v.get("ground_legend") or {}
    fgrid, fleg = v.get("fluid_grid"), v.get("fluid_legend") or {}
    ground = []
    for j in range(ah):
        row = []
        for i in range(aw):
            gi, gj = ax + i - vx, ay + j - vy
            if 0 <= gj < VH and 0 <= gi < VW and v.get("ground"):
                c = v["ground"][gj][gi]
                row.append(None if c == "?" else legend.get(c, c))
            else:
                row.append(None)          # outside the AI's view rectangle -> unseen
        ground.append(row)

    def inside(l, t, r, b):
        return r > ax and l < ax + aw and b > ay and t < ay + ah

    items = []
    for e in v.get("entities") or []:
        x, y = e["pos"]
        l, t, r, b = box(e["name"], e.get("dir"))
        if e.get("type") == "character":
            l, t, r, b = -0.3, -0.6, 0.3, 0.3
        if inside(x + l, y + t, x + r, y + b):
            items.append(dict(e, box=[x + l, y + t, x + r, y + b], kind="entity"))
    for x, y in v.get("trees") or []:
        if inside(x - .5, y - .5, x + .5, y + .5):
            items.append({"name": "tree", "type": "tree", "pos": [x, y], "box": [x - .4, y - .4, x + .4, y + .4], "kind": "tree"})
    for n, x, y in v.get("rocks") or []:
        l, t, r, b = box(n, 0)
        if inside(x + l, y + t, x + r, y + b):
            items.append({"name": n, "type": "simple-entity", "pos": [x, y], "box": [x + l, y + t, x + r, y + b], "kind": "rock"})
    for row in v.get("enemies") or []:
        n, ty, x, y = row[:4]
        l, t, r, b = box(n, 0)
        if inside(x + l, y + t, x + r, y + b):
            items.append({"name": n, "type": ty, "pos": [x, y], "health": row[4] if len(row) > 4 else None,
                          "box": [x + l, y + t, x + r, y + b], "kind": "enemy"})
    res = []
    for r in v.get("resources") or []:
        for tx, ty, amt in r.get("tiles") or []:
            if ax <= tx < ax + aw and ay <= ty < ay + ah:
                res.append([r["name"], tx, ty, amt])
    fluid = []
    if fgrid:
        for j in range(ah):
            for i in range(aw):
                gi, gj = ax + i - vx, ay + j - vy
                if 0 <= gj < len(fgrid) and 0 <= gi < len(fgrid[gj]) and fgrid[gj][gi] not in ".?":
                    fluid.append([ax + i, ay + j, fleg.get(fgrid[gj][gi])])
    # what is NOT live right now: the AI's memory (same source as `hp.py map` / `hp.py recall`)
    R = max(aw, ah) // 2 + 1
    cx, cy = ax + R, ay + R
    mp = {} if frames is not None else hp.call("map", x=cx, y=cy, r=R) or {}
    rows = fold(mp)
    mem = []
    for j in range(ah):
        row = []
        for i in range(aw):
            if ground[j][i] is not None:
                row.append(None)
                continue
            rj, ri = (ay + j) - (cy - R), (ax + i) - (cx - R)
            c = rows[rj][ri] if 0 <= rj < len(rows) and 0 <= ri < len(rows[rj]) else " "
            row.append(MEMSTATE.get(c, "charted"))
        mem.append(row)
    rc = {} if frames is not None else hp.call("recall", x=ax + aw / 2, y=ay + ah / 2, r=max(aw, ah) / 2 + 2) or {}
    for e in rc.get("entities") or []:
        if e.get("in_sight", e.get("live")):
            continue
        x, y = e["pos"]
        l, t, r, b = box(e["name"], e.get("dir"))
        if inside(x + l, y + t, x + r, y + b):
            items.append(dict(e, type="memory", etype=e.get("type"), box=[x + l, y + t, x + r, y + b], kind="memory"))
    return {"ok": True, "t": v.get("t"), "wall": time.time(), "surface": v.get("surface"), "mem": mem,
            "area": area, "area_src": src, "ground": ground, "items": items, "resources": res, "fluid": fluid,
            "me": {"name": me.get("name"), "pos": p.get("pos") or me.get("pos")},
            "view_rect": [vx, vy, VW, VH], "has_ground": bool(v.get("ground"))}


class H(BaseHTTPRequestHandler):
    area = None
    frames = None

    def log_message(self, *a):
        pass

    def send(self, code, body, ctype):
        b = body.encode("utf-8") if isinstance(body, str) else body
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(b)))
        self.end_headers()
        self.wfile.write(b)

    def do_GET(self):
        u = urlparse(self.path)
        if u.path in ("/", "/index.html"):
            self.send(200, open(os.path.join(HERE, "index.html"), encoding="utf-8").read(), "text/html; charset=utf-8")
        elif u.path == "/data":
            q = parse_qs(u.query)
            area = self.area
            if q.get("area"):
                try:
                    area = [int(float(s)) for s in q["area"][0].split(",")][:4]
                    assert len(area) == 4
                except Exception:
                    area = self.area
            try:
                d = snapshot(area, self.frames)
                d["demo"] = self.frames is not None
            except Exception as e:
                d = {"ok": False, "error": f"{type(e).__name__}: {e}"}
            self.send(200, json.dumps(d, ensure_ascii=False), "application/json; charset=utf-8")
        elif u.path == "/map":
            q = parse_qs(u.query)
            try:
                r = max(16, min(400, int(q.get("r", ["160"])[0])))
                d = ({"ok": False, "demo": True} if self.frames is not None else bigmap(r))
            except Exception as e:
                d = {"ok": False, "error": f"{type(e).__name__}: {e}"}
            self.send(200, json.dumps(d, ensure_ascii=False), "application/json; charset=utf-8")
        else:
            self.send(404, "not found", "text/plain")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=8765)
    ap.add_argument("--area", help="x0,y0,w,h (tiles)")
    ap.add_argument("--demo", action="store_true", help="离线展示内置冶炼样本，不连接游戏")
    o = ap.parse_args()
    if o.demo:
        sample = os.path.join(HERE, "..", "faiThink", "tests", "fixtures", "furnaces.json.gz")
        with gzip.open(sample, "rt", encoding="utf-8") as f:
            H.frames = json.load(f)["frames"]
    if o.area:
        H.area = [int(s) for s in o.area.split(",")]
    srv = ThreadingHTTPServer(("127.0.0.1", o.port), H)
    print(f"faiview on http://127.0.0.1:{srv.server_port}/  (HP_CTL={hp.CTL})", flush=True)
    srv.serve_forever()


if __name__ == "__main__":
    main()
