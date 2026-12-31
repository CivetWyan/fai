local p=game.get_player("ThinkTest")
local f=p.force
for _,name in pairs({"construction-robotics","logistic-robotics","robotics","repair-pack"}) do
  f.technologies[name].researched=true
end
for name,n in pairs({["roboport"]=2,["construction-robot"]=20,["logistic-robot"]=10,["repair-pack"]=10,["passive-provider-chest"]=3,["storage-chest"]=3,["fast-inserter"]=30,["inserter"]=20,["small-electric-pole"]=60,["transport-belt"]=200,["wooden-chest"]=20,["iron-plate"]=600,["copper-plate"]=500,["assembling-machine-2"]=10,["assembling-machine-1"]=10}) do
  if p.get_item_count(name)<n then p.insert{name=name,count=n-p.get_item_count(name)} end
end
rcon.print("robot fixture tick="..game.tick)
