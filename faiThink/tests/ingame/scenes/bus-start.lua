local p=game.get_player("ThinkBus")
if not p or p.physical_surface.name~="nauvis" or storage.think_bus_start then error("fresh bus fixture only") end
for _,t in pairs({"steam-power","electronics","automation-science-pack","automation","electric-mining-drill","logistics","fast-inserter","logistic-science-pack"}) do
  p.force.technologies[t].researched=true
end
storage.think_bus_start=game.tick
for _,v in pairs({{"transport-belt",30},{"underground-belt",12},{"splitter",4},{"small-electric-pole",6}}) do
  rcon.print(v[1].." "..p.insert{name=v[1],count=v[2]})
end
rcon.print("t="..game.tick)
