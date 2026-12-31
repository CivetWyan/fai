local p=game.get_player("ThinkShip")
local ship=p.force.platforms[1]
if not (ship and ship.paused and ship.hub and ship.weight==319600 and ship.space_location and ship.space_location.name=="nauvis" and game.tick>381000) then error("expected returned test ship") end
local inv=ship.hub.get_inventory(defines.inventory.hub_main)
local item="cargo-landing-pad"
if game.surfaces.nauvis.count_entities_filtered{type={"cargo-landing-pad","temporary-container"}}>0 or p.get_item_count(item)>0 or inv.get_item_count(item)>0 then error("expected empty trial destination") end
rcon.print("t="..game.tick.." added pad="..inv.insert{name=item,count=1})
