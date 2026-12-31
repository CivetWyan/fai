local p=game.get_player("ThinkTest")
for _,name in ipairs({"advanced-material-processing-2","utility-science-pack","production-science-pack","railway","low-density-structure","productivity-module","robotics"}) do
  p.force.technologies[name].researched=true
end
for name,n in pairs({["electric-furnace"]=90,["productivity-module"]=90,["rail"]=1800,["low-density-structure"]=260,["processing-unit"]=180,["flying-robot-frame"]=90,["assembling-machine-2"]=14,["small-electric-pole"]=65,["transport-belt"]=180,["fast-transport-belt"]=180,["underground-belt"]=30,["splitter"]=15,["long-handed-inserter"]=24,["inserter"]=50,["fast-inserter"]=60,["wooden-chest"]=20}) do
  if p.get_item_count(name)<n then p.insert{name=name,count=n-p.get_item_count(name)} end
  if p.get_item_count(name)<n then rcon.print("shortage "..name.." "..p.get_item_count(name)) end
end
rcon.print("late fixture tick="..game.tick.." purple="..p.get_item_count("production-science-pack").." yellow="..p.get_item_count("utility-science-pack").." rail="..p.get_item_count("rail"))
