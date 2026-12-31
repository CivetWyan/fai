open('captures/core_map.zip', 'wb').write(c.map_bytes())
import protoids
h = protoids.ProtoIDs('captures/human3_map.zip')
for k in ('item', 'recipe', 'entity', 'technology', 'tile', 'fluid', 'quality'):
    a, b = getattr(P, k), getattr(h, k)
    check(f'{k} ids identical to human3 map ({len(a)} names)', a == b, f'{len(a)} vs {len(b)}')
