"""Run factorio.exe's own InputAction deserialiser in a CPU emulator to find
exact action boundaries in a byte stream (no game process, no memory reading
of any running game: this only executes the parser code on our bytes)."""
import struct, pefile, bisect
from unicorn import *
from unicorn.x86_const import *
import os as _os
# the exact Windows 2.1.26 build whose PDB gave publics.txt; provide your own copy via HP_FACTORIO_EXE
EXE = _os.environ.get('HP_FACTORIO_EXE') or _os.path.join(_os.path.dirname(_os.path.abspath(__file__)), 'factorio-2.1.26-win64.exe')
_pe = pefile.PE(EXE, fast_load=True)
IB = _pe.OPTIONAL_HEADER.ImageBase
IMG = _pe.get_memory_mapped_image()
SYMS = []
with open(__file__.rsplit('emu.py',1)[0] + 'publics.txt', encoding='utf-8') as symbols_file:
    for line in symbols_file:
        a, n = line.rstrip('\n').split(' ', 1)
        SYMS.append((int(a, 16), n))
SYMS.sort(); ADDRS = [a for a, _ in SYMS]; BYNAME = {}
for a, n in SYMS: BYNAME.setdefault(n, a)
def symname(va):
    rva = va - IB; i = bisect.bisect_right(ADDRS, rva) - 1
    if i < 0: return hex(va)
    a, n = SYMS[i]; return n if a == rva else '%s+%x' % (n, rva - a)

STACK, STACK_SZ = 0x7000_0000, 0x10_0000
HEAP, HEAP_SZ = 0x6000_0000, 0x400_0000
FAKE = 0x5000_0000           # stream obj, vtable, deserialiser obj, args
HOOKS = 0x5100_0000          # stub addresses
DONE = HOOKS + 0xF00
TEB = 0x5200_0000

class EmuError(Exception): pass

class Emu:
    def __init__(self):
        u = self.u = Uc(UC_ARCH_X86, UC_MODE_64)
        size = (len(IMG) + 0xFFF) & ~0xFFF
        u.mem_map(IB, size); u.mem_write(IB, IMG)
        u.mem_map(STACK, STACK_SZ); u.mem_map(HEAP, HEAP_SZ)
        u.mem_map(FAKE, 0x10000); u.mem_map(HOOKS, 0x1000); u.mem_map(TEB, 0x10000)
        u.mem_write(HOOKS, b'\xc3' * 0x1000)
        u.reg_write(UC_X86_REG_GS_BASE, TEB)
        u.mem_write(TEB + 0x30, struct.pack('<Q', TEB))
        self.pristine_data = None
        self.funcs = {}
        def reg(name, fn):
            self.funcs[IB + BYNAME[name]] = fn
        # allocation / CRT
        for n in ['??2@YAPEAX_K@Z', 'malloc', '??_U@YAPEAX_K@Z']:
            if n in BYNAME: reg(n, self._new)
        for n in ['??3@YAXPEAX@Z', '??3@YAXPEAX_K@Z', '??_V@YAXPEAX@Z', 'free', '??_V@YAXPEAX_K@Z']:
            if n in BYNAME: reg(n, self._free)
        reg('_CxxThrowException', self._throw)
        for a, n in SYMS:   # exception constructors = parse error (avoid running CRT error paths)
            if (n.startswith('??0') and ('Exception@@QEAA@' in n or 'BadDeserialisedEnum@@QEAA@' in n)) or n.startswith('?ssprintf@@') or n.startswith('?vssprintf@@'):
                self.funcs[IB + a] = lambda n=n: self._error('exception: ' + n[:80])
        # stream vtable: slot i -> HOOKS + i*16
        self.vt = FAKE + 0x100
        for i in range(32):
            u.mem_write(self.vt + 8*i, struct.pack('<Q', HOOKS + i*16))
        u.mem_write(FAKE, struct.pack('<Q', self.vt))   # stream object at FAKE
        self.vtw = FAKE + 0x300                          # write-stream vtable: slots at HOOKS+0x400
        for i in range(32):
            u.mem_write(self.vtw + 8*i, struct.pack('<Q', HOOKS + 0x400 + i*16))
        u.mem_write(FAKE + 0x40, struct.pack('<Q', self.vtw))  # write stream object at FAKE+0x40
        self.ser = FAKE + 0x3000
        self.deser = FAKE + 0x1000                         # Deserialiser: [0]=stream*
        u.hook_add(UC_HOOK_CODE, self._code, begin=HOOKS, end=HOOKS + 0xFFF)
        for va in self.funcs:
            u.hook_add(UC_HOOK_CODE, self._code, begin=va, end=va)
        u.hook_add(UC_HOOK_MEM_UNMAPPED, self._unmapped)
        self.data_reads = set()
        d = [s for s in _pe.sections if s.Name.startswith(b'.data')][0]
        self.data_lo, self.data_hi = IB + d.VirtualAddress, IB + d.VirtualAddress + d.Misc_VirtualSize
        u.hook_add(UC_HOOK_MEM_READ, self._dread, begin=self.data_lo, end=self.data_hi)
        # Prototype ID validation: make every PrototypeList::indexToPrototype a
        # 65536-entry vector of non-null fake prototype pointers (real server
        # data only carries valid ids; this only affects validation).
        PT = 0x5300_0000; u.mem_map(PT, 0x100000)
        u.mem_write(PT, struct.pack('<Q', PT + 0x80000) * 65536)
        self.proto_fake = PT + 0x80000
        for a, n in SYMS:
            if n.startswith('?indexToPrototype@?$PrototypeList@'):
                u.mem_write(IB + a, struct.pack('<QQQ', PT, PT + 65536*8, PT + 65536*8))
        self.snapshot = u.mem_read(self.data_lo, self.data_hi - self.data_lo)
        self.snapshot_b = bytes(self.snapshot)   # immutable copy: restoring it each call must not re-copy 8 MB

    # --- hooks
    def _ret(self, rax):
        u = self.u; rsp = u.reg_read(UC_X86_REG_RSP)
        ra = struct.unpack('<Q', u.mem_read(rsp, 8))[0]
        u.reg_write(UC_X86_REG_RSP, rsp + 8); u.reg_write(UC_X86_REG_RAX, rax)
        u.reg_write(UC_X86_REG_RIP, ra)
    def _new(self):
        n = self.u.reg_read(UC_X86_REG_RCX); p = self.hp
        self.hp = (self.hp + n + 0x2F) & ~0xF
        if self.hp > HEAP + HEAP_SZ: raise EmuError('heap exhausted')
        self._ret(p)
    def _free(self): self._ret(0)
    def _error(self, msg):
        self.err = msg + ' from ' + self._caller(); self.u.emu_stop()
    def _throw(self):
        u = self.u; rsp = u.reg_read(UC_X86_REG_RSP)
        ra = struct.unpack('<Q', u.mem_read(rsp, 8))[0]
        self.err = 'throw from ' + symname(ra); u.emu_stop()
    def _code(self, u, addr, size, _):
        if addr in self.funcs: self.funcs[addr](); return
        if addr == DONE: u.emu_stop(); return
        if addr >= HOOKS + 0x400:
            slot = (addr - HOOKS - 0x400) // 16
            if slot == 1:
                buf = u.reg_read(UC_X86_REG_RDX); n = u.reg_read(UC_X86_REG_R8)
                self.out += bytes(u.mem_read(buf, n)); self._ret(n)
            else:
                self.err = 'unknown write-stream slot %d from %s' % (slot, self._caller()); u.emu_stop()
            return
        slot = (addr - HOOKS) // 16
        if slot == 1:      # read(void* buf, size_t n) -> size_t
            buf = u.reg_read(UC_X86_REG_RDX); n = u.reg_read(UC_X86_REG_R8)
            chunk = self.data[self.pos:self.pos + n]; self.pos += len(chunk)
            u.mem_write(buf, bytes(chunk)); self._ret(len(chunk))
        elif slot == 4:    # remaining bytes
            self._ret(len(self.data) - self.pos)
        else:
            self.err = 'unknown stream vtable slot %d called from %s' % (slot, self._caller()); u.emu_stop()
    def _caller(self):
        rsp = self.u.reg_read(UC_X86_REG_RSP)
        return symname(struct.unpack('<Q', self.u.mem_read(rsp, 8))[0])
    def _unmapped(self, u, access, addr, size, value, _):
        self.err = 'unmapped access %x at %s' % (addr, symname(u.reg_read(UC_X86_REG_RIP))); return False
    def _dread(self, u, access, addr, size, value, _):
        self.data_reads.add((u.reg_read(UC_X86_REG_RIP), addr))

    def call(self, fn_va, args, data, pos=0, max_ins=5_000_000, keep_heap=None):
        u = self.u
        if keep_heap is None: u.mem_write(self.data_lo, self.snapshot_b)
        self.data, self.pos, self.err, self.hp = data, pos, None, keep_heap or HEAP
        self.out = b''
        u.mem_write(self.deser, bytes(0x200)); u.mem_write(self.deser, struct.pack('<Q', FAKE))
        u.mem_write(self.ser, bytes(0x200)); u.mem_write(self.ser + 0x50, struct.pack('<Q', FAKE + 0x40))
        rsp = STACK + STACK_SZ - 0x1000
        u.mem_write(rsp, struct.pack('<Q', DONE))
        regs = [UC_X86_REG_RCX, UC_X86_REG_RDX, UC_X86_REG_R8, UC_X86_REG_R9]
        for r, v in zip(regs, args): u.reg_write(r, v)
        u.reg_write(UC_X86_REG_RSP, rsp)
        try:
            u.emu_start(fn_va, DONE, count=max_ins)
        except UcError as e:
            if not self.err: self.err = 'UcError %s at %s' % (e, symname(u.reg_read(UC_X86_REG_RIP)))
        if self.err: raise EmuError(self.err)
        return self.pos

    def parse_action(self, data, pos, last_player):
        """Parse one network-closure action at data[pos:]. Returns (type, player, end)."""
        obj = HEAP + HEAP_SZ - 0x1000   # InputAction storage (0x80 bytes) outside bump area
        lp = FAKE + 0x2000
        self.u.mem_write(lp, struct.pack('<H', last_player))
        self.u.mem_write(obj, b'\0' * 0x80)
        end = self.call(IB + 0x192e830, [0, obj, self.deser, lp], data, pos)
        t, pl = struct.unpack('<HH', self.u.mem_read(obj + 8, 4))
        return t, pl, end

    def roundtrip(self, data, pos, last_player):
        """Parse one action, then re-serialise its data with the engine's saveUnion.
        Returns (type, player, end, reserialised_data_bytes)."""
        obj = HEAP + HEAP_SZ - 0x1000
        lp = FAKE + 0x2000
        self.u.mem_write(lp, struct.pack('<H', last_player)); self.u.mem_write(obj, bytes(0x80))
        end = self.call(IB + 0x192e830, [0, obj, self.deser, lp], data, pos)
        t, pl = struct.unpack('<HH', self.u.mem_read(obj + 8, 4))
        hp = self.hp
        self.call(IB + 0xb8fc50, [obj, self.ser], b'', 0, keep_heap=hp)
        return t, pl, end, self.out

class HeartbeatParser(Emu):
    """Parse a full server->client heartbeat (bytes after the 1-byte network
    message header) with the engine's own ServerToClientHeartbeatMessage ctor,
    recording exact byte spans of every closure / action / segment."""
    def __init__(self):
        super().__init__()
        self.ev = []
        marks = {
            IB + 0xd51200: 'closure',      # TickClosure(Deserialiser&, bool)
            IB + 0x192e830: 'action',      # construct InputAction (type, player delta, data)
            IB + 0xb8d250: 'data',         # loadConstructActionData entry
            IB + 0xb8ddcf: 'data_end',     # its single ret
            IB + 0x192e8a0: 'segment',     # construct InputActionSegment
            IB + 0x192e949: 'segment_end',
            IB + 0x1684aa0: 'sync',        # emplace ServerToClientSynchronizerAction
            IB + 0xd3136e: 'base_end',     # after Heartbeat::loadBase (closures done)
        }
        self.marks = marks
        for va in marks:
            self.u.hook_add(UC_HOOK_CODE, self._mark, begin=va, end=va)
    def _mark(self, u, addr, size, _):
        k = self.marks[addr]
        if k == 'data':
            rcx = u.reg_read(UC_X86_REG_RCX)
            t, pl = struct.unpack('<HH', u.mem_read(rcx + 8, 4))
            self.ev.append((k, self.pos, t, pl))
        else:
            self.ev.append((k, self.pos))
    def parse(self, payload):
        self.ev = []
        obj = HEAP + HEAP_SZ - 0x2000
        self.u.mem_write(obj, bytes(0x100))
        end = self.call(IB + 0xd312b0, [obj, self.deser, 0], payload, 0, max_ins=50_000_000)
        flags = payload[0]; seq = struct.unpack_from('<I', payload, 1)[0]
        b, e_ = struct.unpack('<QQ', self.u.mem_read(obj + 0x48, 16))   # requests vector<u32>
        requests = list(struct.unpack('<%dI' % ((e_ - b) // 4), self.u.mem_read(b, e_ - b))) if e_ > b else []
        base_end = next((e[1] for e in self.ev if e[0] == 'base_end'), None)
        closures, cur, segs, syncs = [], None, [], []
        for e in self.ev:
            k = e[0]
            if k == 'closure':
                cur = {'tick': struct.unpack_from('<Q', payload, e[1])[0], 'actions': [], 'segments': []}
                closures.append(cur)
            elif k == 'data': cur['actions'].append({'type': e[2], 'player': e[3], 'start': e[1]})
            elif k == 'data_end': a = cur['actions'][-1]; a['data'] = payload[a['start']:e[1]]
            elif k == 'segment': cur['segments'].append({'start': e[1]})
            elif k == 'segment_end': s = cur['segments'][-1]; s['raw'] = payload[s['start']:e[1]]
            elif k == 'sync': syncs.append(e[1])
        return {'flags': flags, 'seq': seq, 'closures': closures, 'sync_starts': syncs,
                'requests': requests, 'base_end': base_end,
                'consumed': end, 'length': len(payload)}

def parse_replay(data, emu=None):
    """Walk a replay.dat with the engine's InputAction(Deserialiser&, bool) ctor."""
    e = emu or Emu(); pos = 0; out = []
    obj = HEAP + HEAP_SZ - 0x1000
    while pos < len(data):
        e.u.mem_write(obj, bytes(0x80))
        start = pos
        # data start = after type u16v, tick u64, player u16v
        end = e.call(IB + 0xb8d1a0, [obj, e.deser, 0], data, pos)
        t, pl = struct.unpack('<HH', e.u.mem_read(obj + 8, 4))
        tick = struct.unpack('<Q', e.u.mem_read(obj, 8))[0]
        out.append((tick, t, pl, data[start:end])); pos = end
    return out
