local p = game.get_player("ThinkTest")
local chests = {}
local machines = {}
for _, e in pairs(p.surface.find_entities_filtered{name="wooden-chest",force=p.force}) do
  local inv=e.get_inventory(defines.inventory.chest)
  chests[#chests+1]={id=e.unit_number,pos=e.position,gears=inv.get_item_count("iron-gear-wheel"),iron=inv.get_item_count("iron-plate")}
end
for _, e in pairs(p.surface.find_entities_filtered{name="assembling-machine-2",force=p.force}) do
  machines[#machines+1]={id=e.unit_number,products=e.products_finished,energy=e.energy}
end
rcon.print(helpers.table_to_json({tick=game.tick,chests=chests,machines=machines}))
