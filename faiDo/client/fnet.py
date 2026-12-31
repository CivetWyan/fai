"""Factorio 2.1 multiplayer client (network side).

Joins a server as an ordinary player over UDP: handshake, map download,
heartbeats at 60 Hz, tick closures carrying this player's input actions.

Wire format reference: community reverse-engineering notes
(morganchristiansson/factorio-packetlog, Hornwitser/factorio_dissector).
"""
import os
import random
import socket
import collections
import struct
import threading
import time
import zlib

ESC = 0xFF

# message types
PING, PING_REPLY, CONN_REQ, CONN_REQ_REPLY, CONN_CONFIRM, CONN_ACCEPT = 0, 1, 2, 3, 4, 5
HB_C2S, HB_S2C = 6, 7
TRANSFER_REQ, TRANSFER_BLOCK = 12, 13
GAME_INFO_REQ, GAME_INFO_REPLY = 16, 17
ALWAYS_MSG_ID = (CONN_REQ, CONN_CONFIRM)

SYNC_NAMES = {
    0x00: "GameEnd", 0x01: "PeerDisconnect", 0x02: "NewPeerInfo", 0x03: "ClientChangedState",
    0x04: "ClientShouldStartSendingTickClosures", 0x05: "MapReadyForDownload",
    0x06: "MapLoadingProgressUpdate", 0x07: "MapSavingProgressUpdate", 0x08: "SavingForUpdate",
    0x09: "MapDownloadingProgressUpdate", 0x0a: "CatchingUpProgressUpdate",
    0x0b: "PeerDroppingProgressUpdate", 0x0c: "PlayerDesynced", 0x0d: "BeginPause", 0x0e: "EndPause",
    0x0f: "SkippedTickClosure", 0x10: "SkippedTickClosureConfirm", 0x11: "ChangeLatency",
    0x12: "IncreasedLatencyConfirm", 0x13: "SavingCountDown", 0x14: "AuxiliaryDataReadyForDownload",
    0x15: "AuxiliaryDataDownloadFinished",
}
SYNC_LENS = {0x00: 0, 0x01: 1, 0x04: 8, 0x06: 1, 0x07: 1, 0x08: 0, 0x09: 1, 0x0a: 1, 0x0b: 1,
             0x0c: 0, 0x0d: 0, 0x0e: 0, 0x0f: 8, 0x10: 8, 0x11: 1, 0x12: 9, 0x13: 8, 0x14: 8, 0x15: 0}

ST_CONNECTED, ST_DOWNLOADING, ST_LOADING, ST_CATCHING_UP, ST_WAIT_TCL, ST_INGAME = 2, 3, 4, 5, 6, 7


# ---------------------------------------------------------------- encoding
def u32v(v):
    return bytes([v]) if v < ESC else bytes([ESC]) + struct.pack("<I", v)


def u16v(v):
    return bytes([v]) if v < ESC else bytes([ESC]) + struct.pack("<H", v)


def fstr(b):
    if isinstance(b, str):
        b = b.encode("utf-8")
    return u32v(len(b)) + b


def rd_u32v(d, o):
    h = d[o]
    if h != ESC:
        return o + 1, h
    return o + 5, struct.unpack_from("<I", d, o + 1)[0]


def rd_u16v(d, o):
    h = d[o]
    if h != ESC:
        return o + 1, h
    return o + 3, struct.unpack_from("<H", d, o + 1)[0]


def rd_str(d, o):
    o, n = rd_u32v(d, o)
    return o + n, d[o:o + n]


def header(t, has_random=False, frag=False, last=False):
    return bytes([t | (0x20 if has_random else 0) | (0x40 if frag else 0) | (0x80 if last else 0)])


def parse_header(d):
    f = d[0]
    h = {"type": f & 0x1F, "random": bool(f & 0x20), "frag": bool(f & 0x40), "last": bool(f & 0x80), "size": 1}
    if h["frag"] or h["type"] in ALWAYS_MSG_ID:
        if len(d) < 3:
            return h
        mid = struct.unpack_from("<H", d, 1)[0]
        h["msg_id"] = mid
        h["confirm"] = bool(mid & 0x8000)
        h["size"] = 3
        if h["frag"]:
            # fragment number is u16 space-optimized (NetworkMessageHeader ctor, RE-verified)
            h["size"], h["frag_no"] = rd_u16v(d, 3)
        if h["confirm"] and len(d) > h["size"]:
            n = d[h["size"]]
            h["size"] += 1 + 4 * n
    return h


def build_connection_request(ver, build, client_id, msg_id=0):
    a, b, c = ver
    return header(CONN_REQ, has_random=True) + struct.pack("<H", msg_id) + bytes([a, b, c]) + \
        struct.pack("<II", build, client_id)


def build_connection_confirm(username, checksums, client_id, server_id, instance_id, mods, msg_id=1):
    blob = b"".join(fstr(n) + bytes(v) + struct.pack("<I", crc) for n, v, crc in mods)
    empty_settings = b"\x05\x00" + struct.pack("<I", 0)
    return header(CONN_CONFIRM) + struct.pack("<H", msg_id) + struct.pack("<III", client_id, server_id, instance_id) + \
        fstr(username) + b"\x00" + fstr(b"") + fstr(b"") + checksums + u32v(len(mods)) + blob + empty_settings


def build_c2s_heartbeat(seq, closures, next_receive, sync_actions=(), requests=()):
    """closures: list of (tick, actions_bytes, action_count, segments_list)."""
    all_empty = all(not a and not s for _, a, _, s in closures)
    flags = 0
    if closures:
        flags |= 0x02
        if len(closures) == 1:
            flags |= 0x04
        if all_empty:
            flags |= 0x08
    if sync_actions:
        flags |= 0x10
    if requests:
        flags |= 0x01
    out = header(HB_C2S) + bytes([flags]) + struct.pack("<I", seq & 0xFFFFFFFF)
    if closures and len(closures) != 1:
        out += bytes([len(closures)])
    for tick, acts, count, segs in closures:
        out += struct.pack("<Q", tick)
        if all_empty:
            continue
        out += u32v((count << 1) | (1 if segs else 0))
        if segs:
            out += bytes([len(segs)]) + b"".join(segs)
        out += acts
    out += struct.pack("<Q", next_receive)
    if sync_actions:
        out += u32v(len(sync_actions)) + b"".join(sync_actions)
    if requests:
        out += bytes([len(requests)]) + b"".join(struct.pack("<I", r) for r in requests)
    return out


def build_input_action(atype, player_delta, data=b""):
    return u16v(atype) + u16v(player_delta) + data


SEGMENT_SIZE = 100   # InputActionSegmenter: max segment size at low peer counts (server default 100)
# InputAction::isSegmentable (2.1.26 jump table): in multiplayer the real client never puts these into a tick
# closure directly, it always sends them as InputActionSegments (WriteToConsole, SetupBlueprint,
# ImportBlueprintString and a few library/editor actions).
SEGMENTABLE = (107, 138, 151, 152, 212, 222, 224, 255, 353)


def build_segments(atype, player_index0, data, seq_no, size=SEGMENT_SIZE):
    """InputActionSegment list for one action, as the real client's InputActionSegmenter
    makes them: [type u16v][id u32][player u16v][total u32v][number u32v][str payload], where the
    concatenated payloads = u16v(player) + action data. player_index0 is the 0-based player index
    (the same value the server writes in its action log and the desegmenter keys on)."""
    full = u16v(player_index0) + data
    chunks = [full[i:i + size] for i in range(0, len(full), size)] or [b""]
    return [u16v(atype) + struct.pack("<I", seq_no) + u16v(player_index0) + u32v(len(chunks)) + u32v(n) +
            u32v(len(c)) + c for n, c in enumerate(chunks)]


def build_chat_segment(player_index, text, seq_no, total=1, number=0):
    """Single-segment chat (WriteToConsole 107); player_index is 1-based (legacy helper)."""
    t = text.encode("utf-8")
    return build_segments(107, player_index - 1, u32v(len(t)) + t, seq_no, size=1 << 30)[0]


# ---------------------------------------------------------------- decoding
def parse_sync_action(d, o, is_server=True):
    t = d[o]
    o += 1
    sa = {"type": t, "name": SYNC_NAMES.get(t, f"0x{t:02x}")}
    if t == 0x02:
        o, name = rd_str(d, o)
        sa["username"] = name.decode("utf-8", "replace")
    elif t == 0x03:
        if not is_server:
            sa["state"] = d[o]
            o += 1
    elif t == 0x05:
        # MapReadyForDownload: sizes, then structures we skip by length rules
        sa["data_size"] = struct.unpack_from("<Q", d, o)[0]
        sa["aux_size"] = struct.unpack_from("<Q", d, o + 8)[0]
        o += 16
        o += 22
        n = d[o]; o += 1
        for _ in range(n):
            o, _s = rd_str(d, o); o += 4
        n = d[o]; o += 1
        for _ in range(n):
            o, _s = rd_str(d, o)
            c = d[o]; o += 1 + c * 4
            c = d[o]; o += 1 + c * 4
            c = d[o]; o += 1 + c * 8
            o += 3
        n = d[o]; o += 1
        for _ in range(n):
            o, _s = rd_str(d, o)
            c = d[o]; o += 1
            for _ in range(c):
                o, _s = rd_str(d, o)
    elif t == 0x12:
        sa["tick"], sa["latency"] = struct.unpack_from("<QB", d, o)
        o += 9
    elif t in (0x0f, 0x10, 0x04, 0x13, 0x14):
        sa["tick"] = struct.unpack_from("<Q", d, o)[0]
        o += 8
    elif t == 0x01:
        sa["reason"] = d[o]
        o += 1
    elif t in SYNC_LENS:
        o += SYNC_LENS[t]
    else:
        raise ValueError(f"unknown sync action {t}")
    if is_server:
        sa["peer"] = struct.unpack_from("<H", d, o)[0]
        o += 2
    return o, sa


def parse_s2c_heartbeat(d):
    """Returns dict with seq, first_tick, n_closures, empty, raw closure bytes, sync actions (when parseable)."""
    o = 1
    flags = d[o]; o += 1
    seq = struct.unpack_from("<I", d, o)[0]; o += 4
    hb = {"flags": flags, "seq": seq, "ticks": [], "sync": [], "raw": None, "parsed_all": True}
    if flags & 0x02:
        n = 1 if flags & 0x04 else d[o]
        if not flags & 0x04:
            o += 1
        if flags & 0x08:
            for _ in range(n):
                hb["ticks"].append(struct.unpack_from("<Q", d, o)[0])
                o += 8
        else:
            # Closures carry actions whose lengths need the full action table.
            # Ticks are consecutive within one heartbeat.
            first = struct.unpack_from("<Q", d, o)[0]
            hb["ticks"] = list(range(first, first + n))
            hb["raw"] = d[o:]
            hb["parsed_all"] = False
            return hb
    if flags & 0x10:
        o, cnt = rd_u32v(d, o)
        for _ in range(cnt):
            o, sa = parse_sync_action(d, o, True)
            hb["sync"].append(sa)
    if flags & 0x01 and o < len(d):
        n = d[o]; o += 1
        hb["requests"] = [struct.unpack_from("<I", d, o + 4 * i)[0] for i in range(n)]
    return hb


def parse_accept(d, o):
    r = {}
    r["client_id"] = struct.unpack_from("<I", d, o)[0]; o += 4
    r["status"] = d[o]; o += 1
    o, r["game_name"] = rd_str(d, o)
    o, r["server_hash"] = rd_str(d, o)
    o, r["description"] = rd_str(d, o)
    r["latency"] = d[o]; o += 1
    o, r["max_updates"] = rd_u32v(d, o)
    o += 4 + 8
    o, r["server_username"] = rd_str(d, o)
    o += 1
    n = d[o]; o += 1
    for _ in range(n):
        o, _v = rd_u16v(d, o)
    o, cnt = rd_u32v(d, o)
    peers = []
    for _ in range(cnt):
        o, pid = rd_u16v(d, o)
        o, name = rd_str(d, o)
        fl = d[o]; o += 1
        for b in (1, 2, 4, 8, 16):
            if fl & b:
                o += 1
        peers.append((pid, name.decode("utf-8", "replace")))
    r["peers"] = peers
    r["expect_seq"], r["send_seq"] = struct.unpack_from("<II", d, o); o += 8
    o, r["new_peer_id"] = rd_u16v(d, o)
    return r


def parse_game_info(p):
    pos, nl = rd_u32v(p, 12)
    info = {"name": p[pos:pos + nl].decode("utf-8", "replace"), "version": tuple(p[pos + nl:pos + nl + 3]),
            "build": struct.unpack_from("<I", p, pos + nl + 3)[0]}
    pos += nl + 7
    pos, dl = rd_u32v(p, pos)
    pos += dl + 8
    pos, hl = rd_u32v(p, pos)
    pos += hl + 3
    pos, nm = rd_u32v(p, pos)
    mods = []
    for _ in range(nm):
        p2, l = rd_u32v(p, pos)
        mods.append((p[p2:p2 + l].decode(), tuple(p[p2 + l:p2 + l + 3]), struct.unpack_from("<I", p, p2 + l + 3)[0]))
        pos = p2 + l + 7
    info["mods"] = mods
    return info


# ---------------------------------------------------------------- client
MIN_LEAD = int(os.environ.get("HP_MIN_LEAD", "8"))   # ticks; see beat()


class Client:
    def __init__(self, host, port=34197, username="Claude", checksums=None, log=print, save_dir=None):
        self.host, self.port, self.username = host, port, username
        self.checksums = checksums  # 8 bytes: core + prototype list (from the local engine)
        self.log = log
        self.save_dir = save_dir
        self.sock = None
        self.lock = threading.Lock()
        self.pending_actions = []   # (type, data)
        self.pending_segments = []
        self.chat_seq = 0
        self.chat_queue = []        # texts waiting for our player index
        self.segment_queue = []     # outgoing segments, one per closure
        self.events = []            # chat/join/leave seen
        self.stop_flag = False
        self.player_index = None
        self.frags, self.frag_last = {}, {}
        self.test_loss = 0.0          # TEST ONLY: simulated loss rate both directions
        self.capture = None          # list -> every complete S2C heartbeat payload is appended
        import sys as _sys
        _sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "re"))
        from emu import HeartbeatParser
        self.hbp = HeartbeatParser()  # factorio.exe's own heartbeat deserialiser (emulated)
        self.reset()

    def reset(self):
        self.state = 0
        self.state2_sent = False
        self.server_tick = None
        self.recv_wall = None
        self.map_started = False
        self.total_blocks = None
        self.blocks = {}
        self.next_block = 0
        self.last_progress = -1
        self.loading_step = 0
        self.catchup = 0
        self.wait_beats = 0
        self.closure_tick = None
        self.first_closure_hint = None
        self.last_closed = None
        self.prev_stream = None
        self.drain_ticks = []
        self.pre_drain_tick = None
        self.pre_drain_wall = None
        self.ingame_beats = 0
        self.empty_drains = 0
        self.last_drain = 0
        self.seed_bias = getattr(self, "seed_bias", 32)
        self.s2c_raw = []
        self.sent_hb = {}           # seq -> exact bytes we sent (for server resend requests)
        self.rx = {}                # out-of-order S2C heartbeats waiting for a gap to fill
        self.next_rx = None
        self.gap_since = None
        self.resent = 0
        self.requested = 0
        self.last_block_wall = time.time()
        self.latency_sync = []      # IncreasedLatencyConfirm actions to send
        self.latency_changes = 0
        # input timing diagnostics: tick we put an action into vs tick the server executed it
        self.sent_actions = collections.deque(maxlen=400)   # (closure tick, action type, wall)
        self.input_delays = collections.deque(maxlen=400)   # (wall, sent tick, server tick, type)
        self.debug_stall = 0.0      # TEST ONLY: seconds to pause the net loop once
        self.loop_gaps = collections.deque(maxlen=200)
        self.debug_skip = 0         # TEST ONLY: jump our closure labels ahead by N ticks once
        self.debug_silence = 0      # TEST ONLY: send no closures for N server ticks, then resume (no backfill)
        self.silence_until = None
        # SkippedTickClosure handling (NetworkInputListener::onTickSkipped, RE 2026-12-09): labels we promised
        # the server not to send; each one lets the server reduce our input delay by one tick
        self.skip_labels = set()
        self.skipped_confirmed = 0

    # -- io
    def send(self, b):
        if self.test_loss and random.random() < self.test_loss:
            return                      # TEST ONLY: simulated outgoing packet loss
        self.sock.send(b)

    def recv_nb(self):
        while True:
            try:
                d = self.sock.recv(65535)
            except (BlockingIOError, socket.timeout):
                return None
            if self.test_loss and random.random() < self.test_loss:
                continue                # TEST ONLY: simulated incoming packet loss
            return d

    def probe(self, timeout=2.0):
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.settimeout(timeout)
        s.sendto(bytes([GAME_INFO_REQ]), (self.host, self.port))
        frags = {}
        last = None
        deadline = time.time() + timeout
        while time.time() < deadline:
            try:
                d, _ = s.recvfrom(65535)
            except socket.timeout:
                break
            h = parse_header(d)
            if h["type"] != GAME_INFO_REPLY:
                continue
            if not h["frag"]:
                s.close()
                return parse_game_info(d[h["size"]:])
            frags[h["frag_no"]] = d[h["size"]:]
            if h["last"]:
                last = h["frag_no"]
            if last is not None and all(i in frags for i in range(last + 1)):
                s.close()
                return parse_game_info(b"".join(frags[i] for i in range(last + 1)))
        s.close()
        raise TimeoutError("no game information reply")

    def await_type(self, t, timeout):
        deadline = time.time() + timeout
        while time.time() < deadline:
            d = self.recv_nb()
            if d is None:
                time.sleep(0.01)
                continue
            h = parse_header(d)
            if h["type"] == t:
                return d, h
            self.handle(d)
        return None, None

    def connect(self):
        info = self.probe()
        self.info = info
        self.log(f"server {info['name']!r} {'.'.join(map(str, info['version']))} build {info['build']}, mods {[m[0] for m in info['mods']]}")
        self.reset()
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.sock.connect((self.host, self.port))
        self.sock.setblocking(False)
        client_id = int.from_bytes(os.urandom(4), "little")
        for attempt in range(5):
            self.send(build_connection_request(info["version"], info["build"], client_id))
            d, h = self.await_type(CONN_REQ_REPLY, 3)
            if d is None:
                self.log("no reply to connection request, retrying")
                continue
            p = d[h["size"]:]
            assigned, server_id, instance_id = struct.unpack_from("<IIH", p, 7)
            self.send(build_connection_confirm(self.username, self.checksums, assigned, server_id, instance_id,
                                               info["mods"]))
            d, h = self.await_type(CONN_ACCEPT, 3)
            if d is None:
                self.log("no accept/deny, retrying")
                continue
            acc = parse_accept(d, h["size"])
            self.accept = acc
            break
        else:
            raise ConnectionError("handshake failed")
        if self.accept["status"] != 0 and not self.accept.get("peers"):
            hint = {8: " (server requires Factorio.com user verification; only LAN/unverified servers are supported)"}
            raise ConnectionError(f"refused, status {self.accept['status']}" + hint.get(self.accept["status"], ""))
        self.seq = self.accept["send_seq"]
        self.latency = self.accept["latency"] or 32
        self.my_peer = self.accept["new_peer_id"]
        self.log(f"accepted: game={self.accept['game_name']!r} latency={self.latency} peers={self.accept['peers']}")
        t_end = time.time() + 0.2
        while time.time() < t_end:
            self.drain()
            time.sleep(0.01)

    # -- packets
    def drain(self):
        self.drain_ticks = []
        n = 0
        while True:
            d = self.recv_nb()
            if d is None:
                break
            self.handle(d)
            n += 1
        self.last_drain = n

    def handle(self, d):
        t = d[0] & 0x1F
        if t == TRANSFER_BLOCK:
            blk = struct.unpack_from("<I", d, 1)[0]
            self.blocks[blk] = d[5:]
            self.last_block_wall = time.time()
            if self.total_blocks is not None and self.next_block < self.total_blocks:
                self.send(header(TRANSFER_REQ) + struct.pack("<I", self.next_block))
                self.next_block += 1
            return
        if t != HB_S2C:
            return
        h = parse_header(d)
        if h["frag"]:
            # reassemble: fragments of one msg_id concatenated in fragment order;
            # complete when the 'last' fragment and all earlier ones are present
            mid = h["msg_id"] & 0x7FFF
            fr = self.frags.setdefault(mid, {})
            fr[h["frag_no"]] = d[h["size"]:]
            if h["last"]:
                self.frag_last[mid] = h["frag_no"]
            last = self.frag_last.get(mid)
            if last is None or len(fr) < last + 1 or any(i not in fr for i in range(last + 1)):
                return
            d = bytes([t]) + b"".join(fr[i] for i in range(last + 1))
            del self.frags[mid]; del self.frag_last[mid]
        else:
            d = bytes([t]) + d[h["size"]:]
        payload = d[1:]
        try:
            r = self.hbp.parse(payload)
        except Exception as e:  # noqa: BLE001
            self.log(f"heartbeat parse error: {e} {payload[:32].hex()}")
            return
        # the server asks for our heartbeats it did not receive: resend them unchanged
        # (ClientSynchronizer::receiveRequestForHeartbeat)
        for q in r["requests"]:
            old = self.sent_hb.get(q)
            if old is not None:
                self.send(old)
                self.resent += 1
        seq = r["seq"]
        if self.next_rx is None:
            self.next_rx = seq
        if seq < self.next_rx or seq in self.rx:
            return                      # duplicate / already processed
        self.rx[seq] = (r, payload)
        # deliver strictly in sequence order; gaps are requested in beat()
        while self.next_rx in self.rx:
            self.process_hb(*self.rx.pop(self.next_rx))
            self.next_rx += 1

    SYNC_TYPES = ("GameEnd PeerDisconnect NewPeerInfo ClientChangedState ClientShouldStartSendingTickClosures "
                  "MapReadyForDownload MapLoadingProgressUpdate MapSavingProgressUpdate SavingForUpdate "
                  "MapDownloadingProgressUpdate CatchingUpProgressUpdate PeerDroppingProgressUpdate PlayerDesynced "
                  "BeginPause EndPause SkippedTickClosure SkippedTickClosureConfirm ChangeLatency "
                  "IncreasedLatencyConfirm SavingCountDown").split()

    def parse_sync_engine(self, p, o):
        """One S2C synchronizer action: the length comes from the engine's own
        SynchronizerAction::load (emulated); fields below were read from the
        per-type loaders. Followed by u16 peer id (ServerToClientSynchronizerAction)."""
        import emu as _emu
        t = p[o]
        end = self.hbp.call(_emu.IB + 0xd4f560, [self.hbp.deser], p, o)
        b = o + 1
        sa = {"type": t, "name": self.SYNC_TYPES[t] if t < len(self.SYNC_TYPES) else f"0x{t:02x}"}
        if t in (4, 15, 16, 18, 19):
            sa["tick"] = struct.unpack_from("<Q", p, b)[0]
        if t == 18:
            sa["latency"] = p[b + 8]
        if t == 17:
            sa["latency"] = p[b]
        if t in (1, 3, 6, 7, 9, 10, 11):
            sa["value"] = p[b]
        if t == 1:
            sa["reason"] = p[b]
        if t == 2:
            _, name = rd_str(p, b)
            sa["username"] = name.decode("utf-8", "replace")
        if t == 5:
            sa["data_size"] = struct.unpack_from("<Q", p, b)[0]
            # [u64 size][u64 aux size][u32 crc][u64 map tick]: the tick the downloaded save is at
            sa["map_tick"] = struct.unpack_from("<Q", p, b + 20)[0]
        sa["peer"] = struct.unpack_from("<H", p, end)[0]
        return end + 2, sa

    def process_hb(self, r, payload):
        if self.capture is not None:
            self.capture.append((time.time(), payload))
        ticks = [c["tick"] for c in r["closures"]]
        for c in r["closures"]:
            for a in c["actions"]:
                if a["type"] == 159 and "data" in a:   # PlayerJoinGame: [peer u16v][player index u16]...
                    o, peer = rd_u16v(a["data"], 0)
                    idx = struct.unpack_from("<H", a["data"], o)[0]
                    if peer == self.my_peer:
                        self.player_index = idx
                        self.log(f"our player index is {idx}")
        if self.sent_actions and self.player_index is not None:
            for c in r["closures"]:
                for a in c["actions"]:
                    if a.get("player") == self.player_index and self.sent_actions:
                        # match the oldest outstanding action of the same type (FIFO)
                        for k, (st, ty, w) in enumerate(self.sent_actions):
                            if ty == a["type"]:
                                del self.sent_actions[k]
                                self.input_delays.append((time.time(), st, c["tick"], ty))
                                break
        if ticks:
            self.server_tick = max(ticks) if self.server_tick is None else max(self.server_tick, max(ticks))
            self.recv_wall = time.time()
            self.drain_ticks.extend(ticks)
        if r["flags"] & 0x10 and r["base_end"] is not None:
            o, cnt = rd_u32v(payload, r["base_end"])
            for _ in range(cnt):
                o, sa = self.parse_sync_engine(payload, o)
                self.on_sync(sa)

    def on_sync(self, sa):
        n = sa["name"]
        if n == "NewPeerInfo":
            self.log(f"peer joined: {sa.get('username')} (peer {sa.get('peer')})")
        elif n == "PeerDisconnect":
            me = sa.get("peer") == self.my_peer
            # reason byte as sent by the server (0 = quit; the other codes are logged raw)
            gaps = [(round(time.time() - w, 1), round(dt, 2)) for w, dt in list(self.loop_gaps) if time.time() - w < 60]
            self.log(f"peer left: {sa.get('peer')}{' (US)' if me else ''} reason={sa.get('reason')}"
                     + (f" net-loop gaps>0.1s in last 60s (ago, secs): {gaps}" if me else ""))
        elif n == "ClientShouldStartSendingTickClosures":
            if sa.get("peer") != self.my_peer:      # addressed to another (joining) peer
                self.log(f"server: start closures at {sa['tick']} for peer {sa.get('peer')} (not us)")
                return
            self.first_closure_hint = sa["tick"]
            self.log(f"server: start closures at {sa['tick']}")
        elif n == "MapReadyForDownload" and not self.map_started and sa.get("peer") == self.my_peer:
            self.map_started = True
            self.total_blocks = (sa["data_size"] + 502) // 503
            self.map_size = sa["data_size"]
            self.map_tick = sa.get("map_tick")
            self.log(f"map ready: {sa['data_size']} bytes, ~{self.total_blocks} blocks")
            for i in range(7):
                self.send(header(TRANSFER_REQ) + struct.pack("<I", self.next_block + i))
            self.next_block += 7
        elif n == "ChangeLatency":
            self.change_latency(sa["latency"])
        elif n == "SkippedTickClosure":
            self.on_tick_skipped(sa["tick"])
        elif n in ("PlayerDesynced", "GameEnd", "IncreasedLatencyConfirm", "BeginPause", "EndPause"):
            self.log(f"sync: {n} {sa}")

    def on_tick_skipped(self, tick):
        """Server: our closure for `tick` was missing (it ran that tick without us and added one tick of
        input delay for us: ServerSynchronizer::mergeNextTickClosure, peer+0x160). The real client
        (NetworkInputListener::onTickSkipped) answers by choosing one label it has not sent yet,
        L = max(tick + latency, next label), skipping labels already promised, never sending a closure
        for L, and confirming it with SkippedTickClosureConfirm(L) = [0x10][u64 L]. When the server's
        label pointer reaches L it decrements the delay again (processTickClosuresToJump). Without this
        answer every hiccup of our heartbeat loop left a permanent input delay (measured: 17-60 ticks)."""
        if self.last_closed is None:
            return
        label = max(tick + self.latency, self.last_closed + 1)
        while label in self.skip_labels:
            label += 1
        self.skip_labels.add(label)
        self.latency_sync.append(bytes([0x10]) + struct.pack("<Q", label))
        self.skipped_confirmed += 1

    def change_latency(self, new):
        """ClientSynchronizer::applySynchronizerActions, case ChangeLatency (Linux 0x27ea68d):
        - same value: nothing (engine logs "Server ordered me to change latency to the latency I already have");
        - increase by d: the ticks [next, next+d) are skipped (no closures are sent for them; locally the
          engine only puts StopMovementInTheNextTick into its latency-hiding state), the next tick to send jumps
          by d and an IncreasedLatencyConfirm(next, d) synchronizer action goes to the server;
        - decrease: only the value changes. NetworkInputListener::tryToSendNextTickClosure sends a closure only
          when local tick + latency == next tick to send, so sending pauses until the game catches up."""
        old = self.latency
        if new == old:
            return
        if new > old and self.last_closed is not None:
            nxt, d = self.last_closed + 1, new - old
            self.latency_sync.append(bytes([0x12]) + struct.pack("<QB", nxt, d))
            self.last_closed += d
            self.closure_tick = self.last_closed
            self.log(f"latency {old} -> {new}: skip ticks {nxt}..{nxt + d - 1}, IncreasedLatencyConfirm sent")
        else:
            self.log(f"latency {old} -> {new}")
        self.latency = new
        self.latency_changes += 1

    def map_bytes(self):
        if self.total_blocks is None:
            return None
        return b"".join(self.blocks[i] for i in sorted(self.blocks))[: self.map_size]

    # -- heartbeat state machine (mirrors the real client's progression)
    def sync_state(self, s):
        return bytes([0x03, s])

    def beat(self):
        sync = []
        closures = []
        if self.state < ST_CONNECTED:
            self.state = ST_CONNECTED
        if self.state == ST_CONNECTED:
            if not self.state2_sent:
                self.state2_sent = True
                sync.append(self.sync_state(ST_CONNECTED))
            elif self.map_started:
                self.state = ST_DOWNLOADING
                sync += [self.sync_state(ST_DOWNLOADING), bytes([0x09, 0])]
        elif self.state == ST_DOWNLOADING:
            if self.total_blocks and len(self.blocks) >= self.total_blocks:
                self.state = ST_LOADING
                sync += [self.sync_state(ST_LOADING), bytes([0x06, 0]), bytes([0x09, 255])]
                if self.save_dir:
                    os.makedirs(self.save_dir, exist_ok=True)
                    path = os.path.join(self.save_dir, f"join_{int(time.time())}.zip")
                    with open(path, "wb") as f:
                        f.write(self.map_bytes())
                    self.saved_map = path
                    self.log(f"map downloaded: {len(self.blocks)} blocks -> {path}")
            elif self.total_blocks:
                prog = min(255, len(self.blocks) * 255 // self.total_blocks)
                if prog != self.last_progress and prog > 0:
                    self.last_progress = prog
                    sync.append(bytes([0x09, prog]))
        elif self.state == ST_LOADING:
            if self.loading_step == 0:
                self.loading_step = 1
                sync.append(bytes([0x06, 254]))
            else:
                self.state = ST_CATCHING_UP
                self.catchup = 114
                sync += [bytes([0x06, 255]), self.sync_state(ST_CATCHING_UP), bytes([0x0a, 114])]
        elif self.state == ST_CATCHING_UP:
            if self.catchup == 114:
                self.catchup = 127
                sync.append(bytes([0x0a, 127]))
            else:
                self.catchup = 255
                self.state = ST_WAIT_TCL
                sync += [self.sync_state(ST_WAIT_TCL), bytes([0x0a, 255])]
        elif self.state == ST_WAIT_TCL:
            self.wait_beats += 1
            # the server tells us when (and from which tick) to start sending closures
            if self.first_closure_hint is not None:
                self.state = ST_INGAME
                sync.append(self.sync_state(ST_INGAME))
                self.log("in game")

        if self.state >= ST_INGAME:
            if self.closure_tick is None:
                self.ingame_beats += 1
                if self.first_closure_hint is not None:
                    self.closure_tick = self.first_closure_hint
                    if self.closure_tick is not None:
                        self.log(f"first closure tick {self.closure_tick} (server tick {self.server_tick}, latency {self.latency})")
                        self.prev_stream = self.server_tick
                        self.last_closed = self.closure_tick
                        closures = [self.take_closure(self.closure_tick)]
            elif not sync:
                # one closure per game tick, for tick = (local) game tick + latency, as
                # NetworkInputListener::tryToSendNextTickClosure; the server tunes our latency
                # (ServerSynchronizer::tweakClientLatencies) and we follow (change_latency)
                # keep a small minimum lead: with the server-tuned latency at 1-2 ticks, any jitter in our
                # 60 Hz loop makes closures arrive after the server already ran that tick, and the input
                # then lands ~2 s late (measured: walks overshot by 5-10 tiles). Sending a little further
                # ahead is what the real client does too while its latency is higher.
                lead = max(self.latency, MIN_LEAD)
                if self.debug_skip:
                    self.log(f"TEST: skipping {self.debug_skip} closure labels")
                    self.last_closed = max(self.last_closed, self.server_tick + lead) + self.debug_skip
                    self.debug_skip = 0
                if self.debug_silence:
                    self.silence_until = self.server_tick + self.debug_silence
                    self.log(f"TEST: silence until server tick {self.silence_until}")
                    self.debug_silence = 0
                if self.silence_until is not None:
                    if self.server_tick < self.silence_until:
                        lead = -10 ** 9          # send nothing
                    else:
                        self.last_closed = max(self.last_closed, self.server_tick + lead - 1)
                        self.silence_until = None
                ticks = list(range(self.last_closed + 1, self.server_tick + lead + 1))
                # the closure count is a u8 on the wire: after a stall send at most 200 closures
                # per heartbeat, the rest follow in the next heartbeats
                ticks = ticks[:200]
                self.last_closed = ticks[-1] if ticks else self.last_closed
                self.closure_tick = self.last_closed     # newest tick we have sent / skipped
                self.prev_stream = self.server_tick
                if self.skip_labels:    # labels confirmed as skipped (SkippedTickClosureConfirm): never send
                    ticks = [t for t in ticks if t not in self.skip_labels]
                    self.skip_labels = {t for t in self.skip_labels if t > self.last_closed}
                if ticks:
                    closures = [(t, b"", 0, []) for t in ticks[:-1]] + [self.take_closure(ticks[-1])]
        # missing S2C heartbeats: request them (ClientSynchronizer::fillRequestForHeartbeat)
        requests = []
        if self.rx and self.next_rx is not None:
            if self.gap_since is None:
                self.gap_since = time.time()
            elif time.time() - self.gap_since > 0.05:
                requests = [q for q in range(self.next_rx, max(self.rx)) if q not in self.rx][:20]
                self.requested += len(requests)
                self.gap_since = time.time()
        else:
            self.gap_since = None
        # lost map blocks: re-request missing ones if the download stalls
        if self.state == ST_DOWNLOADING and self.total_blocks and time.time() - self.last_block_wall > 0.5:
            miss = [i for i in range(min(self.next_block, self.total_blocks)) if i not in self.blocks][:16]
            for i in miss:
                self.send(header(TRANSFER_REQ) + struct.pack("<I", i))
            self.last_block_wall = time.time()
        if self.latency_sync:
            sync, self.latency_sync = sync + self.latency_sync, []
        pkt = build_c2s_heartbeat(self.seq, closures, (self.server_tick or 0) + 1, sync, requests)
        self.sent_hb[self.seq] = pkt
        self.sent_hb.pop(self.seq - 1200, None)
        self.send(pkt)
        self.seq += 1

    def take_closure(self, tick):
        with self.lock:
            self._flush_chat()
            if self.segment_queue:
                self.pending_segments.append(self.segment_queue.pop(0))
            acts, segs = self.pending_actions, self.pending_segments
            self.pending_actions, self.pending_segments = [], []
        blob = b""
        for atype, _d in acts:
            self.sent_actions.append((tick, atype, time.time()))
        for i, (atype, data) in enumerate(acts):
            # player delta: first action of a closure is relative to 0xFFFF; the server
            # assigns the real player from the connection, so 1 (-> index 0) is what the
            # real client sends for its own actions.
            # player delta: the first action is relative to 0xFFFF, i.e. player_index + 1;
            # the server checks it equals our own player index (ServerSynchronizer.cpp:412)
            blob += build_input_action(atype, ((self.player_index or 0) + 1) & 0xFFFF if i == 0 else 0, data)
        return (tick, blob, len(acts), segs)

    # -- public
    def queue_action(self, atype, data=b""):
        with self.lock:
            if atype in SEGMENTABLE:
                self.chat_queue.append((atype, data))      # same segment path as chat, kept in order with it
            else:
                self.pending_actions.append((atype, data))

    def chat(self, text):
        """Console chat. Sent as InputActionSegments (one segment per tick, <=100 bytes each,
        like the real client). Held back until our player index is known (PlayerJoinGame):
        a segment carrying the wrong player index is dropped by the server."""
        with self.lock:
            self.chat_queue.append(text)

    def _flush_chat(self):
        # called under self.lock from take_closure
        if self.player_index is None:
            return
        while self.chat_queue:
            x = self.chat_queue.pop(0)
            self.chat_seq += 1
            if isinstance(x, tuple):          # a segmentable input action (queue_action)
                self.segment_queue += build_segments(x[0], self.player_index, x[1], self.chat_seq)
                continue
            t = x.encode("utf-8")
            self.segment_queue += build_segments(107, self.player_index, u32v(len(t)) + t, self.chat_seq)

    def run(self, seconds=None):
        end = time.time() + seconds if seconds else None
        last = time.time()
        while not self.stop_flag and (end is None or time.time() < end):
            now = time.time()
            if now - last > 0.1:                     # the loop did not run on time (GIL / machine busy)
                self.loop_gaps.append((now, now - last))
            last = now
            self.pre_drain_tick, self.pre_drain_wall = self.server_tick, self.recv_wall
            self.drain()
            if self.last_drain == 0:
                self.empty_drains += 1
            else:
                self.empty_drains = 0
            if self.state >= ST_INGAME and self.empty_drains >= 60:
                self.log("server stream silent for 1s")
                self.empty_drains = 0
            self.beat()
            if self.debug_stall:
                st, self.debug_stall = self.debug_stall, 0.0
                self.log(f"TEST: stalling the net loop {st}s")
                time.sleep(st)
            time.sleep(1 / 60)

    def leave(self):
        try:
            tick = self.closure_tick or (self.server_tick or 0)
            # A clean quit: the final heartbeat carries a PeerDisconnect(quit) synchronizer action.
            for _ in range(1):
                self.send(build_c2s_heartbeat(self.seq, [(tick + 1, b"", 0, [])], (self.server_tick or 0) + 1,
                                              [bytes([0x01, 0])]))
                self.seq += 1
                tick += 1
                time.sleep(1 / 60)
            # keep answering resend requests briefly so the quit heartbeat is not lost
            end = time.time() + 1.5
            while time.time() < end:
                self.drain()
                time.sleep(1 / 60)
        except OSError:
            pass
        self.sock.close()


def local_checksums(log_text):
    import re
    core = int(re.search(r"Checksum for core: (\d+)", log_text).group(1))
    proto = int(re.search(r"Prototype list checksum: (\d+)", log_text).group(1))
    return struct.pack("<II", core, proto)
