local p=game.get_player("ThinkRun")
if not p or p.physical_surface.name~="nauvis" or storage.builder_start then error("fresh builder fixture only") end
for _,t in pairs({"steam-power","electronics","automation-science-pack","automation","electric-mining-drill","logistics","fast-inserter","logistic-science-pack"}) do
  p.force.technologies[t].researched=true
end
storage.builder_start=game.tick
local failed=0
for _,v in ipairs({{"transport-belt",1400},{"underground-belt",150},{"splitter",30},{"small-electric-pole",200},
 {"electric-mining-drill",28},{"stone-furnace",32},{"offshore-pump",3},{"steam-engine",14},{"boiler",7},
 {"inserter",120},{"burner-inserter",10},{"fast-inserter",20},{"long-handed-inserter",10},{"lab",18},
 {"assembling-machine-1",28},{"pipe",30},{"coal",400},{"wood",50},{"iron-plate",400},{"copper-plate",150}}) do
  local n=p.insert{name=v[1],count=v[2]}
  if n<v[2] then failed=failed+1 rcon.print(v[1].." "..n) end
end
rcon.print("t="..game.tick.." shortage="..failed)
