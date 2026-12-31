local p=game.get_player("ThinkTest")
local s=p.surface
rcon.print("tick="..game.tick.." ghosts="..s.count_entities_filtered{type="entity-ghost",force=p.force})
for _,e in pairs(s.find_entities_filtered{name="roboport",force=p.force}) do
  local n=e.logistic_network
  rcon.print("roboport="..e.unit_number.." construction="..(n and n.all_construction_robots or 0).." logistic="..(n and n.all_logistic_robots or 0))
end
for _,e in pairs(s.find_entities_filtered{name="assembling-machine-2",force=p.force}) do
  local r=e.get_recipe()
  if r and r.name=="electronic-circuit" then rcon.print("circuit machine="..e.unit_number.." total="..e.products_finished) end
end
