exec(open('tests_core/lib.py').read())
import random
lua('p.teleport(p.surface.find_non_colliding_position("character", {p.position.x + %d, p.position.y + %d}, 20, 1))' % (random.randint(-40, 40), random.randint(-40, 40)))  # TEST-ONLY: fresh ground
x0, y0 = ppos(); x0, y0 = round(x0), round(y0)
clear_area(x0, y0, 10)
lua('p.get_main_inventory().clear() p.clear_cursor()')
tile = lambda x, y: q('p.surface.get_tile(%f,%f).name' % (x, y))
# ---- BuildTerrain with stone-brick
give('stone-brick', 50)
hand('stone-brick')
tx, ty = x0 + 3.5, y0 + 2.5
t0 = tile(tx, ty)
for size in (1,):
    act(A.selected_entity_changed(tx, ty)); act(A.build_terrain(tx, ty, size=size), 0.3)
t1 = tile(tx, ty)
used = 50 - (cursor() or [0, 0])[1]
n = q('p.surface.count_tiles_filtered{name="stone-path", position={%f,%f}, radius=4}' % (tx, ty))
check('BuildTerrain stone-brick', t1 == 'stone-path', f'{t0}->{t1} bricks used {used}, stone-path tiles {n}')
act(A.selected_entity_changed(tx + 3, ty)); act(A.build_terrain(tx + 3, ty, size=3), 0.3)
n2 = q('p.surface.count_tiles_filtered{name="stone-path", position={%f,%f}, radius=6}' % (tx, ty))
log(f'size=3 -> stone-path tiles {n2} (was {n})')
check('BuildTerrain size 3 places a 3x3', n2 - n == 9, n2 - n)
act(A.clear_cursor())
# ---- BeginMiningTerrain: pick a stone-path tile back up
b0 = inv('stone-brick')
act(A.selected_entity_changed(tx, ty)); act(A.begin_mining_terrain(tx, ty), 1.0); act(A.stop_mining())
t2 = tile(tx, ty)
check('BeginMiningTerrain mines stone-path', t2 != 'stone-path' and inv('stone-brick') > b0, f'{t1}->{t2} bricks {b0}->{inv("stone-brick")}')
# ---- QuickBarPickSlot
lua('p.set_quick_bar_slot(1, 1, "stone-brick")')   # TEST-ONLY: set a quickbar slot (QuickBarSetSlot not tested here)
act(A.quick_bar_pick_slot(0, 0))
check('QuickBarPickSlot(page 0, slot 0) puts stone-brick in hand', cursor() and cursor()[0] == 'stone-brick', cursor())
act(A.clear_cursor())
# ---- DropItem target
give('coal', 10); hand('coal')
px, py = ppos()
act(A.selected_entity_changed(px + 1.5, py)); act(A.drop_item(px + 1.5, py))
gi = q('(function() local t={} for _,e in pairs(p.surface.find_entities_filtered{name="item-on-ground", position=p.position, radius=8}) do t[#t+1]={e.position.x,e.position.y,e.stack.name} end return t end)()')
check('DropItem puts coal on ground', any(g[2] == 'coal' for g in gi), f'player {px,py} items {gi}')
act(A.clear_cursor())
