local p=game.get_player("ThinkShip")
local ship=p.force.platforms[1]
local item="cargo-landing-pad"
local pack="metallurgic-science-pack"
local inv=ship.hub.get_inventory(defines.inventory.hub_main)
local trash=ship.hub.get_inventory(defines.inventory.hub_trash)
rcon.print("t="..game.tick.." onboard="..inv.get_item_count(item).." pending="..trash.get_item_count(item).." backpack="..p.get_item_count(item))
rcon.print("character="..p.physical_surface.name.." packs on ship="..inv.get_item_count(pack).." pending="..trash.get_item_count(pack).." backpack="..p.get_item_count(pack))
for _,s in pairs(game.surfaces) do
  for _,e in pairs(s.find_entities_filtered{type={"cargo-landing-pad","temporary-container","cargo-pod"}}) do
    rcon.print(s.name.." "..e.name.." "..e.position.x..","..e.position.y.." pads="..e.get_item_count(item).." packs="..e.get_item_count(pack))
  end
end
