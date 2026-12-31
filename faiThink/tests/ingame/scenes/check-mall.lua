local p=game.get_player("ThinkTest")
local s=p.surface
rcon.print("tick="..game.tick)
for _,e in pairs(s.find_entities_filtered{name="assembling-machine-1",force=p.force}) do
  local r=e.get_recipe()
  rcon.print("unit="..e.unit_number.." "..(r and r.name or "unset").." total="..e.products_finished.." status="..e.status)
end
