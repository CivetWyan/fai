local p=game.get_player("ThinkTest")
local m=p.get_main_inventory()
local extra=m.get_item_count("iron-gear-wheel")-120
if extra>0 then m.remove{name="iron-gear-wheel",count=extra} end
for name,n in pairs({["iron-plate"]=350,["copper-plate"]=700,["electronic-circuit"]=650,["small-electric-pole"]=90,["assembling-machine-2"]=18,["transport-belt"]=320,["fast-inserter"]=30,["inserter"]=40,["long-handed-inserter"]=20,["wooden-chest"]=30,["gun-turret"]=6,["firearm-magazine"]=180}) do
  if p.get_item_count(name)<n then p.insert{name=name,count=n-p.get_item_count(name)} end
end
rcon.print("circuit fixture tick="..game.tick.." plastic in character="..p.get_item_count("plastic-bar"))
