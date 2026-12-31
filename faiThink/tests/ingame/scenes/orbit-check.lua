local p=game.get_player("ThinkSpace")
local f=p.force
rcon.print("tick="..game.tick.." launched="..tostring(f.rockets_launched).." player="..p.physical_surface.name.." platform tech="..tostring(f.technologies["space-platform"].researched))
for _,s in pairs(game.get_surface("nauvis").find_entities_filtered{type="rocket-silo",force=f}) do
  rcon.print("silo="..s.unit_number.." parts="..s.rocket_parts.."/"..s.prototype.rocket_parts_required.." status="..tostring(s.rocket_silo_status))
end
for i,q in pairs(f.platforms) do
  local hub=q.hub
  rcon.print("platform="..q.name.." location="..tostring(q.space_location and q.space_location.name).." hub="..tostring(hub and hub.valid and hub.unit_number).." weight="..tostring(q.weight))
  if hub and hub.valid then
    local inv=hub.get_inventory(defines.inventory.hub_main)
    for _,e in pairs(inv.get_contents()) do rcon.print(e.name.." "..e.count) end
  end
end
