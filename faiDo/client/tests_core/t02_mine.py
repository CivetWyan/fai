# Mining: ore, tree, rock. Setup (TEST-ONLY RCON): teleport next to the target.
import math
def inv(name): return q('p.get_main_inventory().get_item_count("%s")' % name)
def nearest(filt):
    return q('(function() local s=p.surface local es=s.find_entities_filtered{%s, position=p.position, radius=400} '
             'local best,bd for _,e in pairs(es) do local d=(e.position.x-p.position.x)^2+(e.position.y-p.position.y)^2 '
             'if not bd or d<bd then best,bd=e,d end end return best and {best.position.x,best.position.y,best.name} end)()' % filt)
for label, filt, item in [('ore', "name='iron-ore'", 'iron-ore'), ('tree', "type='tree'", 'wood'), ('rock', "type='simple-entity', name={'big-rock','huge-rock','big-sand-rock'}", 'stone')]:
    t = nearest(filt)
    log(f'{label}: target {t}')
    if not t: check(label + ' target found', False); continue
    x, y, nm = t
    lua('for _,e in pairs(p.surface.find_entities_filtered{position={%f,%f}, radius=3}) do if e.type~="character" and e.type~="resource" and e.type~="tree" and e.type~="simple-entity" then e.destroy() end end' % (x, y))  # TEST-ONLY: clear our own buildings from earlier tests
    log(lua("local np = p.surface.find_non_colliding_position(\"character\", {%f,%f}, 5, 0.5) rcon.print(serpent.line(np)) p.teleport(np)" % (x + 1.2, y))); log(q("{p.character ~= nil, p.position, p.controller_type}"))
    time.sleep(0.5)
    before = inv(item)
    act(A.selected_entity_changed(x, y), 0.3)
    sel = q('p.selected and p.selected.name')
    check(f'{label}: SelectedEntityChanged selects {nm}', sel == nm, sel)
    act(A.begin_mining(), 4.0 if label != 'rock' else 6.0)
    act(A.stop_mining(), 0.5)
    after = inv(item)
    check(f'{label}: BeginMining/StopMining gives {item}', after > before, f'{before}->{after}')
    act(A.selected_entity_cleared(), 0.3)
    check(f'{label}: SelectedEntityCleared', q('p.selected == nil'))
