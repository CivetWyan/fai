exec(open('tests_core/lib.py').read())
import random
lua('p.teleport(p.surface.find_non_colliding_position("character", {p.position.x + %d, p.position.y}, 20, 1))' % random.randint(15, 40))
lua('p.get_main_inventory().clear() p.clear_cursor()')
px, py = ppos()
tx, ty = int(px + 2) + 0.5, int(py) + 0.5
give('stone-brick', 10); hand('stone-brick')
act(A.selected_entity_changed(tx, ty)); act(A.build_terrain(tx, ty, size=1))
act(A.clear_cursor())
log(q('{p.surface.get_tile(%f,%f).name, p.surface.get_hidden_tile({%f,%f})}' % (tx, ty, tx, ty)))
for name, a in [('terrain', A.begin_mining_terrain(tx, ty)), ('plain', A.begin_mining())]:
    act(A.selected_entity_changed(tx, ty))
    c.queue_action(*a)
    for i in range(3):
        time.sleep(0.4); log(name + ' ' + str(q('{p.mining_state.mining, p.surface.get_tile(%f,%f).name, p.get_main_inventory().get_item_count("stone-brick")}' % (tx, ty))))
    act(A.stop_mining())
