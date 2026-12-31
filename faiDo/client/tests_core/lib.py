# shared helpers for tests_core scripts (exec'd inside acttest globals)
def inv(name): return q('p.get_main_inventory().get_item_count("%s")' % name)
def slot_of(name):
    """0-based slot index of the first stack of `name` in the main inventory (TEST-ONLY lookup;
    the player program gets this from its mirror perception)."""
    return q('(function() local iv=p.get_main_inventory() for i=1,#iv do if iv[i].valid_for_read and iv[i].name=="%s" then return i-1 end end end)()' % name)
def empty_slot():
    return q('(function() local iv=p.get_main_inventory() for i=1,#iv do if not iv[i].valid_for_read then return i-1 end end end)()')
def give(name, n): lua('p.insert{name="%s", count=%d}' % (name, n))   # TEST-ONLY setup
def cursor(): return q('p.cursor_stack.valid_for_read and {p.cursor_stack.name, p.cursor_stack.count} or false')
def ents(name, r=6): return q('(function() local t={} for _,e in pairs(p.surface.find_entities_filtered{name="%s", position=p.position, radius=%d}) do t[#t+1]={e.position.x,e.position.y,e.direction,e.unit_number} end return t end)()' % (name, r))
def ppos(): v = q('p.position'); return v['x'], v['y']
def clear_area(x, y, r=8):
    lua('for _,e in pairs(p.surface.find_entities_filtered{position={%f,%f}, radius=%d}) do if e.type~="character" and e.type~="resource" then e.destroy() end end' % (x, y, r))
def hand(name):
    """Put `name` into the cursor the way the real client does: E, click the slot, close."""
    s = slot_of(name)
    num = q('p.get_main_inventory()[%d].item_number or 0' % (s + 1))
    act(A.open_character_gui())
    act(A.cursor_transfer(A.player_slot(s), P.item[name], item_number=num))
    act(A.close_gui())
    return s
