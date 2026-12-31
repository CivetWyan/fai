local p=game.get_player("ThinkTest")
local f=p.force
for _,name in pairs({"steam-power","electronics","automation-science-pack","automation","logistics","logistic-science-pack","steel-processing","automation-2","fast-inserter","electric-mining-drill","electric-energy-distribution-1"}) do
  f.technologies[name].researched=true
end
for name,n in pairs({["assembling-machine-1"]=16,["fast-inserter"]=16,["inserter"]=35,["long-handed-inserter"]=10,["small-electric-pole"]=50,["transport-belt"]=100,["wooden-chest"]=30,["iron-plate"]=2200,["copper-plate"]=600,["wood"]=120,["stone"]=150,["copper-cable"]=80}) do
  if p.get_item_count(name)<n then p.insert{name=name,count=n-p.get_item_count(name)} end
end
rcon.print("mall fixture tick="..game.tick.." hp="..p.character.health)
