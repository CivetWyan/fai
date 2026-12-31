"""hp — command line for the player daemon (hpd.py).

  hp.py start <host> <port> <name> [--view 48x28]   start the daemon in the background, wait until in game
  hp.py status                                       connection / mirror tick / lag / desyncs
  hp.py look                                         summary of what the player sees
  hp.py state [kinds...]                             raw perception (self inv research view world radar charted p)
  hp.py memory [radius [x y]] [--surface S]                              remembered (stale) chunk summaries around the player
  hp.py fluidnet <x y | unit>                        the on-screen fluid network of that pipe/entity: io ports, dead ends, off-screen edges, members
  hp.py recall [x y [r]]                             everything known around x,y, in sight or remembered, with full details (default: me, r 32)
  hp.py map [x y [r]]                                ascii map: ground | in sight or remembered (default: around me)
  hp.py raw <type_id> [hex]                          queue one input action
  hp.py walk <x> <y> [tol] [timeout]                        walk there (A* on perceived map), blocks until done
  hp.py path <x> <y>                                 show the planned path only
  hp.py chat <text...>                               chat message
  hp.py events [since]                               events (chat, deaths, desyncs, joins...)
  hp.py subscribe [kinds...] [--since N]             push channel: print each event the moment it happens
                                                     (enemy_sighted, enemy_out_of_sight, alert, alert_cleared,
                                                     self_damaged, died, chat, ...); keepalive every 15 s
  hp.py act <name> [json-args]                       run an encoder from actions_core / actions_adv
  hp.py do <skill> [json-args]                       run an atomic hand action (skills.py / skills_ext.py; see ../ACTIONS.md)
  hp.py skills                                       list skills with their docs
  hp.py cancel                                       cancel the running skill
  hp.py resync                                       force a rejoin + fresh mirror
  hp.py stop                                         leave the game and stop the daemon
Control port: $HP_CTL (default 47800).
"""
import nowin  # noqa: F401,E402  (no console windows for child processes)
import json
import os
import socket
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
CTL = int(os.environ.get("HP_CTL", 47800))


def call(cmd, timeout=200, **args):
    with socket.create_connection(("127.0.0.1", CTL), timeout=timeout) as s:
        s.sendall((json.dumps({"cmd": cmd, "args": args}) + "\n").encode())
        # Most replies are tiny. Avoid allocating a megabyte for every
        # heartbeat and concatenating large state responses repeatedly.
        with s.makefile("rb") as reader:
            return json.loads(reader.readline())


def subscribe(kinds=None, since=None, timeout=60):
    """Push channel: yields every event (dict) as soon as the daemon has it. `since` = last seq already seen
    (default: from now on), `kinds` = only these event kinds. Also yields {"kind": "keepalive"} when quiet."""
    s = socket.create_connection(("127.0.0.1", CTL), timeout=timeout)
    s.sendall((json.dumps({"cmd": "subscribe", "args": {"kinds": kinds, "since": since}}) + "\n").encode())
    f = s.makefile("rb")
    try:
        for line in f:
            yield json.loads(line)
    finally:
        f.close()
        s.close()


def alive():
    try:
        return call("ping", timeout=2).get("ok")
    except (OSError, ValueError):       # ValueError: something else (not hpd) owns this port
        return False


class Watchdog:
    """Keeps the daemon alive for an agent: remembers where it is connected and, if the control port stops
    answering, starts the daemon again (a human would just reconnect). Without this the DeepSeek agent spent
    2 hours (09:17-11:14, 2026-12-10) thinking against a dead daemon."""

    def __init__(self, log=print, host=None, port=None, name=None):
        self.log, self.target = log, (host, str(port) if port else None, name)
        if not all(self.target) and alive():
            st = call("status", timeout=10)
            h, _, p = (st.get("server") or "").rpartition(":")
            self.target = (h or None, p or None, st.get("name"))
        self.restarts, self.down_since = 0, None

    def ok(self):
        """True if the daemon answers; otherwise try to restart it (blocking up to ~4 min) and return False."""
        if alive():
            self.down_since = None
            return True
        # one slow ping is not a dead daemon (a busy daemon can miss the 2 s ping): it must stay silent
        # for 20+ s over several pings before anything is restarted (11:28 a single miss killed a live mirror)
        self.down_since = self.down_since or time.time()
        for _ in range(4):
            time.sleep(5)
            if alive():
                self.down_since = None
                return True
        if not all(self.target):
            self.log("WATCHDOG daemon down and its server is unknown; waiting")
            time.sleep(30)
            return False
        self.log(f"WATCHDOG daemon on HP_CTL={CTL} not answering for {time.time() - self.down_since:.0f}s; "
                 f"restarting it ({' '.join(self.target)})")
        if alive():
            self.down_since = None
            return True
        # Only a daemon which successfully bound the control socket can
        # clean up its own old mirror. A missed ping is insufficient evidence.
        try:
            subprocess.run([sys.executable, os.path.join(HERE, "hp.py"), "start", *self.target],
                           cwd=HERE, capture_output=True, timeout=300)
        except Exception as e:  # noqa: BLE001
            self.log(f"WATCHDOG restart failed: {e}")
        self.restarts += 1
        if not alive():
            time.sleep(min(300, 30 * self.restarts))
        return False


def out(x):
    print(json.dumps(x, ensure_ascii=False, indent=1, default=str))


def fmt_look(L):
    st = L.get("status") or {}
    s = L.get("self") or {}
    lines = []
    lag = st.get("lag") or {}
    lines.append(f"tick {L.get('tick')}  server {st.get('server_tick')}  mirror {st.get('mirror_tick')}  "
                 f"lag {lag.get('ms_p50')}ms/{lag.get('ticks_p50')}t  desyncs {st.get('desyncs')}")
    lines.append(f"me: {s.get('surface')} pos {s.get('pos')} hp {s.get('health')}/{s.get('max_health')} "
                 f"walking {s.get('walking')} mining {s.get('mining')} cursor {s.get('cursor')} "
                 f"vehicle {s.get('vehicle')} gui {s.get('opened_gui_type')}")
    if s.get("crafting_queue"):
        lines.append(f"crafting: {s['crafting_queue']}")
    inv = L.get("inventory") or {}
    lines.append("inventory (" + str(L.get("inventory_free")) + " free): " +
                 ", ".join(f"{k} {v}" for k, v in sorted(inv.items(), key=lambda kv: -kv[1])))
    if isinstance(L.get("inventory_free"), int) and L["inventory_free"] <= 2:
        lines.append("!! INVENTORY (almost) FULL: crafting, taking, mining and picking into the hand will fail. "
                     "Store surplus in a chest first (place wooden-chest, then insert item+count into it).")
    if L.get("opened"):
        lines.append("opened: " + json.dumps(L["opened"], ensure_ascii=False)[:600])
    r = L.get("research") or {}
    lines.append(f"research: {r.get('current')} {r.get('progress')} queue {r.get('queue')} done {r.get('researched_count')}")
    lines.append("in view: " + ", ".join(f"{k} {v}" for k, v in sorted((L.get('entity_counts') or {}).items(),
                                                                         key=lambda kv: -kv[1])[:25])
                 + f"  trees {L.get('trees')} rocks {L.get('rocks')}")
    for e in L.get("nearest_entities") or []:
        extra = " ".join(f"{k}={e[k]}" for k in ("status", "recipe") if k in e)
        lines.append(f"   {e['d']:5.1f}  {e['name']} @ {e['pos']} {extra}")
    for rr in L.get("resources") or []:
        lines.append(f"resource {rr['name']}: {rr['tiles']} tiles, {rr['amount']} total, nearest tile {rr['nearest']}")
    if L.get("blocking_tiles"):
        lines.append(f"blocking tiles: {L['blocking_tiles']}")
    if L.get("enemies"):
        lines.append(f"ENEMIES: {L['enemies']}")
    lines.append("players: " + ", ".join(f"{p['name']}{'+' if p.get('connected') else '-'}{p.get('pos') or ''}"
                                          for p in L.get("players") or []))
    if L.get("alerts"):
        lines.append(f"alerts: {L['alerts']}")
    if L.get("platforms"):
        lines.append(f"platforms: {L['platforms']}")
    return "\n".join(lines)


def start(host, port, name, extra):
    if alive():
        print("daemon already running:", json.dumps(call("status")))
        return
    rundir = os.path.join(HERE, "..", "run")
    os.makedirs(rundir, exist_ok=True)
    logp = os.path.join(rundir, "hpd_stdout.log")
    env = dict(os.environ, PYTHONUTF8="1", PYTHONUNBUFFERED="1")
    flags = 0
    if os.name == "nt":
        flags = 0x00000008 | 0x00000200       # DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP
    proc = subprocess.Popen([sys.executable, os.path.join(HERE, "hpd.py"), "--host", host, "--port", str(port),
                      "--name", name, "--ctl", str(CTL)] + extra,
                     stdout=open(logp, "a"), stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
                     env=env, creationflags=flags, close_fds=True)
    t_end = time.time() + 240
    while time.time() < t_end:
        time.sleep(1)
        if proc.poll() is not None:
            raise SystemExit(f"daemon stopped during startup; see {logp}")
        if not alive():
            continue
        st = call("status")
        if st.get("mirror_tick") and st.get("closure_tick"):
            out(st)
            return
    print("daemon did not get in game within 240 s; see", logp)


def main():
    a = sys.argv[1:]
    if not a or a[0] in ("-h", "--help", "help"):
        print(__doc__)
        return
    c = a[0]
    if c == "start":
        start(a[1], int(a[2]), a[3], a[4:])
        return
    if c != "skills" and not alive():
        print("daemon not running (hp.py start <host> <port> <name>)")
        sys.exit(1)
    if c == "status":
        out(call("status"))
    elif c == "look":
        L = call("look")
        if "--json" in a:
            out(L)
        else:
            print(fmt_look(L))
    elif c == "state":
        out(call("state", kinds=a[1:] or None))
    elif c == "memory":
        surf = None
        if "--surface" in a:
            i = a.index("--surface"); surf = a[i + 1]; a = a[:i] + a[i + 2:]
        kw = {"radius": int(a[1]) if len(a) > 1 else 8}
        if len(a) > 3:
            kw["x"], kw["y"] = float(a[2]), float(a[3])
        if surf:
            kw["surface"] = surf
        out(call("memory", **kw))
    elif c == "fluidnet":
        out(call("fluidnet", unit=int(a[1])) if len(a) == 2 else call("fluidnet", x=float(a[1]), y=float(a[2])))
    elif c == "recall":
        surf = None
        if "--surface" in a:
            i = a.index("--surface"); surf = a[i + 1]; a = a[:i] + a[i + 2:]
        kw = {}
        if len(a) >= 3:
            kw = {"x": float(a[1]), "y": float(a[2])}
        if len(a) >= 4:
            kw["r"] = float(a[3])
        if surf:
            kw["surface"] = surf
        out(call("recall", **kw))
    elif c == "map":
        surf = None
        if "--surface" in a:
            i = a.index("--surface"); surf = a[i + 1]; a = a[:i] + a[i + 2:]
        kw = {}
        if len(a) > 2:
            kw = {"x": float(a[1]), "y": float(a[2])}
        if len(a) > 3:
            kw["r"] = int(a[3])
        if surf:
            kw["surface"] = surf
        m = call("map", **kw)
        print("origin", m["origin"])
        print("legend:", "  ".join(f"'{k}' {v}" for k, v in (m.get("legend") or {}).items()))
        print("sight (right half):", "  ".join(f"'{k}' {v}" for k, v in (m.get("sight_legend") or {}).items()))
        for row, sg in zip(m["rows"], m.get("sight") or [""] * len(m["rows"])):
            print(row + " | " + sg)
    elif c == "raw":
        out(call("raw", type=int(a[1]), hex=a[2] if len(a) > 2 else ""))
    elif c == "walk":
        out(call("walk", x=float(a[1]), y=float(a[2]), tol=float(a[3]) if len(a) > 3 else 0.6,
                 timeout=float(a[4]) if len(a) > 4 else 120, ), )
    elif c == "path":
        out(call("path", x=float(a[1]), y=float(a[2])))
    elif c == "chat":
        out(call("chat", text=" ".join(a[1:])))
    elif c == "events":
        out(call("events", since=int(a[1]) if len(a) > 1 else 0))
    elif c == "subscribe":
        since, kinds, rest = None, [], a[1:]
        while rest:
            x = rest.pop(0)
            if x == "--since":
                since = int(rest.pop(0))
            else:
                kinds.append(x)
        for e in subscribe(kinds or None, since):
            print(json.dumps(e, ensure_ascii=False), flush=True)
    elif c == "act":
        args = json.loads(a[2]) if len(a) > 2 else None
        out(call("act", name=a[1], args=args))
    elif c == "do":
        args = json.loads(a[2]) if len(a) > 2 else None
        out(call("do", timeout=3600, name=a[1], args=args))
    elif c == "cancel":
        out(call("do", timeout=10, name="cancel", args=None))
    elif c == "skills":
        sys.path.insert(0, HERE)
        import skills as S
        import skills_ext as S2
        for n, f in [(n, getattr(S, n)) for n in S.SKILLS] + [(n, getattr(S2, n)) for n in S2.SKILLS]:
            import inspect as _i
            sig = str(_i.signature(f.__wrapped__)).replace(", hp=None", "").replace("hp=None", "")
            doc = (f.__doc__ or "").strip().split(chr(10) * 2)[0]
            print(n + sig)
            print("    " + doc.replace(chr(10), chr(10) + "    "))
            print()
    elif c == "resync":
        out(call("resync"))
    elif c == "stop":
        out(call("stop"))
    else:
        out(call(c))


if __name__ == "__main__":
    main()
