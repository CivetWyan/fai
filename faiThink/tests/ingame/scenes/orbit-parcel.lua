local p=game.get_player("ThinkSpace")
local ship=p.force.platforms[1]
local pad=game.surfaces.nauvis.find_entities_filtered{type="cargo-landing-pad",force=p.force}[1]
if not pad or not ship.hub or ship.space_location.name~="nauvis" then error("expected an orbit lab and receiving pad") end
local item="cargo-landing-pad"
local ground=pad.get_inventory(defines.inventory.cargo_landing_pad_main)
local hub=ship.hub.get_inventory(defines.inventory.hub_main)
if ground.get_item_count(item)+hub.get_item_count(item)==0 then
  if hub.insert{name=item,count=1}~=1 then error("no room") end
end
rcon.print("t="..game.tick.." hub="..hub.get_item_count(item).." ground="..ground.get_item_count(item))
