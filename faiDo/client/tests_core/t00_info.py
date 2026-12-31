log(q('{p.controller_type, p.character ~= nil, p.position, p.surface.name}'))
log(lua('rcon.print(serpent.line(p.get_main_inventory().get_contents()))'))
log(lua('rcon.print(p.get_main_inventory().get_item_count("iron-plate"))'))
log(q('p.get_main_inventory().get_item_count("iron-plate")'))
