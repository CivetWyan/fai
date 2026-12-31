local f=game.get_player("ThinkSpace").force
for _,pf in pairs(f.platforms) do
  local q=pf.surface
  local inv=pf.hub and pf.hub.get_inventory(defines.inventory.hub_main)
  if inv then
    rcon.print("t="..game.tick.." ship="..pf.name.." weight="..pf.weight.." tiles="..q.count_tiles_filtered{name="space-platform-foundation"}.." ghosts="..q.count_entities_filtered{type={"entity-ghost","tile-ghost"}}.." white="..inv.get_item_count("space-science-pack").." loose floor="..inv.get_item_count("space-platform-foundation"))
    for _,e in pairs(q.find_entities_filtered{type={"asteroid-collector","assembling-machine","furnace"}}) do
      rcon.print(e.name.." "..e.position.x..","..e.position.y.." status="..tostring(e.status).." batches="..tostring(e.type~="asteroid-collector" and e.products_finished or "-"))
    end
  end
end
