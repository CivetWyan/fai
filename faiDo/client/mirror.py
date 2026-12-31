"""Mirror builder: turn S->C heartbeats (parsed by the engine's own deserialiser
running in an emulator, see ../re/emu.py) into a replay for the official
headless engine. Only uses data every client legitimately receives."""
import sys, struct, os
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', 're'))
import replaysave

def u16v(v): return bytes([v]) if v < 0xFF else b'\xff' + struct.pack('<H', v)
def rd_u16v(d, o): return (o + 1, d[o]) if d[o] != 0xFF else (o + 3, struct.unpack_from('<H', d, o + 1)[0])

class Desegmenter:
    """InputActionDesegmenter: collect segments per (type, id, player); when
    all `total` arrived, payload = concat(segment payloads by number) =
    u16v(player) + action data (InputActionDesegmenter::assemblePayload)."""
    def __init__(self): self.parts = {}
    def add(self, raw):
        o = 0; o, t = rd_u16v(raw, o)
        sid = struct.unpack_from('<I', raw, o)[0]; o += 4
        o, pl = rd_u16v(raw, o)
        o, total = rd_u32v(raw, o); o, num = rd_u32v(raw, o)
        o, ln = rd_u32v(raw, o); payload = raw[o:o + ln]
        assert o + ln == len(raw), 'segment length mismatch'
        k = (t, sid, pl); d = self.parts.setdefault(k, {}); d[num] = payload
        if len(d) == total:
            del self.parts[k]
            full = b''.join(d[i] for i in range(total))
            p, player = rd_u16v(full, 0)
            return t, player, full[p:]
        return None

def rd_u32v(d, o): return (o + 1, d[o]) if d[o] != 0xFF else (o + 5, struct.unpack_from('<I', d, o + 1)[0])

class Stream:
    def __init__(self):
        # Offline perception tests need no game binary. Load it only for network data.
        from emu import HeartbeatParser
        self.hp = HeartbeatParser(); self.deseg = Desegmenter(); self.seen = set()
    def feed(self, payload):
        """-> list of (tick, [(type, player, data), ...]) in execution order."""
        r = self.hp.parse(payload)
        assert r['consumed'] == r['length'], 'heartbeat not fully consumed'
        out = []
        for cl in r['closures']:
            if cl['tick'] in self.seen: continue   # resent closures
            self.seen.add(cl['tick'])
            acts = [(a['type'], a['player'], a['data']) for a in cl['actions']]
            for s in cl['segments']:
                a = self.deseg.add(s['raw'])
                if a: acts.append(a)
            out.append((cl['tick'], acts))
        return out

def replay_records(ticks, from_tick):
    b = bytearray()
    for tick, acts in sorted(ticks):
        if tick < from_tick: continue
        for t, pl, data in acts:
            if t == 85 and struct.unpack_from('<Q', data, 4)[0] < from_tick:
                continue   # CheckCRCHeuristic for a tick before the map state: cannot be checked
            b += u16v(t) + struct.pack('<Q', tick) + u16v(pl) + data
    return bytes(b)
