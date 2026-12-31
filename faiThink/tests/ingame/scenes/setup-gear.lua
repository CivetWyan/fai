local p = game.get_player("ThinkTest")
local s = p.surface
local f = p.force
for _,name in pairs({"steam-power","electronics","automation-science-pack","automation","logistics","logistic-science-pack","steel-processing","automation-2","fast-inserter","electric-energy-distribution-1"}) do
  f.technologies[name].researched=true
end
for name,n in pairs({["assembling-machine-2"]=5,["fast-inserter"]=20,["small-electric-pole"]=40,["transport-belt"]=100,["wooden-chest"]=6,["iron-plate"]=2400}) do
  if p.get_item_count(name)<n then p.insert{name=name,count=n-p.get_item_count(name)} end
end
local q=s.find_non_colliding_position("electric-energy-interface",{25,-4},15,1)
local src=s.find_entities_filtered{name="electric-energy-interface"}[1]
if not src then
  src=s.create_entity{name="electric-energy-interface",position=q,force=f}
  src.power_production=5000000
  src.power_usage=0
  local a=s.find_non_colliding_position("substation",{q.x+2,q.y},5,1)
  s.create_entity{name="substation",position=a,force=f}
end
rcon.print("gear fixture prepared")
