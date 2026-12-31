local p = game.get_player("ThinkTest")
local result = {}
for _, e in pairs(p.surface.find_entities_filtered{name="stone-furnace",force=p.force}) do
  result[#result+1] = {unit=e.unit_number,pos=e.position,coal=e.get_fuel_inventory().get_item_count("coal")}
end
rcon.print(helpers.table_to_json({tick=game.tick,furnaces=result,stone=p.get_item_count("stone"),spare=p.get_item_count("stone-furnace")}))
