local p=game.get_player("ThinkTest")
local s=p.physical_surface
local g=p.get_inventory(defines.inventory.character_armor)[1].grid
if g then rcon.print("tick="..game.tick.." grid="..g.width.."x"..g.height.." gear="..#g.equipment.." charge="..g.available_in_batteries) end
for _,name in ipairs({"solar-panel","accumulator","roboport","passive-provider-chest"}) do
  rcon.print(name.." "..s.count_entities_filtered{name=name,force=p.force})
end
for _,e in pairs(s.find_entities_filtered{type="assembling-machine",force=p.force}) do
  local r=e.get_recipe()
  if r and (r.name=="production-science-pack" or r.name=="utility-science-pack") then
    rcon.print(e.unit_number.." "..r.name.." "..e.products_finished.." "..e.status)
  end
end
