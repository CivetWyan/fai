"""hpd — the player daemon.

Joins a Factorio 2.1.26 server as an ordinary player (fnet.Client), keeps the session alive,
and runs the LIVE MIRROR: every S2C heartbeat -> tick closures -> replay records -> stdin of a
local headless Factorio (docker) that runs `--run-replay` on a replay-enabled copy of the
downloaded map (LD_PRELOAD replaypipe.so turns replay.dat into a pipe).  A read-only
perception script appended to the mirror's control.lua prints JSON lines ("HPJ {...}") with
what a human player can see; this daemon keeps the latest perception plus a "last seen"
memory per chunk, and serves a local TCP/JSON control socket (client: hp.py).

usage: python hpd.py --host 127.0.0.1 --port 34197 --name Claude [--ctl 47800]
"""
import nowin  # noqa: F401,E402  (no console windows for child processes)
import argparse
import heapq
import importlib
import inspect
import json
import math
import os
import shutil
import socketserver
import struct
import subprocess
import sys
import threading
import time
import traceback
import zipfile
from collections import deque

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, ".."))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(ROOT, "re"))
import fnet          # noqa: E402
import mirror        # noqa: E402
import replaysave    # noqa: E402
import walk_safety   # noqa: E402

IMAGE = os.environ.get("HP_MIRROR_IMAGE", "factoriotools/factorio:2.1.26")
# checksums of vanilla 2.1.26 + Space Age (core, prototype list); used when no local log is available
DEFAULT_CHECKSUMS = struct.pack("<II", 2148909959, 4281504388)

DIR8 = [(0, -1), (1, -1), (1, 0), (1, 1), (0, 1), (-1, 1), (-1, 0), (-1, -1)]   # defines.direction/2 order N..NW
S2 = 0.7071067811865475


def dir_vec(i):
    dx, dy = DIR8[i]
    if dx and dy:
        return dx * S2, dy * S2
    return float(dx), float(dy)


def win_path(p):
    try:
        return subprocess.run(["cygpath", "-w", p], capture_output=True, text=True).stdout.strip() or p
    except OSError:
        return p


# ======================================================================== net client
class LiveClient(fnet.Client):
    """fnet.Client that hands every in-order S2C heartbeat (already parsed by the
    engine's deserialiser) to the mirror feeder, so nothing is parsed twice."""

    def __init__(self, *a, sink=None, **k):
        super().__init__(*a, **k)
        self.sink = sink
        self.map_tick = None

    def process_hb(self, r, payload):
        super().process_hb(r, payload)
        if self.sink:
            self.sink(r)


class Feed:
    """closures -> (tick, [(type, player, data)]) exactly like mirror.Stream, from a parsed heartbeat."""

    def __init__(self):
        self.deseg = mirror.Desegmenter()
        self.last = None

    def ticks(self, r):
        out = []
        for cl in r["closures"]:
            t = cl["tick"]
            if self.last is not None and t <= self.last:
                continue
            self.last = t
            acts = [(a["type"], a["player"], a["data"]) for a in cl["actions"]]
            for s in cl["segments"]:
                a = self.deseg.add(s["raw"])
                if a:
                    acts.append(a)
            out.append((t, acts))
        return out


def fix_empty(x):
    """helpers.table_to_json writes empty Lua tables as {}: all our empty tables are lists."""
    if isinstance(x, dict):
        if not x:
            return []
        # This is the freshly decoded frame. Avoid duplicating every entity,
        # recipe and network at peak memory during the conversion.
        for key, value in x.items():
            x[key] = fix_empty(value)
    elif isinstance(x, list):
        for index, value in enumerate(x):
            x[index] = fix_empty(value)
    return x


# ======================================================================== mirror process
class Mirror:
    def __init__(self, d, mapzip, map_tick, name, workdir, tag=""):
        self.d, self.mapzip, self.map_tick, self.name = d, mapzip, map_tick, name
        self.work = workdir
        # unique per daemon instance (player name + control port): two daemons that use the same
        # player name (e.g. on different servers) must not remove each other's mirror container
        self.container = "hp-mirror-" + "".join(ch for ch in name.lower() if ch.isalnum()) + (f"-{tag}" if tag else "")
        self.proc = None
        self.lock = threading.Lock()
        self.pending = deque()
        self.cv = threading.Condition()
        self.alive = False
        self.started_wall = None
        self.loaded = False
        self.bytes_fed = 0
        self.last_fed_tick = None
        os.makedirs(workdir, exist_ok=True)
        # copy of everything fed to the mirror (replay records): offline reproduction of mirror problems
        self.fed_copy = open(os.path.join(workdir, "fed.bin"), "wb") if os.environ.get("HP_KEEP_FED", "1") == "1" else None

    def build(self):
        os.makedirs(self.work, exist_ok=True)
        dst = os.path.join(self.work, "mirror.zip")
        replaysave.make_replay_start(self.mapzip, dst, b"")
        lua = open(os.path.join(HERE, "perception.lua"), encoding="utf-8").read()
        lua = (lua.replace("__HP_NAME__", self.name.replace("\\", "\\\\").replace('"', '\\"'))
               .replace("__HP_COMPACT__", "1" if os.environ.get("HP_COMPACT") == "1" else "0")
               .replace("__HP_PRODUCTION__", "0" if os.environ.get("HP_PRODUCTION") == "0" else "1")
               .replace("__HP_VW__", str(self.d.view[0])).replace("__HP_VH__", str(self.d.view[1])))
        zin = zipfile.ZipFile(dst)
        root = zin.namelist()[0].split("/")[0]
        items = [(i, zin.read(i.filename)) for i in zin.infolist()]
        zin.close()
        with zipfile.ZipFile(dst, "w") as zo:
            for i, data in items:
                if i.filename == root + "/control.lua":
                    data = data + b"\n" + lua.encode("utf-8")
                zo.writestr(i, data, compress_type=i.compress_type)
        shutil.copy(os.path.join(ROOT, "mirror", "replaypipe.so"), os.path.join(self.work, "replaypipe.so"))
        os.makedirs(os.path.join(self.work, "mods"), exist_ok=True)
        ml = os.path.join(self.work, "mods", "mod-list.json")
        mods = [{"name": "base", "enabled": True}]
        for m, _v, _c in self.d.client.info.get("mods", []):
            if m != "base":
                mods.append({"name": m, "enabled": True})
        json.dump({"mods": mods}, open(ml, "w"), indent=1)

    def release_name(self):
        # An old replay can be stuck closing a blocked pipe. Do not leave a
        # live character without observations while waiting for Docker cleanup.
        try:
            subprocess.run(["docker", "rm", "-f", self.container], capture_output=True, timeout=8)
        except subprocess.TimeoutExpired:
            self.d.log(f"mirror name still busy: {self.container}")
            self.container += f"-{os.getpid()}-{time.monotonic_ns()}"

    def start(self):
        self.build()
        self.release_name()
        if self.d.stopping:
            return
        w = win_path(self.work)
        # stdin of `docker run -i` -> fifo -> engine (replaypipe redirects replay.dat reads to the fifo)
        sh = ("exec 3<&0; mkfifo /tmp/rp; cat <&3 >/tmp/rp & exec 3<&-; "
              "MIRROR_PIPE=/tmp/rp LD_PRELOAD=/w/replaypipe.so exec /opt/factorio/bin/x64/factorio "
              "--mod-directory /w/mods --run-replay /w/mirror.zip </dev/null")
        env = dict(os.environ, MSYS_NO_PATHCONV="1")
        self.proc = subprocess.Popen(
            ["docker", "run", "-i", "--rm", "--name", self.container, "-v", f"{w}:/w", "--entrypoint", "/bin/sh",
             IMAGE, "-c", sh], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            env=env, bufsize=0)
        self.alive = True
        self.started_wall = time.time()
        threading.Thread(target=self.reader, daemon=True, name="mirror-reader").start()
        threading.Thread(target=self.writer, daemon=True, name="mirror-writer").start()
        self.d.log(f"mirror started: {self.container} map tick {self.map_tick}")

    def push(self, ticks):
        rec = mirror.replay_records(ticks, self.map_tick)
        if ticks:
            self.last_fed_tick = ticks[-1][0]
        if rec:
            with self.cv:
                self.pending.append(rec)
                self.cv.notify()

    def writer(self):
        while self.alive:
            with self.cv:
                while not self.pending and self.alive:
                    self.cv.wait(0.5)
                if not self.alive:
                    return
                buf = b"".join(self.pending)
                self.pending.clear()
            try:
                self.proc.stdin.write(buf)
                self.bytes_fed += len(buf)
                if self.fed_copy:
                    self.fed_copy.write(buf)
                    self.fed_copy.flush()
            except (OSError, ValueError) as e:
                self.d.log(f"mirror stdin closed: {e}")
                self.alive = False
                self.d.on_mirror_dead("stdin closed")
                return

    def reader(self):
        # A decode failure must invalidate the mirror too. Otherwise its process
        # stays alive and blocks on stdout while the server keeps advancing.
        reason = "process ended"
        try:
            with open(os.path.join(self.work, "mirror.log"), "a", encoding="utf-8", errors="replace") as logf:
                self.read_frames(logf)
        except Exception as exc:
            reason = f"mirror reader {type(exc).__name__}: {exc}"
        finally:
            if self.alive:
                self.alive = False
                self.d.on_mirror_dead(reason)

    def read_frames(self, logf):
        for raw in self.proc.stdout:
            line = raw.decode("utf-8", "replace").rstrip("\r\n")
            if line.startswith("HPJ "):
                try:
                    msg = fix_empty(json.loads(line[4:]))
                except ValueError:
                    logf.write("BADJSON " + line[:300] + "\n")
                    continue
                self.d.on_perception(msg)
                del msg
                continue
            logf.write(line + "\n")
            logf.flush()
            low = line.lower()
            if "crc" in low and ("fail" in low or "mismatch" in low) or "desync" in low:
                self.d.on_desync(line)
            elif "error" in low and "Info" not in line:
                self.d.event("mirror_error", text=line[-300:])
            elif "Loading map" in line or "loading map" in low:
                self.d.log("mirror: " + line.strip()[:200])

    def stop(self):
        self.alive = False
        with self.cv:
            self.cv.notify_all()
        # Release the attached CLI first. An unread replay pipe can otherwise
        # leave docker rm waiting on the very process we are about to close.
        try:
            if self.proc:
                self.proc.kill()
        except OSError:
            pass
        try:
            subprocess.run(["docker", "rm", "-f", self.container], capture_output=True, timeout=8)
        except subprocess.TimeoutExpired:
            self.d.log(f"mirror cleanup timed out: {self.container}")


# ======================================================================== memory (last seen)
class Memory:
    """What the player has seen, kept per chunk.  Things that went out of sight are remembered exactly as last
    seen (recipe, status, wires, belts, pipes ...) and stay until the player sees the spot again without them
    (destroyed / mined / moved).  Built only from earlier live exports, never read from the mirror directly."""
    # never remembered: they wander off / vanish by themselves
    TRANSIENT = {"character", "unit", "item-entity", "combat-robot", "construction-robot", "logistic-robot",
                 "spider-unit", "segmented-unit", "projectile", "fire", "spider-leg", "explosion", "smoke-with-trigger",
                 "particle-source", "stream", "beam", "flying-text", "sticker", "highlight-box", "speech-bubble"}
    # remembered where they were last seen, but they can drive away
    VEHICLES = {"car", "spider-vehicle", "locomotive", "cargo-wagon", "fluid-wagon", "artillery-wagon"}
    MOBILE = TRANSIENT | VEHICLES      # (old name, kept for callers)
    # per-view network lists whose ids are only meaningful inside one view export
    NETKEYS = ("fluid_networks", "belt_lines", "rail_segments", "rail_blocks")

    def __init__(self):
        self.chunks = {}       # (surface, cx, cy) -> dict(tick, grid[32 str], ents, enemies, res, src, layout)
        self.charted = {}      # surface -> set((cx, cy))
        self.live_radar = {}   # surface -> chunks the game shows the force live right now (any source)
        self.live_view = {}    # surface -> live chunks of the last view export
        self.netsnap = {}      # (surface, view tick) -> {fluid_networks, belt_lines, rail_segments, rail_blocks, trains}
        self.circuits = {}     # (surface, network id) -> {"t": tick, **network}
        self.vehicles = {}     # (surface, unit) -> (cx, cy) chunk the vehicle is remembered in
        self.n_views = 0
        self.lock = threading.Lock()

    def chunk(self, surf, cx, cy):
        k = (surf, cx, cy)
        c = self.chunks.get(k)
        if c is None:
            c = {"tick": None, "grid": None, "ents": {}, "enemies": [], "res": {}, "src": None}
            self.chunks[k] = c
        return c

    def _vehicle_seen(self, surf, e, cx, cy):
        """a vehicle is in one place only: drop the copy remembered elsewhere"""
        u = e.get("u")
        if u is None or e.get("ty") not in self.VEHICLES:
            return
        old = self.vehicles.get((surf, u))
        if old and old != (cx, cy):
            oc = self.chunks.get((surf,) + old)
            if oc and oc.get("layout"):
                oc["layout"][:] = [r for r in oc["layout"] if r.get("u") != u]
        self.vehicles[(surf, u)] = (cx, cy)

    def add_view(self, m):
        surf = m["surface"]
        x0, y0 = m["origin"]
        W, H = m["size"]
        rows = m["grid"]
        t = m["t"]
        with self.lock:
            vis = {tuple(c) for c in m.get("chunks", [])}
            self.live_view[surf] = set(vis)
            full = set()
            for (cx, cy) in vis:
                c = self.chunk(surf, cx, cy)
                g = [list(r) for r in c["grid"]] if c["grid"] else [["?"] * 32 for _ in range(32)]
                for j in range(32):
                    y = cy * 32 + j
                    rj = y - y0
                    if not 0 <= rj < H:
                        continue
                    row = rows[rj]
                    for i in range(32):
                        x = cx * 32 + i
                        ri = x - x0
                        if 0 <= ri < W and row[ri] != "?":
                            g[j][i] = row[ri]
                c["grid"] = ["".join(r) for r in g]
                c["tick"] = t
                if x0 <= cx * 32 and cx * 32 + 32 <= x0 + W and y0 <= cy * 32 and cy * 32 + 32 <= y0 + H:
                    full.add((cx, cy))     # whole chunk on screen: its entity list is complete
                    c["src"] = "view"
                    c["ents"] = {}
                    c["enemies"] = []
            for e in m.get("entities", []):
                cx, cy = math.floor(e["pos"][0] / 32), math.floor(e["pos"][1] / 32)
                if (cx, cy) in full:
                    ents = self.chunk(surf, cx, cy)["ents"]
                    ents[e["name"]] = ents.get(e["name"], 0) + 1
            # the networks of this view (their ids are only valid inside this export)
            snap = {k: m[k] for k in self.NETKEYS if m.get(k)}
            if m.get("trains"):
                snap["trains"] = m["trains"]
            if snap:
                self.netsnap[(surf, t)] = snap
            for n in m.get("circuit_networks") or []:
                self.circuits[(surf, n["id"])] = dict(n, t=t)
            # layout memory: everything that stood there, with all its details, as last seen.  For the on-screen
            # part of every visible chunk, what is seen now replaces what was remembered (things that are gone
            # are dropped); everything else is kept as it was.
            complete = len(m.get("entities", [])) >= (m.get("entities_total") or 0)   # list not truncated
            by_chunk = {}
            for e in m.get("entities", []):
                if e.get("type") in self.TRANSIENT:
                    continue
                # the view lists everything with any part in a visible chunk (a machine half in sight is seen
                # whole); it is filed under the chunk its centre is in, even when that chunk is not live
                cx, cy = math.floor(e["pos"][0] / 32), math.floor(e["pos"][1] / 32)
                if True:
                    r = {"n": e["name"], "ty": e.get("type"), "p": e["pos"], "t": t, "ft": t, "full": e}
                    for k, kk in (("dir", "d"), ("quality", "q"), ("unit", "u"), ("ghost", "g")):
                        if e.get(k) is not None:
                            r[kk] = e[k]
                    by_chunk.setdefault((cx, cy), []).append(r)
            def in_rect(x, y):
                return x0 <= x < x0 + W and y0 <= y < y0 + H
            # remembered things that reach into the visible on-screen area but are not listed now: gone
            near = set(vis)
            for (cx, cy) in vis:
                near.update((cx + i, cy + j) for i in (-1, 0, 1) for j in (-1, 0, 1))
            for (cx, cy) in near | set(by_chunk):
                c = self.chunk(surf, cx, cy) if (cx, cy) in vis or (cx, cy) in by_chunk else self.chunks.get((surf, cx, cy))
                if c is None:
                    continue
                lay = c.setdefault("layout", [])
                seen = {(r["n"], r["p"][0], r["p"][1]) for r in by_chunk.get((cx, cy), [])}
                if complete:
                    def gone(r):
                        if (r["n"], r["p"][0], r["p"][1]) in seen:
                            return True        # replaced by the fresh row below
                        if (cx, cy) in vis and in_rect(*r["p"]):
                            return True
                        return any((i >> 5, j >> 5) in vis and in_rect(i + 0.5, j + 0.5)
                                   for i, j in self.footprint(r["n"], r.get("d"), r["p"][0], r["p"][1]))
                    lay[:] = [r for r in lay if not gone(r)]
                else:                  # truncated list: only refresh what was seen, never forget
                    lay[:] = [r for r in lay if (r["n"], r["p"][0], r["p"][1]) not in seen]
                for r in by_chunk.get((cx, cy), []):
                    self._vehicle_seen(surf, r, cx, cy)
                lay.extend(by_chunk.get((cx, cy), []))
            for e in m.get("enemies", []):
                cx, cy = math.floor(e[2] / 32), math.floor(e[3] / 32)
                if (cx, cy) in full:
                    self.chunk(surf, cx, cy)["enemies"].append(e)
            self.n_views += 1
            if self.n_views % 120 == 0:
                self._gc_snaps()

    def _gc_snaps(self):
        """drop network snapshots no remembered entity refers to any more"""
        used = set()
        for (s, _, _), c in self.chunks.items():
            for r in c.get("layout") or ():
                if "full" in r:
                    used.add((s, r["ft"]))
        for k in [k for k in self.netsnap if k not in used]:
            del self.netsnap[k]

    def add_radar(self, m):
        for o in m.get("other_surfaces") or []:       # other planets / platforms: same format
            self.add_radar(dict(o, t=m["t"]))
        surf = m["surface"]
        t = m["t"]
        with self.lock:
            if "live" in m:
                self.live_radar[surf] = {tuple(c) for c in m["live"]}
            for ch in m.get("chunks", []):
                cx, cy = ch["c"]
                c = self.chunk(surf, cx, cy)
                c["tick"] = t
                c["ents"] = {k: v for k, v in ch.get("e", [])}
                c["enemies"] = ch.get("en", [])
                c["res"] = {k: v for k, v in ch.get("r", [])}
                c["src"] = "radar"
                # the whole chunk was live: its walk grid and layout are the latest picture of it
                if ch.get("free"):
                    c["grid"] = ["." * 32] * 32
                elif ch.get("g"):
                    c["grid"] = list(ch["g"])
                if "l" in ch:
                    new = []
                    for r in ch["l"]:
                        if r[1] in self.TRANSIENT:
                            continue
                        e = {"n": r[0], "ty": r[1], "p": [r[2], r[3]], "t": t}
                        if len(r) > 4 and r[4] is not False and r[4] is not None:
                            e["d"] = r[4]
                        if len(r) > 5 and r[5] is not None:
                            e["u"] = r[5]
                        new.append(e)
                    lay = c.setdefault("layout", [])
                    # the radar only tells what stands where: keep the details (recipe, wires, ...) the view
                    # recorded for the same thing in the same place (vehicles: same id)
                    old_u = {}
                    for e in lay:
                        old_u[(e["n"], e["p"][0], e["p"][1])] = e
                        if e.get("ty") in self.VEHICLES and e.get("u") is not None:
                            old_u[("#", e["u"])] = e
                    for e in new:
                        o = old_u.get(("#", e["u"])) if "u" in e else None
                        o = o or old_u.get((e["n"], e["p"][0], e["p"][1]))
                        if o:
                            for k in ("u", "q", "g", "full", "ft"):
                                if k in o and k not in e:
                                    e[k] = o[k]
                        self._vehicle_seen(surf, e, cx, cy)
                    if ch.get("l_cut"):    # truncated: refresh what was listed, forget nothing
                        seen = {(e["n"], e["p"][0], e["p"][1]) for e in new}
                        lay[:] = [e for e in lay if (e["n"], e["p"][0], e["p"][1]) not in seen] + new
                    else:
                        lay[:] = new

    def add_charted(self, m):
        with self.lock:
            self.charted[m["surface"]] = {tuple(c) for c in m["chunks"]}
            for o in m.get("other_surfaces") or []:
                self.charted[o["surface"]] = {tuple(c) for c in o["chunks"]}

    def save(self, path):
        import pickle
        with self.lock:
            data = {"chunks": dict(self.chunks), "charted": dict(self.charted), "netsnap": dict(self.netsnap),
                    "circuits": dict(self.circuits), "vehicles": dict(self.vehicles)}
        tmp = path + ".tmp"
        with open(tmp, "wb") as f:
            pickle.dump(data, f)
        os.replace(tmp, path)

    def load(self, path):
        import pickle
        if os.path.exists(path):
            data = pickle.load(open(path, "rb"))
            self.chunks, self.charted = data["chunks"], data["charted"]
            self.netsnap = data.get("netsnap", {})
            self.circuits = data.get("circuits", {})
            self.vehicles = data.get("vehicles", {})

    def blocked(self, surf, x, y):
        cx, cy = x >> 5, y >> 5
        c = self.chunks.get((surf, cx, cy))
        if not c or not c["grid"]:
            return False                          # unknown: optimistic
        ch = c["grid"][y - cy * 32][x - cx * 32]
        return ch in "#w"

    # `rows`: what is on the ground, the same symbols in sight or not; `sight`: whether that tile is in sight now
    LEGEND = {".": "free ground", "#": "blocked (building / cliff / rock / tree ...)", "w": "water / void",
              "B": "building you can walk over (rail, belt, pipe ...)",
              "?": "charted (on the map) but this AI never saw it close up: contents unknown",
              " ": "never charted (black fog)", "@": "me"}
    SIGHT = {"o": "in sight now (live)",
             "x": "out of sight: shown as last seen; buildings are still there unless seen gone (hp.py recall)",
             " ": "never seen"}

    def is_live(self, surf, cx, cy):
        return (cx, cy) in self.live_radar.get(surf, ()) or (cx, cy) in self.live_view.get(surf, ())

    def ent_live(self, surf, e):
        """a building is in sight when any tile of it is in a live chunk"""
        if self.is_live(surf, math.floor(e["p"][0] / 32), math.floor(e["p"][1] / 32)):
            return True
        return any(self.is_live(surf, i >> 5, j >> 5) for i, j in {(i & ~31, j & ~31) for i, j in
                                                                   self.footprint(e["n"], e.get("d"), e["p"][0], e["p"][1])})

    _BOX = None

    @classmethod
    def footprint(cls, name, d, x, y):
        """tiles covered by an entity (collision box from gamedata, rotated for E/W)"""
        if cls._BOX is None:
            try:
                with open(os.path.join(HERE, "gamedata.json"), encoding="utf-8") as stream:
                    g = json.load(stream)["entities"]
                cls._BOX = {k: v.get("collision_box") for k, v in g.items()}
            except Exception:
                cls._BOX = {}
        b = cls._BOX.get(name) or [[-0.4, -0.4], [0.4, 0.4]]
        # Cliff prototypes include an orientation after the two corners.
        (l, t), (r, bt) = b[:2]
        if d in (4, 12):
            l, t, r, bt = t, l, bt, r
        return [(i, j) for i in range(math.floor(x + l + 0.05), math.ceil(x + r - 0.05))
                for j in range(math.floor(y + t + 0.05), math.ceil(y + bt - 0.05))]

    _SIGHT_O = str.maketrans({".": "o", "#": "o", "w": "o", "B": "o"})

    def ascii(self, surf, cx, cy, r):
        """(rows, sight): rows = what is on the ground (same symbols whether in sight or remembered),
        sight = 'o' in sight now / 'x' out of sight (remembered) / ' ' never seen.  See LEGEND / SIGHT.
        Built a chunk-row slice at a time (this runs while the 60 Hz network thread needs the GIL)."""
        charted = self.charted.get(surf, set())
        x0, y0 = int(cx) - r, int(cy) - r
        x1, y1 = x0 + 2 * r, y0 + 2 * r
        with self.lock:
            live = self.live_radar.get(surf, set()) | self.live_view.get(surf, set())
            # buildings remembered in each chunk (live chunks: just refreshed from the view / radar)
            occ, occ_live = set(), set()
            for kx in range((x0 >> 5) - 1, ((x1 - 1) >> 5) + 2):
                for ky in range((y0 >> 5) - 1, ((y1 - 1) >> 5) + 2):
                    for e in (self.chunks.get((surf, kx, ky)) or {}).get("layout") or ():
                        if e.get("g"):
                            continue                      # ghosts are not built
                        fp = self.footprint(e["n"], e.get("d"), e["p"][0], e["p"][1])
                        occ.update(fp)
                        if (kx, ky) in live or any((i >> 5, j >> 5) in live for i, j in fp):
                            occ_live.update(fp)           # part of it is in sight: the whole thing is
            kxs = range(x0 >> 5, ((x1 - 1) >> 5) + 1)
            rows, sight = [], []
            for y in range(y0, y1):
                ky, jj = y >> 5, y & 31
                rparts, sparts = [], []
                for kx in kxs:
                    a_ = max(x0, kx * 32) - kx * 32
                    b_ = min(x1, kx * 32 + 32) - kx * 32
                    c = self.chunks.get((surf, kx, ky))
                    g = c["grid"][jj][a_:b_] if c and c["grid"] else "?" * (b_ - a_)
                    unk = "?" if (kx, ky) in charted else " "
                    if unk != "?":
                        g = g.replace("?", " ")
                    rparts.append(g)
                    sg = g.translate(self._SIGHT_O)       # known cells -> 'o', unknown stay '?' / ' '
                    sg = sg.replace("?", " ")
                    if (kx, ky) not in live:
                        sg = sg.replace("o", "x")
                    sparts.append(sg)
                rows.append("".join(rparts))
                sight.append("".join(sparts))
            # overlay buildings you can walk over, and the in-sight tiles of half-visible buildings
            edits = {}
            for (x, y) in occ:
                if x0 <= x < x1 and y0 <= y < y1 and rows[y - y0][x - x0] == ".":
                    edits.setdefault(y - y0, []).append((x - x0, "B", (x, y) in occ_live))
            for (x, y) in occ_live:
                if x0 <= x < x1 and y0 <= y < y1 and sight[y - y0][x - x0] == "x":
                    edits.setdefault(y - y0, []).append((x - x0, None, True))
            for j, lst in edits.items():
                rr, ss = list(rows[j]), list(sight[j])
                for i, ch, lv in lst:
                    if ch:
                        rr[i] = ch
                    if lv and ss[i] == "x":
                        ss[i] = "o"
                rows[j], sight[j] = "".join(rr), "".join(ss)
        return rows, sight

    def recall(self, surf, x, y, r):
        """everything remembered in the square around (x, y), with all details as last seen (the same fields
        the live view gives), plus in_sight / last_seen.  Networks the rows refer to come along."""
        out, snaps, circ = [], {}, set()
        with self.lock:
            for cx in range(math.floor((x - r) / 32), math.floor((x + r) / 32) + 1):
                for cy in range(math.floor((y - r) / 32), math.floor((y + r) / 32) + 1):
                    c = self.chunks.get((surf, cx, cy))
                    for e in (c or {}).get("layout") or []:
                        live = self.ent_live(surf, e)
                        if not (abs(e["p"][0] - x) <= r and abs(e["p"][1] - y) <= r):
                            continue
                        row = dict(e.get("full") or {})
                        row.update({"name": e["n"], "pos": e["p"]})
                        if e.get("ty"):
                            row["type"] = e["ty"]
                        for kk, k in (("d", "dir"), ("q", "quality"), ("u", "unit"), ("g", "ghost")):
                            if kk in e:
                                row[k] = e[kk]
                        row["in_sight"] = live
                        row["last_seen"] = e["t"]
                        if "full" in e:
                            if e["ft"] != e["t"]:
                                row["details_as_of"] = e["ft"]   # seen there since, but only from afar (radar)
                            row["view"] = e["ft"]                 # networks: see networks[view]
                            snaps.setdefault(e["ft"], {"fluid_net": set(), "belt_line": set(), "seg": set()})
                            for k in ("fluid_net", "belt_line", "seg"):
                                if row.get(k) is not None:
                                    snaps[e["ft"]][k].add(row[k])
                            for w in (row.get("circuit_wires") or {}).values():
                                if w.get("net") is not None:
                                    circ.add(w["net"])
                        else:
                            row["details"] = "only seen from afar (radar / map): name, place and direction"
                        if e.get("ty") in self.VEHICLES and not live:
                            row["may_have_moved"] = True
                        out.append(row)
            nets = {}
            for ft, ids in snaps.items():
                sn = self.netsnap.get((surf, ft)) or {}
                d = {}
                fl = [n for n in sn.get("fluid_networks") or [] if n.get("id") in ids["fluid_net"]]
                bl = [n for n in sn.get("belt_lines") or [] if n.get("id") in ids["belt_line"]]
                rs = [n for n in sn.get("rail_segments") or [] if n.get("id") in ids["seg"]]
                blocks = {n.get("block") for n in rs}
                rb = [n for n in sn.get("rail_blocks") or [] if n.get("id") in blocks]
                for k, v in (("fluid_networks", fl), ("belt_lines", bl), ("rail_segments", rs), ("rail_blocks", rb)):
                    if v:
                        d[k] = v
                if d:
                    nets[ft] = d
            cn = [self.circuits[(surf, i)] for i in sorted(circ) if (surf, i) in self.circuits]
        return out, nets, cn

    def summary(self, surf, around=None, radius=8):
        out = []
        with self.lock:
            for (s, cx, cy), c in self.chunks.items():
                if s != surf:
                    continue
                if around and (abs(cx - around[0]) > radius or abs(cy - around[1]) > radius):
                    continue
                if not c["tick"]:
                    continue
                out.append({"chunk": [cx, cy], "in_sight": self.is_live(surf, cx, cy), "last_seen": c["tick"],
                            "src": c["src"], "entities": c["ents"], "enemies": len(c["enemies"]),
                            "resources": c["res"]})
        return out


# ======================================================================== daemon
class Daemon:
    def __init__(self, host, port, name, ctl_port=47800, view=(48, 28), rundir=None, auto_resync=True):
        self.host, self.port, self.name = host, port, name
        self.ctl_port = ctl_port
        self.view = view
        self.rundir = rundir or os.path.join(ROOT, "run", "".join(ch for ch in name if ch.isalnum()))
        os.makedirs(self.rundir, exist_ok=True)
        self.logf = open(os.path.join(self.rundir, "hpd.log" if ctl_port == 47800 else f"hpd_{ctl_port}.log"), "a",
                         encoding="utf-8")
        self.auto_resync = auto_resync
        self.client = None
        self.mirror = None
        self.memory = Memory()
        self.memory_path = os.path.join(self.rundir, f"memory_{host}_{port}.pkl".replace(":", "_"))
        try:
            self.memory.load(self.memory_path)
        except Exception:  # noqa: BLE001
            pass
        self.perc = {}               # kind -> latest message
        self.events = deque(maxlen=2000)
        self.ev_seq = 0
        self.ev_lock = threading.Lock()
        self.ev_cond = threading.Condition(self.ev_lock)   # wakes `subscribe` connections (push channel)
        self.w_enemies = {}          # unit -> {"name", "pos", "seen"}: moving enemies currently in sight
        self.w_surface = None
        self.w_alerts = None         # alert key -> row (None until the first watch message)
        self.w_health = None         # last own health, damage not yet reported, when it was last reported
        self.w_dmg = 0.0
        self.w_dmg_wall = 0.0
        self.recv_wall = {}          # server tick -> wall time we received its closure
        self.lag_hist = deque(maxlen=600)
        self.lag_samples = self.lag_ticks = 0
        self.lag_seconds = 0.0
        self.mirror_tick = None
        self.mirror_tick_wall = None
        self.caught_up = False
        self.tamper_next = False
        self.desyncs = 0
        self.resyncs = 0
        self.stopping = False
        self.shutdown_lock = threading.Lock()
        self.resync_lock = threading.Lock()
        self.walk_lock = threading.Lock()
        self.walk_cancel = False
        self.cmd_log = deque(maxlen=200)   # (exec_tick_estimate, walking dir vector or None)
        self.t0 = time.time()

    # ---------------------------------------------------------------- logging/events
    def log(self, m):
        line = f"[{time.strftime('%H:%M:%S')} {time.time() - self.t0:8.2f}] {m}"
        print(line, flush=True)
        try:
            self.logf.write(line + "\n")
            self.logf.flush()
        except ValueError:
            pass

    def event(self, kind, **kw):
        with self.ev_lock:
            self.ev_seq += 1
            e = {"seq": self.ev_seq, "kind": kind, "wall": round(time.time(), 2), **kw}
            if self.mirror_tick is not None and "tick" not in kw:
                e["tick"] = self.mirror_tick
            self.events.append(e)
            self.ev_cond.notify_all()
        if kind not in ("chat",):
            self.log(f"event {kind} {kw}")

    # ---------------------------------------------------------------- session
    def checksums(self):
        """core + prototype-list checksums for the server's mod set, computed by the local engine
        (cached in run/checksums.json); vanilla 2.1.26 + Space Age is built in."""
        import types
        info = fnet.Client.probe(types.SimpleNamespace(host=self.host, port=self.port))
        mods = sorted(m for m, _v, _c in info["mods"])
        key = ",".join(mods)
        if key == "base,elevated-rails,quality,recycler,space-age":
            return DEFAULT_CHECKSUMS
        cache = os.path.join(ROOT, "run", "checksums.json")
        db = json.load(open(cache)) if os.path.exists(cache) else {}
        if key in db:
            return bytes.fromhex(db[key])
        work = os.path.join(ROOT, "run", "cs_probe")
        os.makedirs(os.path.join(work, "mods"), exist_ok=True)
        json.dump({"mods": [{"name": m, "enabled": True} for m in mods] +
                   [{"name": m, "enabled": False} for m in ("elevated-rails", "quality", "recycler", "space-age")
                    if m not in mods]}, open(os.path.join(work, "mods", "mod-list.json"), "w"))
        r = subprocess.run(["docker", "run", "--rm", "-v", f"{win_path(work)}:/w", "--entrypoint",
                            "/opt/factorio/bin/x64/factorio", IMAGE, "--mod-directory", "/w/mods",
                            "--create", "/tmp/x.zip"], capture_output=True, text=True, errors="replace",
                           env=dict(os.environ, MSYS_NO_PATHCONV="1"), timeout=300)
        cs = fnet.local_checksums(r.stdout + r.stderr)
        db[key] = cs.hex()
        json.dump(db, open(cache, "w"))
        return cs

    def connect(self):
        self.feed = Feed()
        self.caught_up = False
        self.pre = []                # ticks received before the mirror is running
        self.client = LiveClient(self.host, self.port, username=self.name, checksums=self.checksums(),
                                 log=lambda m: self.log("net: " + m), sink=self.on_hb,
                                 save_dir=os.path.join(self.rundir, "maps"))
        self.client.connect()
        self.net_thread = threading.Thread(target=self.client.run, daemon=True, name="net")
        self.net_thread.start()
        self.event("connecting", host=self.host, port=self.port)
        # wait for the map, then start the mirror
        t_end = time.time() + 300
        while time.time() < t_end and not self.stopping:
            if self.client.state >= fnet.ST_LOADING and getattr(self.client, "saved_map", None):
                break
            time.sleep(0.1)
        else:
            raise TimeoutError("map download timed out")
        mt = self.client.map_tick
        self.log(f"map downloaded ({os.path.getsize(self.client.saved_map)} bytes), map tick {mt}")
        self.mirror = Mirror(self, self.client.saved_map, mt, self.name,
                             os.path.join(ROOT, "mirror_live", f"{os.path.basename(self.rundir)}-{self.ctl_port}"),
                             tag=str(self.ctl_port))
        self.mirror.start()
        with self.ev_lock:
            pre, self.pre = self.pre, None
        if pre:
            self.mirror.push(pre)
        t_end = time.time() + 60
        while time.time() < t_end and not (self.client.state >= fnet.ST_INGAME and self.client.closure_tick):
            time.sleep(0.1)
        self.event("ingame", player_index=self.client.player_index, map_tick=mt)
        self.joined_wall, self.stop_ignored = time.time(), 0

    def on_hb(self, r):
        now = time.time()
        ticks = self.feed.ticks(r)
        for t, _a in ticks:
            if t % 2 == 0:
                self.recv_wall[t] = now
        if len(self.recv_wall) > 4000:
            for k in sorted(self.recv_wall)[:2000]:
                del self.recv_wall[k]
        if not ticks:
            return
        if self.tamper_next and self.mirror and self.pre is None:
            # TEST ONLY: give the local mirror an action the server never had -> must desync
            self.tamper_next = False
            pi = self.client.player_index or 0
            ticks[0][1].append((70, pi, struct.pack("<dd", 1.0, 0.0)))
            self.log(f"TEST: tampered mirror input at tick {ticks[0][0]}")
        with self.ev_lock:
            if self.pre is not None:
                self.pre.extend(ticks)
                return
        if self.mirror:
            self.mirror.push(ticks)

    def on_desync(self, line):
        self.desyncs += 1
        self.event("desync", line=line[-300:])
        if self.auto_resync and not self.stopping:
            threading.Thread(target=self.resync, args=("desync",), daemon=True).start()

    def on_mirror_dead(self, why):
        self.event("mirror_dead", why=why)
        if self.auto_resync and not self.stopping:
            threading.Thread(target=self.resync, args=(why,), daemon=True).start()

    def resync(self, why):
        if not self.resync_lock.acquire(blocking=False):
            return
        try:
            self.log(f"RESYNC ({why}): leaving, re-downloading the map")
            self.resyncs += 1
            self.walk_cancel = True
            if self.mirror:
                self.mirror.stop()
            if self.client:
                self.client.stop_flag = True
                self.net_thread.join(5)
                self.client.leave()
            self.perc = {}
            self.mirror_tick = None
            time.sleep(2)
            for attempt in range(5):
                if self.stopping:
                    return
                try:
                    self.connect()
                    self.event("resynced", attempt=attempt)
                    return
                except Exception as e:  # noqa: BLE001
                    self.log(f"rejoin failed: {e}")
                    time.sleep(5)
        finally:
            self.resync_lock.release()

    def shutdown(self):
        # The stop handler and the main loop both wait for the same final save.
        with self.shutdown_lock:
            if not self.stopping:
                self._shutdown()

    def _shutdown(self):
        self.stopping = True
        self.walk_cancel = True
        with self.ev_cond:
            self.ev_cond.notify_all()
        if self.mirror:
            self.mirror.stop()
        if self.client:
            self.client.stop_flag = True
            try:
                self.net_thread.join(5)
                self.client.leave()
            except Exception:  # noqa: BLE001
                pass
        try:
            self.memory.save(self.memory_path)
        except Exception as e:  # noqa: BLE001
            self.log(f"memory save failed: {e}")
        if self.lag_samples:
            self.log("mirror_summary " + json.dumps(dict(
                samples=self.lag_samples, mean_lag_ticks=self.lag_ticks / self.lag_samples,
                mean_lag_ms=1000 * self.lag_seconds / self.lag_samples,
                desyncs=self.desyncs, resyncs=self.resyncs)))
        self.log("stopped")

    # ---------------------------------------------------------------- perception
    def on_perception(self, m):
        k = m.get("k")
        t = m.get("t")
        if k == "p" or k == "tick":
            self.mirror_tick = t
            self.mirror_tick_wall = time.time()
            w = self.recv_wall.get(t)
            if not self.caught_up and self.client and self.client.server_tick and                     self.client.server_tick - t < 30:
                self.caught_up = True
                self.lag_hist.clear()
                self.event("mirror_caught_up", tick=t, seconds=round(time.time() - self.mirror.started_wall, 1))
            if w is not None and self.caught_up and self.client and self.client.server_tick:
                seconds, ticks = time.time() - w, self.client.server_tick - t
                self.lag_hist.append((seconds, ticks))
                # The rolling history is short. Accumulate the same samples for a full run.
                self.lag_samples += 1
                self.lag_seconds += seconds
                self.lag_ticks += max(0, ticks)
            if k == "p":
                self.perc["p"] = m
            return
        if k == "watch":
            self.perc[k] = m
            if self.caught_up:              # while the mirror still replays old ticks it is not news yet
                self.on_watch(m)
            return
        if k == "bp_export":               # the opened blueprint item's export string (once per opening)
            self.perc[k] = m
            return
        if k in ("self", "inv", "view", "research", "world", "radar", "charted"):
            self.perc[k] = m
            if k == "self":
                self.on_self_health(m)
            if k == "view":
                self.memory.add_view(m)
            elif k == "radar":
                self.memory.add_radar(m)
            elif k == "charted":
                self.memory.add_charted(m)
            elif k == "research" and "researched" in m:
                self.perc["research_full"] = m
            return
        if k == "error":
            self.event("perception_error", where=m.get("where"), err=m.get("err"))
            return
        # chat, died, joined, left, research_finished, ...
        m2 = dict(m)
        m2.pop("k", None)
        self.event(k, **m2)

    # ---------------------------------------------------------------- push events (what a player would notice)
    def on_watch(self, m):
        """Diff the 10-tick watch export into events: moving enemies coming into / going out of what the
        force sees, alerts appearing / going away. Facts only; nothing here decides anything."""
        now = time.time()
        surf = m.get("surface")
        if surf != self.w_surface:
            self.w_surface, self.w_enemies = surf, {}
        me = self.my_pos()
        mx, my = (me[1], me[2]) if me else (0.0, 0.0)

        def dist(p):
            return round(((p[0] - mx) ** 2 + (p[1] - my) ** 2) ** 0.5, 1)
        seen, new = {}, []
        for u, name, x, y, hp in m.get("enemies") or []:
            seen[u] = (name, [x, y], hp)
            if u not in self.w_enemies:
                new.append({"unit": u, "name": name, "pos": [x, y], "health": hp, "dist": dist([x, y])})
            self.w_enemies[u] = {"name": name, "pos": [x, y], "seen": now}
        if new:
            new.sort(key=lambda r: r["dist"])
            self.event("enemy_sighted", **({"already_there": True} if self.w_alerts is None else {}), surface=surf, count=len(new), in_sight=len(seen),
                       nearest=new[0]["dist"], names=self._names(new), enemies=new[:20],
                       **({"cut": True} if m.get("enemies_cut") else {}))
        gone = [(u, r) for u, r in self.w_enemies.items() if u not in seen and now - r["seen"] > 2.0]
        if gone:
            for u, _ in gone:
                del self.w_enemies[u]
            self.event("enemy_out_of_sight", surface=surf, count=len(gone), in_sight=len(seen),
                       enemies=[{"unit": u, "name": r["name"], "last_pos": r["pos"]} for u, r in gone[:20]])
        # alerts: same alert = same type / thing / place / text (its tick moves while it keeps happening)
        cur = {}
        for a in m.get("alerts") or []:
            key = json.dumps([a.get("surface"), a.get("type"), a.get("unit") or a.get("pos"), a.get("proto"),
                              a.get("message")], default=str)
            cur[key] = a
        # the game drops and re-adds some alerts every few seconds (train_no_path ...): an alert counts as
        # gone only after 3 s without it, and coming back within that time is not news
        first = self.w_alerts is None
        if first:
            self.w_alerts = {}
        for k, a in cur.items():
            if k not in self.w_alerts:
                if first:
                    self.event("alert", already_there=True, **a)
                else:
                    self.event("alert", **a)
            self.w_alerts[k] = {"row": a, "seen": now}
        for k, r in list(self.w_alerts.items()):
            if k not in cur and now - r["seen"] > 3.0:
                del self.w_alerts[k]
                a = r["row"]
                self.event("alert_cleared", **{x: a.get(x) for x in ("surface", "type", "target", "pos", "unit",
                                                                    "proto", "message") if a.get(x) is not None})

    @staticmethod
    def _names(rows):
        c = {}
        for r in rows:
            c[r["name"]] = c.get(r["name"], 0) + 1
        return c

    def on_self_health(self, m):
        """Own character losing health: one 'self_damaged' event per second at most (summed)."""
        h = m.get("health")
        if h is None or not self.caught_up:
            self.w_health = None
            return
        prev, self.w_health = self.w_health, h
        if prev is not None and h < prev:
            self.w_dmg += prev - h
        now = time.time()
        if self.w_dmg > 0 and now - self.w_dmg_wall >= 1.0:
            self.event("self_damaged", lost=round(self.w_dmg, 1), health=h, max_health=m.get("max_health"),
                       pos=m.get("char_pos") or m.get("pos"))
            self.w_dmg, self.w_dmg_wall = 0.0, now

    def subscribe(self, wfile, since=None, kinds=None, keepalive=15.0):
        """Push channel: keeps the control connection open and writes each event as one JSON line the moment
        it happens (plus {"kind":"keepalive"} when quiet). `since` = last seq the caller saw (default: now)."""
        kinds = set(kinds) if kinds else None
        with self.ev_lock:
            last = self.ev_seq if since is None else int(since)
        wfile.write((json.dumps({"kind": "subscribed", "seq": last, "kinds": sorted(kinds) if kinds else None})
                     + "\n").encode())
        wfile.flush()
        while not self.stopping:
            with self.ev_cond:
                self.ev_cond.wait_for(lambda: self.ev_seq > last or self.stopping, timeout=keepalive)
                batch = [e for e in self.events if e["seq"] > last]
                if batch:
                    last = batch[-1]["seq"]
            batch = [e for e in batch if kinds is None or e["kind"] in kinds]
            if not batch:
                batch = [{"kind": "keepalive", "seq": last, "wall": round(time.time(), 2)}]
            wfile.write("".join(json.dumps(e, default=str, ensure_ascii=False) + "\n" for e in batch).encode())
            wfile.flush()

    def lag(self):
        if not self.lag_hist:
            return None
        ms = sorted(x[0] for x in self.lag_hist)
        tk = sorted(x[1] for x in self.lag_hist)
        n = len(ms)
        return {"ms_p50": round(ms[n // 2] * 1000), "ms_p95": round(ms[int(n * 0.95)] * 1000),
                "ms_max": round(ms[-1] * 1000), "ticks_p50": tk[n // 2], "ticks_max": tk[-1], "n": n}

    def status(self):
        c = self.client
        return {"name": self.name, "server": f"{self.host}:{self.port}",
                "net_state": c.state if c else None, "player_index": c.player_index if c else None,
                "server_tick": c.server_tick if c else None, "closure_tick": c.closure_tick if c else None,
                "mirror_tick": self.mirror_tick,
                "mirror_alive": bool(self.mirror and self.mirror.alive),
                "lag": self.lag(), "desyncs": self.desyncs, "resyncs": self.resyncs,
                "map_tick": self.mirror.map_tick if self.mirror else None,
                "resent": c.resent if c else None, "requested": c.requested if c else None}

    # ---------------------------------------------------------------- actions
    def queue(self, atype, data=b""):
        self.client.queue_action(int(atype), bytes(data))

    def exec_tick_now(self):
        """tick at which an action queued now will be executed (next closure we send)."""
        c = self.client
        return (c.closure_tick or c.server_tick or 0) + 1

    def set_walk(self, vec):
        if vec is None:
            self.queue(1, b"")
        else:
            self.queue(70, struct.pack("<dd", vec[0], vec[1]))
        self.cmd_log.append((self.exec_tick_now(), vec))

    def my_pos(self):
        """(tick, x, y) of our character in the mirror (latest)."""
        p = self.perc.get("p")
        if not p or "pos" not in p:
            return None
        return p["t"], p["pos"][0], p["pos"][1]

    def predict_pos(self):
        """mirror position advanced to the execution tick of a command sent now, assuming the
        walking commands we issued (free motion, no collisions)."""
        mp = self.my_pos()
        if not mp:
            return None
        t, x, y = mp
        speed = (self.perc.get("self") or {}).get("speed") or 0.15
        p = self.perc.get("p")
        cur = None
        if p and p.get("walking"):
            cur = dir_vec(p["dir"] // 2) if p.get("dir") is not None else None
        target_t = self.exec_tick_now()
        cmds = [c for c in self.cmd_log if c[0] > t]
        tt = t
        for ct, vec in cmds + [(target_t, "end")]:
            ct = min(ct, target_t)
            if ct > tt and cur:
                x += cur[0] * speed * (ct - tt)
                y += cur[1] * speed * (ct - tt)
            tt = max(tt, ct)
            if vec == "end":
                break
            cur = vec
        return x, y

    def walk(self, tx, ty, tol=0.6, timeout=120):
        """walk to (tx, ty); after stopping, the real (mirror) position is checked and the
        walk is corrected if the in-flight prediction was off (up to 3 times)."""
        t_end = time.time() + timeout
        r = None
        s = self.perc.get("self") or {}
        if s.get("in_hub") or s.get("physical_kind") == "platform":
            # vanilla 2.1: a player on a space platform sits inside the hub (character stored, remote
            # controller); there is no input action that leaves the hub, so there is no body to walk.
            return {"result": "on_platform", "pos": None, "physical_surface": s.get("physical_surface"),
                    "why": "the character is inside the space platform hub and cannot walk on the deck; "
                           "build with remote_view/pan_view + platform_build (hub construction)"}
        if s.get("controller") == "remote":
            return {"result": "remote_view", "pos": None,
                    "why": "remote view is open (camera, not the body): close_remote_view first"}
        for attempt in range(4):
            r = self._walk(tx, ty, tol, max(1.0, t_end - time.time()))
            if r["result"] != "arrived" or not r["pos"]:
                return r
            err = math.hypot(r["pos"][0] - tx, r["pos"][1] - ty)
            if err <= max(tol * 1.5, 0.8):
                r["corrections"] = attempt
                return r
            self.event("walk_correction", err=round(err, 2), attempt=attempt)
        r["result"] = "imprecise"
        return r

    @staticmethod
    def _pursuit(poly, x, y, look=0.6):
        """pure pursuit on a polyline: closest point to (x, y) on the first few segments, then the
        point `look` tiles further along. Returns (target, index of the segment we are on)."""
        best = None
        for i in range(min(len(poly) - 1, 3)):
            (ax, ay), (bx, by) = poly[i], poly[i + 1]
            vx, vy = bx - ax, by - ay
            ln2 = vx * vx + vy * vy
            t = 0.0 if ln2 < 1e-9 else max(0.0, min(1.0, ((x - ax) * vx + (y - ay) * vy) / ln2))
            px, py = ax + vx * t, ay + vy * t
            d = math.hypot(x - px, y - py)
            if best is None or d < best[0] - 1e-6:
                best = (d, i, t)
        if best is None:
            return poly[-1], 0
        _, i, t = best
        (ax, ay), (bx, by) = poly[i], poly[i + 1]
        seg = math.hypot(bx - ax, by - ay)
        rem = look + t * seg
        j = i
        while j < len(poly) - 1:
            (ax, ay), (bx, by) = poly[j], poly[j + 1]
            seg = math.hypot(bx - ax, by - ay)
            if rem <= seg and seg > 1e-9:
                return (ax + (bx - ax) * rem / seg, ay + (by - ay) * rem / seg), i
            rem -= seg
            j += 1
        return poly[-1], i

    def _walk(self, tx, ty, tol=0.6, timeout=120):
        """Path following: the A* path is a polyline through tile centres (straight / 45 degree legs
        only); we steer with pure pursuit (8 keyboard directions) so the body stays within ~0.25 tile
        of that line and fits through 1-tile gaps. Stuck = the real (mirror) position moved < 0.25
        tile in 1.2 s while walking: first recentre on the current tile and replan; only a second
        stuck at the same place marks the tile ahead as blocked."""
        with self.walk_lock:
            self.walk_cancel = False
            surf = (self.perc.get("self") or {}).get("surface", "nauvis")
            t_end = time.time() + timeout
            poly = None
            last_plan = 0
            last_dir = None
            avoid = set()
            hist = deque()               # (wall, x, y) of the mirror position while walking
            stuck_at = {}                # tile -> times stuck there
            result = "timeout"
            hazard_view = None
            costs, moving = {}, []
            yield_since = None
            while time.time() < t_end:
                if self.walk_cancel:
                    result = "cancelled"
                    break
                pp = self.predict_pos()
                if pp is None:
                    time.sleep(0.1)
                    continue
                x, y = pp
                if math.hypot(tx - x, ty - y) <= tol:
                    result = "arrived"
                    break
                if poly is None or time.time() - last_plan > (0.35 if costs else 1.0):
                    view = self.perc.get("view")
                    if view is not hazard_view:
                        costs, moving = walk_safety.observe(view, surf)
                        hazard_view = view
                    path = self.plan(surf, (x, y), (tx, ty), avoid, costs=costs)
                    if path is None and avoid:
                        avoid.clear()          # temporary stuck marks may have walled us in
                        path = self.plan(surf, (x, y), (tx, ty), avoid, costs=costs)
                    last_plan = time.time()
                    if path is None:
                        result = "no_path"
                        break
                    if walk_safety.hold((x, y), path, costs, moving):
                        if yield_since is None:
                            yield_since = last_plan
                            self.set_walk(None)
                            last_dir = None
                            hist.clear()
                        if last_plan - yield_since > 6:
                            result = "unsafe_crossing"
                            break
                        poly = None
                        time.sleep(.14)
                        continue
                    yield_since = None
                    poly = [(math.floor(x) + 0.5, math.floor(y) + 0.5)] + path
                (wx, wy), _seg = self._pursuit(poly, x, y)
                if math.hypot(tx - x, ty - y) < 0.7:
                    wx, wy = tx, ty
                dx, dy = wx - x, wy - y
                ang = math.atan2(dx, -dy)                   # 0 = north, clockwise
                d8 = int(round(ang / (math.pi / 4))) % 8
                if d8 != last_dir:
                    self.set_walk(dir_vec(d8))
                    last_dir = d8
                # stuck detection on the mirror (real) position: movement, not distance to the goal
                # (a detour may lead away from the goal for a while)
                mp = self.my_pos()
                now = time.time()
                if mp:
                    hist.append((now, mp[1], mp[2]))
                    while hist and now - hist[0][0] > 1.2:
                        hist.popleft()
                    if len(hist) > 5 and now - hist[0][0] > 1.0 and                             math.hypot(mp[1] - hist[0][1], mp[2] - hist[0][2]) < 0.25:
                        tile = (math.floor(mp[1]), math.floor(mp[2]))
                        n = stuck_at[tile] = stuck_at.get(tile, 0) + 1
                        if n >= 2:
                            # blocked by something not in our map: mark the tile ahead and replan
                            ax, ay = math.floor(mp[1] + dir_vec(d8)[0] * 0.8), math.floor(mp[2] + dir_vec(d8)[1] * 0.8)
                            if (ax, ay) != tile:
                                avoid.add((ax, ay))
                            self.event("walk_stuck", at=[round(mp[1], 2), round(mp[2], 2)], mark=[ax, ay])
                        else:
                            self.event("walk_stuck", at=[round(mp[1], 2), round(mp[2], 2)], recentre=True)
                        self._recentre(mp[1], mp[2])
                        last_dir = None
                        poly = None
                        hist.clear()
                time.sleep(1 / 30)
            self.set_walk(None)
            stop_tick = self.exec_tick_now()
            t_wait = time.time() + 3
            while time.time() < t_wait and (self.mirror_tick or 0) < stop_tick + 2:
                time.sleep(0.05)
            for _again in range(3):     # the character must really have stopped (seen it keep running)
                t_w = time.time() + 0.5
                while time.time() < t_w and ((self.perc.get("p") or {}).get("t") or 0) < stop_tick + 2:
                    time.sleep(0.03)
                if not (self.perc.get("p") or {}).get("walking"):
                    break
                self.event("walk_stop_resent", attempt=_again, pos=list((self.my_pos() or (0, 0, 0))[1:]))
                self.set_walk(None)
                stop_tick = self.exec_tick_now()
            else:
                # 3 stops ignored: seen only after the server raised then lowered our latency (1 -> 16 -> 1);
                # from then on every input lands late (a fresh join walks exactly). Self-heal: rejoin.
                t_w = time.time() + 1.5
                while time.time() < t_w and (self.perc.get("p") or {}).get("walking"):
                    time.sleep(0.05)
                # right after a (re)join the mirror still replays old ticks and "walking" is stale: don't
                # count that (2026-12-10 09:17 a rejoin 30 s after the previous one killed the daemon)
                fresh = time.time() - getattr(self, "joined_wall", 0) < 90 or not self.caught_up
                self.stop_ignored = getattr(self, "stop_ignored", 0) + (0 if fresh else 1)
                if self.stop_ignored >= 2 and time.time() - getattr(self, "last_heal", 0) > 120:
                    self.last_heal = time.time()
                    self.stop_ignored = 0
                    self.event("input_lag_heal", why="StopWalking ignored repeatedly; rejoining")
                    threading.Thread(target=self.resync, args=("input_lag",), daemon=True).start()
            mp = self.my_pos()
            return {"result": result, "pos": [mp[1], mp[2]] if mp else None, "target": [tx, ty]}

    def _recentre(self, x, y, max_s=0.6):
        """wedged on a corner: walk to the centre of the tile we are on (that tile is free), then stop."""
        cx, cy = math.floor(x) + 0.5, math.floor(y) + 0.5
        t_end = time.time() + max_s
        last = None
        while time.time() < t_end and not self.walk_cancel:
            pp = self.predict_pos()
            if not pp or math.hypot(cx - pp[0], cy - pp[1]) < 0.12:
                break
            d8 = int(round(math.atan2(cx - pp[0], -(cy - pp[1])) / (math.pi / 4))) % 8
            if d8 != last:
                self.set_walk(dir_vec(d8))
                last = d8
            time.sleep(1 / 60)
        self.set_walk(None)
        time.sleep(0.1)

    def plan(self, surf, start, goal, avoid=(), max_nodes=60000, margin=48, escape=None, *, costs=None):
        """A* on the 1-tile grid from perceived / remembered occupancy (8-connected,
        no corner cutting).  Unknown tiles are assumed walkable (replanned as we see them).
        If no path is found, retries once letting the first steps cross the (partly occupied)
        tiles right around the start: the character (0.4 wide) can squeeze out of gaps the
        1-tile grid calls solid - otherwise a player standing between buildings is 'enclosed'."""
        if costs is None:
            costs, _ = walk_safety.observe(self.perc.get("view"), surf)
        if escape is None:
            p = self.plan(surf, start, goal, avoid, max_nodes, margin, escape=frozenset(), costs=costs)
            if p is not None:
                return p
            sx0, sy0 = math.floor(start[0]), math.floor(start[1])
            esc = frozenset((sx0 + dx, sy0 + dy) for dx in (-1, 0, 1) for dy in (-1, 0, 1))
            return self.plan(surf, start, goal, avoid, max_nodes, margin, escape=esc, costs=costs)
        sx, sy = math.floor(start[0]), math.floor(start[1])
        gx, gy = math.floor(goal[0]), math.floor(goal[1])
        mem = self.memory
        belts = getattr(costs, "belts", {})

        bx0, bx1 = min(sx, math.floor(goal[0])) - margin, max(sx, math.floor(goal[0])) + margin
        by0, by1 = min(sy, math.floor(goal[1])) - margin, max(sy, math.floor(goal[1])) + margin

        def blocked(x, y):
            # search window bounded around start/goal (unknown space is optimistic, so an
            # enclosed goal would otherwise make the search unbounded)
            if x < bx0 or x > bx1 or y < by0 or y > by1:
                return True
            if (x, y) in escape:
                return False
            return (x, y) in avoid or mem.blocked(surf, x, y)
        if blocked(gx, gy):
            # goal tile blocked (e.g. walking next to an entity): accept the nearest free tile that
            # is actually reachable (the closest one can be a pocket enclosed by machines)
            cands = sorted({(math.hypot(ddx, ddy), gx + ddx, gy + ddy) for ddx in range(-5, 6)
                            for ddy in range(-5, 6) if not blocked(gx + ddx, gy + ddy)})
            for _d, cx, cy in cands[:8]:
                p = self.plan(surf, start, (cx + 0.5, cy + 0.5), avoid, max_nodes // 2, margin, escape=escape, costs=costs)
                if p is not None:
                    return p
            return None
        if (sx, sy) == (gx, gy):
            return [(goal[0], goal[1])]
        h = lambda x, y: max(abs(x - gx), abs(y - gy)) + 0.4142 * min(abs(x - gx), abs(y - gy))  # noqa: E731
        openq = [(h(sx, sy), 0.0, sx, sy)]
        came = {(sx, sy): None}
        g = {(sx, sy): 0.0}
        n = 0
        found = False
        while openq:
            f, gc, x, y = heapq.heappop(openq)
            if (x, y) == (gx, gy):
                found = True
                break
            if gc > g.get((x, y), 1e18):
                continue
            n += 1
            if n > max_nodes:
                break
            if n % 2000 == 0:
                time.sleep(0)          # let the 60 Hz network thread run
            for ddx, ddy in DIR8:
                nx, ny = x + ddx, y + ddy
                if blocked(nx, ny):
                    continue
                if ddx and ddy and (blocked(x + ddx, y) or blocked(x, y + ddy)):
                    continue
                ng = gc + (1.4142 if ddx and ddy else 1.0) + costs.get((nx, ny), 0)
                # Parallel output belts often run in opposite directions. Use
                # the helpful one first, while keeping narrow aisles passable.
                if belts and (flow := belts.get((nx, ny))):
                    dot = flow[0] * ddx + flow[1] * ddy
                    ng += 1.35 if dot < 0 else .18 if not dot else .03
                if ng < g.get((nx, ny), 1e18):
                    g[(nx, ny)] = ng
                    came[(nx, ny)] = (x, y)
                    heapq.heappush(openq, (ng + h(nx, ny), ng, nx, ny))
        if not found:
            return None
        cells = []
        c = (gx, gy)
        while c:
            cells.append(c)
            c = came[c]
        cells.reverse()
        # keep only turning points (direction changes)
        pts = []
        for i in range(1, len(cells)):
            if i == len(cells) - 1:
                pts.append(cells[i])
                break
            d1 = (cells[i][0] - cells[i - 1][0], cells[i][1] - cells[i - 1][1])
            d2 = (cells[i + 1][0] - cells[i][0], cells[i + 1][1] - cells[i][1])
            if d1 != d2:
                pts.append(cells[i])
        path = [(px + 0.5, py + 0.5) for px, py in pts]
        if path:
            path[-1] = (goal[0], goal[1]) if (gx, gy) == (math.floor(goal[0]), math.floor(goal[1])) else path[-1]
        return path

    # ---------------------------------------------------------------- views for the CLI
    def look(self):
        s = self.perc.get("self") or {}
        v = self.perc.get("view") or {}
        inv = self.perc.get("inv") or {}
        res = self.perc.get("research") or {}
        world = self.perc.get("world") or {}
        pos = s.get("pos")
        ents = v.get("entities", [])
        counts = {}
        for e in ents:
            counts[e["name"]] = counts.get(e["name"], 0) + 1
        near = []
        if pos:
            for e in ents:
                d = math.hypot(e["pos"][0] - pos[0], e["pos"][1] - pos[1])
                near.append((d, e))
            near.sort(key=lambda x: x[0])
        main = (inv.get("main") or {}).get("slots", [])
        tot = {}
        for row in main:
            k = row[1] + (("@" + row[3]) if len(row) > 3 else "")
            tot[k] = tot.get(k, 0) + row[2]
        resl = []
        for r in v.get("resources", []):
            if pos and r["tiles"]:
                nt = min(r["tiles"], key=lambda t: (t[0] + 0.5 - pos[0]) ** 2 + (t[1] + 0.5 - pos[1]) ** 2)
            else:
                nt = None
            resl.append({"name": r["name"], "tiles": r["count"], "amount": r["amount"], "nearest": nt})
        return {
            "tick": s.get("t"), "status": self.status(),
            "self": {k: s.get(k) for k in ("surface", "planet", "pos", "health", "max_health", "controller",
                                           "walking", "mining", "cursor", "selected", "vehicle", "crafting_queue",
                                           "opened_gui_type", "ticks_to_respawn")},
            "inventory": tot, "inventory_free": (inv.get("main") or {}).get("free"),
            "opened": inv.get("opened"),
            "research": {k: res.get(k) for k in ("current", "progress", "queue", "researched_count")},
            "entity_counts": counts, "entities_total": v.get("entities_total"),
            "nearest_entities": [{"name": e["name"], "pos": e["pos"], "d": round(d, 1),
                                  **({"status": e["status"]} if "status" in e else {}),
                                  **({"recipe": e["recipe"]} if "recipe" in e else {})} for d, e in near[:15]],
            "resources": resl, "trees": len(v.get("trees", [])), "rocks": len(v.get("rocks", [])),
            "enemies": v.get("enemies", [])[:20],
            "blocking_tiles": v.get("blocking_tiles"),
            "players": [{k: p.get(k) for k in ("name", "connected", "pos")} for p in world.get("players", [])],
            "alerts": world.get("alerts", [])[:10],
            "platforms": world.get("platforms", []),
        }

    def get_events(self, since=0, limit=200):
        with self.ev_lock:
            return [e for e in self.events if e["seq"] > since][-limit:]

    # ---------------------------------------------------------------- plug-in actions
    def act(self, name, args, modules=("actions_core", "actions_adv", "player_skills")):
        """Look `name` up in actions_core / actions_adv (reloaded when changed) and run it.
        The function may: return (type_id, bytes) or a list of them (queued in order), or
        take an `hp` / `daemon` parameter and act itself (its return value is passed back)."""
        fn = None
        # skills_ext imports from skills: when skills.py is reloaded, reload them too
        # (otherwise they keep the old SkillError class and helper functions)
        base = sys.modules.get("skills")
        bp = os.path.join(HERE, "skills.py")
        if base is not None and os.path.exists(bp) and getattr(base, "_hp_mtime", None) != os.path.getmtime(bp):
            for dep in ("skills_ext",):
                if dep in sys.modules:
                    sys.modules[dep]._hp_mtime = None
        for modname in modules:
            try:
                mod = sys.modules.get(modname)
                path = os.path.join(HERE, modname + ".py")
                if not os.path.exists(path):
                    continue
                mt = os.path.getmtime(path)
                if mod is None or getattr(mod, "_hp_mtime", None) != mt:
                    mod = importlib.import_module(modname) if mod is None else importlib.reload(mod)
                    mod._hp_mtime = mt
                fn = getattr(mod, name, None)
                if callable(fn):
                    break
                fn = None
            except Exception as e:  # noqa: BLE001
                return {"error": f"import {modname}: {e}"}
        if fn is None:
            return {"error": f"no action named {name!r} in actions_core/actions_adv"}
        if isinstance(args, list):
            a, kw = args, {}
        elif isinstance(args, dict):
            a, kw = [], dict(args)
        elif args is None:
            a, kw = [], {}
        else:
            a, kw = [args], {}
        try:
            params = inspect.signature(fn).parameters
            for pn in ("hp", "daemon"):
                if pn in params:
                    kw[pn] = self
        except (TypeError, ValueError):
            pass
        res = fn(*a, **kw)
        queued = []

        def q(item):
            t, d = item
            if isinstance(d, str):
                d = bytes.fromhex(d)
            self.queue(int(t), d)
            queued.append([int(t), bytes(d).hex()])
        if isinstance(res, tuple) and len(res) == 2 and isinstance(res[0], int):
            q(res)
            return {"queued": queued}
        if isinstance(res, list) and res and all(isinstance(x, tuple) and len(x) == 2 for x in res):
            for x in res:
                q(x)
            return {"queued": queued}
        try:
            json.dumps(res)
            return {"result": res}
        except TypeError:
            return {"result": repr(res)}


# ======================================================================== control socket
class Handler(socketserver.StreamRequestHandler):
    def handle(self):
        d = self.server.daemon
        for line in self.rfile:
            try:
                req = json.loads(line)
                if req.get("cmd") == "subscribe":      # push channel: this connection now only streams events
                    a = req.get("args") or {}
                    try:
                        d.subscribe(self.wfile, a.get("since"), a.get("kinds"))
                    except OSError:
                        pass
                    return
                resp = dispatch(d, req)
            except Exception as e:  # noqa: BLE001
                resp = {"error": f"{type(e).__name__}: {e}", "trace": traceback.format_exc()[-1500:]}
            try:
                self.wfile.write((json.dumps(resp, default=str) + "\n").encode())
                self.wfile.flush()
            except OSError:
                return


def dispatch(d, req):
    cmd = req.get("cmd")
    a = req.get("args") or {}
    if cmd == "ping":
        return {"ok": True}
    if cmd == "status":
        return d.status()
    if cmd == "look":
        return d.look()
    if cmd == "state":
        kinds = a.get("kinds") or ["self", "inv", "research"]
        return {k: d.perc.get(k) for k in kinds}
    if cmd == "perception":
        return d.perc.get(a.get("kind", "self"))
    if cmd == "memory":
        s = d.perc.get("self") or {}
        pos = s.get("pos") or [0, 0]
        surf = a.get("surface") or s.get("surface", "nauvis")
        if a.get("x") is not None and a.get("y") is not None:
            pos = [a["x"], a["y"]]
        elif a.get("surface") and a["surface"] != s.get("surface"):
            pos = [0, 0]
        return {"surface": surf,
                "charted": len(d.memory.charted.get(surf, ())),
                "known_surfaces": sorted(d.memory.charted),
                "chunks": d.memory.summary(surf, (math.floor(pos[0] / 32), math.floor(pos[1] / 32)),
                                           a.get("radius", 8))}
    if cmd == "fluidnet":
        v = d.perc.get("view") or {}
        ents = v.get("entities") or []
        if a.get("unit") is not None:
            e = next((e for e in ents if e.get("unit") == int(a["unit"])), None)
        else:
            x, y = float(a["x"]), float(a["y"])
            e = min(ents, key=lambda e: (e["pos"][0] - x) ** 2 + (e["pos"][1] - y) ** 2, default=None)
            if e and (e["pos"][0] - x) ** 2 + (e["pos"][1] - y) ** 2 > 1:
                e = None
        if not e or e.get("fluid_net") is None:
            return {"error": "no fluid entity there on screen", "entity": e}
        net = next((n for n in v.get("fluid_networks") or [] if n["id"] == e["fluid_net"]), {})
        return dict(net, start={"name": e["name"], "pos": e["pos"], "unit": e.get("unit")},
                    members=[{"name": m["name"], "pos": m["pos"], "unit": m.get("unit"), "links": m.get("links"),
                              "fluid": m.get("fluid")} for m in ents if m.get("fluid_net") == e["fluid_net"]])
    if cmd == "recall":
        s = d.perc.get("self") or {}
        pos = s.get("pos") or [0, 0]
        x, y, r = float(a.get("x", pos[0])), float(a.get("y", pos[1])), float(a.get("r", 32))
        ents, nets, circ = d.memory.recall(a.get("surface") or s.get("surface", "nauvis"), x, y, r)
        out = {"surface": a.get("surface") or s.get("surface"), "center": [x, y], "r": r,
               "now": d.perc.get("self", {}).get("t"), "entities": ents}
        if nets:
            out["networks"] = nets          # by view tick: fluid_networks / belt_lines / rail_segments / rail_blocks
        if circ:
            out["circuit_networks"] = circ  # by network id, each with the tick it was last seen ("t")
        return out
    if cmd == "map":
        s = d.perc.get("self") or {}
        pos = s.get("pos") or [0, 0]
        x, y = a.get("x", pos[0]), a.get("y", pos[1])
        rows, sight = d.memory.ascii(a.get("surface") or s.get("surface", "nauvis"), math.floor(x), math.floor(y), int(a.get("r", 30)))
        r = int(a.get("r", 30))
        me = [math.floor(pos[0]) - (math.floor(x) - r), math.floor(pos[1]) - (math.floor(y) - r)]
        if 0 <= me[1] < len(rows) and 0 <= me[0] < len(rows[0]):
            rows[me[1]] = rows[me[1]][:me[0]] + "@" + rows[me[1]][me[0] + 1:]
        return {"origin": [math.floor(x) - r, math.floor(y) - r], "legend": d.memory.LEGEND, "rows": rows,
                "sight_legend": d.memory.SIGHT, "sight": sight}
    if cmd == "netstat":
        c = d.client
        since = time.time() - float(a.get("secs", 60))
        ds = [(round(w, 2), st, sv, sv - st, ty) for w, st, sv, ty in list(c.input_delays) if w >= since]
        lat = [x[3] for x in ds]
        return {"latency": c.latency, "skipped_confirmed": getattr(c, "skipped_confirmed", 0), "server_tick": c.server_tick, "closure_tick": c.closure_tick,
                "lead": (c.closure_tick or 0) - (c.server_tick or 0), "n": len(ds),
                "delay_min": min(lat) if lat else None, "delay_max": max(lat) if lat else None,
                "delay_avg": round(sum(lat) / len(lat), 1) if lat else None,
                "outstanding": len(c.sent_actions), "recent": ds[-int(a.get("n", 12)):]}
    if cmd == "debug_skip":             # TEST ONLY
        d.client.debug_skip = int(a.get("n", 30))
        return {"ok": True}
    if cmd == "debug_silence":          # TEST ONLY
        d.client.debug_silence = int(a.get("n", 30))
        return {"ok": True}
    if cmd == "debug_capture":          # TEST ONLY: record raw S2C heartbeat payloads for offline tests
        import pickle as _pk
        d.client.capture = []
        time.sleep(float(a.get("secs", 10)))
        cap, d.client.capture = d.client.capture, None
        path = os.path.join(ROOT, "run", "tmp", "hb_capture.pkl")
        _pk.dump(cap, open(path, "wb"))
        return {"n": len(cap), "path": path}
    if cmd == "debug_profile":          # TEST ONLY: which threads run Python while the net loop is late
        import sys as _sys
        secs = float(a.get("secs", 10))
        me = threading.get_ident()
        names = {t.ident: t.name for t in threading.enumerate()}
        samples = []                    # (wall, late_by, {thread: "file:line func <- caller"})
        t_end = time.time() + secs
        prev = time.time()
        while time.time() < t_end:
            time.sleep(0.005)
            now = time.time()
            late = now - prev - 0.005
            prev = now
            st = {}
            for tid, f in _sys._current_frames().items():
                if tid == me:
                    continue
                chain = []
                g = f
                while g is not None and len(chain) < 7:
                    chain.append(f"{os.path.basename(g.f_code.co_filename)}:{g.f_lineno} {g.f_code.co_name}")
                    g = g.f_back
                st[names.get(tid, str(tid))] = " <- ".join(chain)
            samples.append((now, late, st))
        gaps = [(w, dt) for w, dt in list(d.client.loop_gaps) if w >= t_end - secs] if d.client else []
        def in_gap(w):
            return any(gw - dt <= w <= gw for gw, dt in gaps)
        hot, hot_all, late_s, net_gap = {}, {}, {}, {}
        for w, late, st in samples:
            if in_gap(w) and "net" in st:
                net_gap[st["net"]] = net_gap.get(st["net"], 0) + 1
            for name, where in st.items():
                if name in ("net", "ctl") or "sleep" in where or "recv" in where or "select" in where or "wait" in where \
                        or "readline" in where or "accept" in where:
                    continue
                key = f"[{name}] {where}"
                hot_all[key] = hot_all.get(key, 0) + 1
                if in_gap(w):
                    hot[key] = hot.get(key, 0) + 1
                if late > 0.05:
                    late_s[key] = late_s.get(key, 0) + 1
        top = lambda h: sorted(h.items(), key=lambda kv: -kv[1])[:12]
        return {"samples": len(samples), "net_gaps": [(round(w - t_end + secs, 2), round(dt, 3)) for w, dt in gaps],
                "busy_during_net_gaps": top(hot), "net_thread_during_gaps": top(net_gap), "busy_right_after_sampler_was_late": top(late_s), "busy_overall": top(hot_all)}
    if cmd == "debug_stall":            # TEST ONLY: pause our net loop once (provokes a server latency raise)
        d.client.debug_stall = float(a.get("secs", 0.5))
        return {"ok": True}
    if cmd == "raw":
        d.queue(int(a["type"]), bytes.fromhex(a.get("hex", "")))
        return {"queued": True, "exec_tick": d.exec_tick_now()}
    if cmd == "chat":
        d.client.chat(a["text"])
        return {"queued": True}
    if cmd == "events":
        return {"events": d.get_events(a.get("since", 0), a.get("limit", 200)), "last": d.ev_seq}
    if cmd == "walk":
        return d.walk(float(a["x"]), float(a["y"]), float(a.get("tol", 0.6)), float(a.get("timeout", 120)))
    if cmd == "stop_walk":
        d.walk_cancel = True
        d.set_walk(None)
        return {"ok": True}
    if cmd == "path":
        s = d.perc.get("self") or {}
        pp = d.predict_pos()
        return {"path": d.plan(s.get("surface", "nauvis"), pp, (float(a["x"]), float(a["y"])))}
    if cmd == "act":
        return d.act(a["name"], a.get("args"))
    if cmd == "do":                    # high-level skills (skills.py), blocking until done
        r = d.act(a["name"], a.get("args"), modules=("skills", "skills_ext"))
        return r.get("result", r) if isinstance(r, dict) else r
    if cmd == "debug_tamper":          # TEST ONLY: verifies desync detection + automatic resync
        d.tamper_next = True
        return {"ok": True}
    if cmd == "resync":
        threading.Thread(target=d.resync, args=("requested",), daemon=True).start()
        return {"ok": True}
    if cmd == "stop":
        threading.Thread(target=lambda: (time.sleep(0.2), d.shutdown(), os._exit(0)), daemon=True).start()
        return {"ok": True, "stopping": True}
    return {"error": f"unknown command {cmd!r}"}


class Server(socketserver.ThreadingTCPServer):
    # On Windows SO_REUSEADDR can create two *live* listeners. They
    # repeatedly replace the same mirror and disconnect the same character.
    allow_reuse_address = os.name != "nt"
    daemon_threads = True



# a server autosave sends nothing until it is done (a big map takes 20 s and more on the LAN server); a real
# client just waits, so only treat a much longer silence as a dead connection
SERVER_SILENT_S = 90

def main():
    # the 60 Hz network thread makes ~100 small unicorn calls per heartbeat, each giving the GIL back;
    # with the default 5 ms switch interval any busy thread (control requests) delays it by 0.1 s+
    sys.setswitchinterval(0.001)
    ap = argparse.ArgumentParser()
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=34197)
    ap.add_argument("--name", default="Claude")
    ap.add_argument("--ctl", type=int, default=int(os.environ.get("HP_CTL", 47800)))
    ap.add_argument("--view", default="48x28", help="half width x half height of the live view in tiles")
    ap.add_argument("--no-resync", action="store_true")
    o = ap.parse_args()
    vw, vh = (int(v) for v in o.view.split("x"))
    srv = Server(("127.0.0.1", o.ctl), Handler)
    d = Daemon(o.host, o.port, o.name, o.ctl, (vw, vh), auto_resync=not o.no_resync)
    srv.daemon = d
    threading.Thread(target=srv.serve_forever, daemon=True, name="ctl").start()
    d.log(f"control socket on 127.0.0.1:{o.ctl}")
    try:
        d.connect()
        last_save = time.time()
        while not d.stopping:
            time.sleep(1)
            if time.time() - last_save > 60:
                last_save = time.time()
                try:
                    with d.shutdown_lock:
                        if not d.stopping:
                            d.memory.save(d.memory_path)
                except Exception as e:  # noqa: BLE001
                    d.log(f"memory save failed: {e}")
            # Low memory can prevent the reader from starting its recovery
            # thread. Retry here with the existing thread and resync lock.
            if (d.auto_resync and d.mirror and not d.mirror.alive
                    and not d.resync_lock.locked() and not d.stopping):
                d.resync("mirror not reading")
                continue
            c = d.client
            if c and not d.resync_lock.locked() and not d.net_thread.is_alive() and not d.stopping:
                d.event("net_thread_died")
                threading.Thread(target=d.resync, args=("net thread died",), daemon=True).start()
                time.sleep(10)
                continue
            if c and c.state >= fnet.ST_INGAME and c.recv_wall and time.time() - c.recv_wall > SERVER_SILENT_S and not d.resync_lock.locked():
                d.event("server_silent", seconds=round(time.time() - c.recv_wall))
                threading.Thread(target=d.resync, args=("server silent",), daemon=True).start()
                time.sleep(10)
    except KeyboardInterrupt:
        pass
    finally:
        d.shutdown()


if __name__ == "__main__":
    main()
