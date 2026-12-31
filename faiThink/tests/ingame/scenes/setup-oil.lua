local p=game.get_player("ThinkTest")
local f,s=p.force,p.surface
for _,name in pairs({"steel-processing","engine","oil-gathering","fluid-handling","automation-2","plastics","sulfur-processing","advanced-circuit","chemical-science-pack"}) do
  if f.technologies[name] then f.technologies[name].researched=true end
end
for name,n in pairs({["pumpjack"]=1,["oil-refinery"]=1,["chemical-plant"]=4,["pipe"]=180,["pipe-to-ground"]=50,["offshore-pump"]=1,["stone-furnace"]=4,["coal"]=240,["stone"]=110,["fast-inserter"]=20,["inserter"]=35,["small-electric-pole"]=80,["wooden-chest"]=35,["iron-plate"]=900,["copper-plate"]=800,["assembling-machine-2"]=12,["transport-belt"]=300,["underground-belt"]=25,["splitter"]=10}) do
  if p.get_item_count(name)<n then p.insert{name=name,count=n-p.get_item_count(name)} end
end
if s.count_entities_filtered{type="resource",name="crude-oil",position={47.5,-20.5},radius=2}==0 then
  assert(s.create_entity{name="crude-oil",position={47.5,-20.5},amount=1000000})
end
rcon.print("oil fixture tick="..game.tick.." oil-processing="..tostring(f.technologies["oil-processing"].researched))
