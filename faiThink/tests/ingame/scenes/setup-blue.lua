local p=game.get_player("ThinkTest")
for name,n in pairs({["advanced-circuit"]=520,["engine-unit"]=350,["sulfur"]=180,["assembling-machine-2"]=10,["small-electric-pole"]=40,["transport-belt"]=180,["long-handed-inserter"]=12,["inserter"]=25,["fast-inserter"]=16,["wooden-chest"]=16}) do
  if p.get_item_count(name)<n then p.insert{name=name,count=n-p.get_item_count(name)} end
end
rcon.print("blue fixture tick="..game.tick.." red circuits="..p.get_item_count("advanced-circuit").." engines="..p.get_item_count("engine-unit").." sulfur="..p.get_item_count("sulfur"))
