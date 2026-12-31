local p=game.get_player("ThinkTest")
for _,name in ipairs({"advanced-oil-processing","lubricant","electric-engine","battery","processing-unit","rocket-fuel","concrete"}) do
  p.force.technologies[name].researched=true
end
for name,n in pairs({["advanced-circuit"]=32,["electronic-circuit"]=360,["engine-unit"]=40,["stone-brick"]=160,["iron-ore"]=40,["chemical-plant"]=6,["oil-refinery"]=1,["assembling-machine-2"]=6,["offshore-pump"]=3,["pipe"]=150,["pipe-to-ground"]=65,["small-electric-pole"]=60,["inserter"]=20,["fast-inserter"]=20,["wooden-chest"]=25}) do
  if p.get_item_count(name)<n then p.insert{name=name,count=n-p.get_item_count(name)} end
end
rcon.print("advanced fixture tick="..game.tick.." sulfur="..p.get_item_count("sulfur").." battery="..p.get_item_count("battery").." processing-unit="..p.get_item_count("processing-unit").." rocket-fuel="..p.get_item_count("rocket-fuel"))
