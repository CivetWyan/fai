local f=game.get_player("ThinkShip").force
for i,pf in pairs(f.platforms) do
  if pf.hub then
    local g=pf.surface
    local inv=pf.hub.get_inventory(defines.inventory.hub_main)
    rcon.print("t="..game.tick.." "..pf.name.." "..(pf.space_location and pf.space_location.name or "-").." distance="..tostring(pf.distance).." speed="..tostring(pf.speed).." paused="..tostring(pf.paused))
    rcon.print("tiles="..g.count_tiles_filtered{name="space-platform-foundation"}.." ghosts="..g.count_entities_filtered{type={"entity-ghost","tile-ghost"}}.." weight="..pf.weight.." loose floor="..inv.get_item_count("space-platform-foundation"))
    for _,e in pairs(g.find_entities_filtered{type={"thruster","pump","storage-tank","assembling-machine"}}) do
      local recipe=e.type=="assembling-machine" and e.get_recipe()
      local fluids=""
      for k,n in pairs(e.get_fluid_contents()) do fluids=fluids.." "..k.."="..math.floor(n) end
      rcon.print(e.name.." "..e.position.x..","..e.position.y.." s="..tostring(e.status)..fluids)
    end
  else rcon.print("starter pending") end
end
