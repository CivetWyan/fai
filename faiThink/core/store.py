"""Crash-safe intent and state commits, with a human-readable audit trail."""
from contextlib import closing
import json
import re
import sqlite3
import time
import zlib
from pathlib import Path

from faiThink.config import ROOT


def encode(value):
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"), allow_nan=False)


def save_base(server, slot=None, root=ROOT / "run"):
    if any(not str(value) or str(value) in (".", "..") or "/" in str(value) or "\\" in str(value)
           for value in (server["name"],slot or "default")):
        raise ValueError("非法角色名或存档名")
    stem = f"{server['host']}_{server['port']}/{server['name']}/{slot or 'default'}"
    base = Path(root) / re.sub(r"[^\w./-]", "_", stem)
    if not base.resolve().is_relative_to(Path(root).resolve()) or ".." in base.parts:
        raise ValueError("非法存档路径")
    return base


def latest(base):
    info = json.loads((base/"latest.json").read_text(encoding="utf-8"))
    folder = base / info["dir"]
    if folder.parent != base or folder.name in (".","..") or folder.resolve().parent != base.resolve():
        raise ValueError("存档目录错误")
    return folder


def save_dir(server, tick, slot=None, root=ROOT / "run", *, recovery=None):
    """A backwards server clock starts a new generation. Never resume across map slots."""
    base = save_base(server,slot,root)
    base.mkdir(parents=True, exist_ok=True)
    pointer = base / "latest.json"
    if pointer.exists():
        folder = latest(base)
        if (folder / "world.sqlite").exists():
            with closing(sqlite3.connect(folder / "world.sqlite")) as db:
                row = db.execute("SELECT data FROM snapshot WHERE id=1").fetchone()
                if not row or tick >= json.loads(row[0])["tick"]:
                    return folder
    folder = base / f"{tick}-{time.time_ns()}"
    folder.mkdir()
    with Store(folder) as store:
        if recovery:
            info,state = recovery
            store.commit(state["tick"],"autosave_recovery",info,state)
    atomic_json(pointer, {"dir": folder.name})
    return folder


def atomic_json(path, obj):
    temp = path.with_suffix(".tmp")
    temp.write_text(encode(obj), encoding="utf-8")
    temp.replace(path)


class Store:
    def __init__(self, folder):
        self.folder = Path(folder)
        self.folder.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(self.folder / "world.sqlite")
        self.db.executescript("""
            PRAGMA journal_mode=WAL;
            PRAGMA synchronous=FULL;
            CREATE TABLE IF NOT EXISTS snapshot(id INTEGER PRIMARY KEY, data TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS journal(
              id INTEGER PRIMARY KEY, wall REAL, tick INTEGER, kind TEXT, data TEXT NOT NULL);
            CREATE INDEX IF NOT EXISTS journal_kind ON journal(kind,tick);
            CREATE TABLE IF NOT EXISTS recovery(tick INTEGER PRIMARY KEY,state BLOB NOT NULL);
        """)
        self.last_recovery = self.db.execute("SELECT max(tick) FROM recovery").fetchone()[0]
        self.facilities = None

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.db.close()

    def load(self):
        row = self.db.execute("SELECT data FROM snapshot WHERE id=1").fetchone()
        return json.loads(row[0]) if row else {}

    def commit(self, tick, kind, data, state=None):
        now = time.time()
        body = encode(data)
        archived = False
        with self.db:
            cur = self.db.execute("INSERT INTO journal(wall,tick,kind,data) VALUES(?,?,?,?)",
                                  (now, tick, kind, body))
            if state is not None:
                # Keep large snapshots in an ASCII buffer. A single localized
                # label would otherwise widen the entire JSON string in memory.
                raw = json.dumps(state, ensure_ascii=True, separators=(",", ":"), allow_nan=False)
                self.db.execute("INSERT OR REPLACE INTO snapshot VALUES(1,?)", (raw,))
                # A crashed server can return to its last five-minute autosave.
                # Keep bounded, compressed receipts separate from the live state.
                if (state.get("goal") == "auto" and state.get("factory_bus") and not state.get("shared")
                        and not state.get("pending") and state.get("tick") == tick
                        and (self.last_recovery is None or tick >= self.last_recovery+900
                             or self.facilities != len(state.get("projects", {})))):
                    try:
                        packed = zlib.compress(raw.encode("ascii"),1)
                    except MemoryError:
                        packed = None
                    if packed:
                        self.db.execute("INSERT OR REPLACE INTO recovery VALUES(?,?)", (tick,packed))
                        self.db.execute("DELETE FROM recovery WHERE tick IN "
                                        "(SELECT tick FROM recovery ORDER BY tick DESC LIMIT -1 OFFSET 64)")
                        archived = True
        if archived:
            self.last_recovery = tick
            self.facilities = len(state.get("projects", {}))
        row = {"id": cur.lastrowid, "t": tick, "wall": now, "kind": kind, **data}
        channel = {"intent": "actions", "result": "actions", "llm": "llm"}.get(kind, "decisions")
        folder = self.folder / channel
        folder.mkdir(exist_ok=True)
        with (folder / (time.strftime("%Y-%m-%d") + ".jsonl")).open("a", encoding="utf-8") as out:
            out.write(encode(row) + "\n")
        return cur.lastrowid

    def placements(self, start, end):
        """Read receipts lazily, excluding work beyond the restored world."""
        for row, in self.db.execute(
                "SELECT data FROM journal WHERE kind='result' AND tick BETWEEN ? AND ? "
                "AND instr(data,':place')>0 ORDER BY tick DESC,id DESC",(start,end)):
            result=json.loads(row)
            if result.get("verified") and (result.get("receipt") or {}).get("ok"):
                yield result

    def recent(self, kind, limit):
        return [json.loads(row[0]) for row in self.db.execute(
            "SELECT data FROM journal WHERE kind=? ORDER BY id DESC LIMIT ?", (kind, limit))]
