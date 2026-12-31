local p=game.get_player("ThinkSpace")
local f=p.force
rcon.print("t="..game.tick.." research="..(f.current_research and f.current_research.name or "-").." progress="..f.research_progress)
for _,e in pairs(game.surfaces.nauvis.find_entities_filtered{type={"cargo-landing-pad","lab"}}) do
  local inv=e.get_inventory(e.type=="lab" and defines.inventory.lab_input or defines.inventory.cargo_landing_pad_main)
  rcon.print(e.name.." "..e.unit_number.." white="..inv.get_item_count("space-science-pack").." floors="..inv.get_item_count("space-platform-foundation").." pad="..inv.get_item_count("cargo-landing-pad"))
end
for _,pf in pairs(f.platforms) do
  if pf.hub then rcon.print(pf.name.." paused="..tostring(pf.paused).." white="..pf.hub.get_inventory(defines.inventory.hub_main).get_item_count("space-science-pack")) end
end
