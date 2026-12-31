"""Prototype numeric IDs (as used in input actions) from the downloaded map.

The save's level-init.dat / level.dat carries the server's prototype ID mapping
(PrototypeMigrationList::saveOriginalMappingOfUsedIDs): per ID family a list of
type groups: [count][ (str typename) [count] (str name, id)* ]*. Width of counts
and ids is the family's ID width (u8 or u16). Strings are [u8 len] (0xFF -> u32 len).
Because every group carries its prototype *type* name, we classify families by
those type names, so the parser does not depend on the family order."""
import zipfile, struct, re, io

_NAME = re.compile(rb'^[A-Za-z0-9_\-\.:/ ]+$')

def _rd_str(d, o):
    n = d[o]; o += 1
    if n == 0xFF: n = struct.unpack_from('<I', d, o)[0]; o += 4
    s = d[o:o + n]
    if len(s) != n or not n or not _NAME.match(s): raise ValueError
    return s.decode(), o + n

def _rd(d, o, w):
    if o + w > len(d): raise ValueError
    return (d[o] if w == 1 else struct.unpack_from('<H' if w == 2 else '<I', d, o)[0]), o + w

def _family(d, o, w):
    n, o = _rd(d, o, w); groups = {}
    if n > 200: raise ValueError
    for _ in range(n):
        t, o = _rd_str(d, o); c, o = _rd(d, o, w)
        if c > 20000: raise ValueError
        g = groups.setdefault(t, {})
        for _ in range(c):
            nm, o = _rd_str(d, o); i, o = _rd(d, o, w); g[nm] = i
    return groups, o

def parse_mapping(d, start):
    """Parse families from start; returns list of (width, groups) and end."""
    fams, o = [], start
    while True:
        best = None
        for w in (2, 1, 4):
            try:
                g, e = _family(d, o, w)
            except (ValueError, IndexError, UnicodeDecodeError):
                continue
            if g or best is None: best = (w, g, e)
            if g: break
        if best is None: break
        w, g, e = best
        if not g and not (d[o:o + w] == b'\0' * w): break
        fams.append((w, g)); o = e
        if not g and len(fams) > 60: break
    return fams, o

def find_start(d):
    """The first family (CustomInputPrototype, which contains 'custom-input')."""
    i = d.find(b'\x0ccustom-input')
    if i < 0: raise ValueError('no custom-input group')
    # go back over the group count (u16) and leading empty u8/u16 families
    return i - 2

def load_level(mapzip_bytes_or_path):
    z = zipfile.ZipFile(io.BytesIO(mapzip_bytes_or_path) if isinstance(mapzip_bytes_or_path, (bytes, bytearray)) else mapzip_bytes_or_path)
    n = next(x for x in z.namelist() if x.endswith('/level-init.dat') or x.endswith('/level.dat0'))
    names = z.namelist()
    li = [x for x in names if x.endswith('/level-init.dat')]
    if li: return z.read(li[0])
    # level.dat0..N are zlib-compressed chunks
    import zlib
    parts = sorted([x for x in names if re.search(r'/level\.dat\d+$', x)], key=lambda x: int(re.search(r'(\d+)$', x)[1]))
    return zlib.decompress(z.read(parts[0]))

ITEM_TYPES = {'item', 'ammo', 'armor', 'blueprint', 'blueprint-book', 'capsule', 'copy-paste-tool', 'deconstruction-item',
              'gun', 'item-with-entity-data', 'item-with-inventory', 'item-with-label', 'item-with-tags', 'module',
              'rail-planner', 'repair-tool', 'selection-tool', 'space-platform-starter-pack', 'spidertron-remote',
              'tool', 'upgrade-item'}

class ProtoIDs:
    def __init__(self, mapzip):
        d = load_level(mapzip)
        fams, _ = parse_mapping(d, find_start(d))
        self.families = fams
        self.by_type = {}      # prototype type name -> {name: id}
        for w, g in fams:
            for t, m in g.items(): self.by_type.setdefault(t, {}).update(m)
        def fam_with(t):
            for w, g in fams:
                if t in g: return {n: i for gg in g.values() for n, i in gg.items()}
            return {}
        self.item = fam_with('item')
        self.recipe = fam_with('recipe')
        self.technology = fam_with('technology')
        self.tile = fam_with('tile')
        self.fluid = fam_with('fluid')
        self.quality = fam_with('quality')
        self.entity = fam_with('assembling-machine') or fam_with('character')
        self.item_name = {v: k for k, v in self.item.items()}
        self.recipe_name = {v: k for k, v in self.recipe.items()}
        self.entity_name = {v: k for k, v in self.entity.items()}

if __name__ == '__main__':
    import sys
    p = ProtoIDs(sys.argv[1])
    for w, g in p.families:
        print('family w=%d groups=%d entries=%d types=%s' % (w, len(g), sum(len(x) for x in g.values()), list(g)[:6]))
    for k in sys.argv[2:]:
        print(k, {a: getattr(p, a).get(k) for a in ('item', 'recipe', 'technology', 'entity', 'tile', 'quality')})
