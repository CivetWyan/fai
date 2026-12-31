local g=game.get_player("ThinkSpace").physical_surface
local n=0
for _,e in pairs(g.find_entities_filtered{type={"train-stop","container","mining-drill","cargo-wagon","locomotive","straight-rail"}}) do
  if e.type=="straight-rail" then n=n+1
  elseif e.type=="train-stop" then rcon.print(e.backer_name.." connected="..tostring(e.connected_rail~=nil))
  elseif e.type=="locomotive" then rcon.print("train="..e.train.id.." manual="..tostring(e.train.manual_mode).." coal="..e.get_fuel_inventory().get_item_count("coal"))
  elseif e.type=="cargo-wagon" then rcon.print("wagon="..e.get_inventory(defines.inventory.cargo_wagon).get_item_count("iron-ore"))
  elseif e.type=="container" and e.position.x==-13.5 then
    local inv=e.get_inventory(defines.inventory.chest)
    rcon.print(e.unit_number.." y="..e.position.y.." iron ore="..inv.get_item_count("iron-ore").." coal="..inv.get_item_count("coal"))
  elseif e.type=="mining-drill" and e.position.x==-15.5 then rcon.print("drill #" ..e.unit_number.." s="..e.status) end
end
rcon.print("rails="..n.." tick="..game.tick)
