# walking + inventory check + mine a nearby resource/tree
log(lua('rcon.print(serpent.line({pos=p.position, inv=p.get_main_inventory().get_contents()}))'))
act(A.start_walking(1, 0), 1.0); act(A.stop_walking(), 0.5)
log(lua('rcon.print(serpent.line(p.position))'))
