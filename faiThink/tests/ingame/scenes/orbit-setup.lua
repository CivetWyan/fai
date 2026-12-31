local p=game.get_player("ThinkSpace")
local s,f=p.surface,p.force
local function unlock(name)
  local t=f.technologies[name]
  if not t or t.researched then return end
  for k in pairs(t.prerequisites) do unlock(k) end
  t.researched=true
end
for _,name in pairs({"rocket-silo","construction-robotics","electric-energy-distribution-2","personal-roboport-equipment","battery-equipment","power-armor","railway","automated-rail-transportation","solar-energy","fast-inserter"}) do unlock(name) end
for name,n in pairs({["rocket-silo"]=1,["cargo-landing-pad"]=1,["space-platform-starter-pack"]=1,["steel-chest"]=14,["wooden-chest"]=16,["inserter"]=24,["fast-inserter"]=28,["small-electric-pole"]=80,["rocket-fuel"]=200,["low-density-structure"]=200,["processing-unit"]=200,["iron-plate"]=200,["copper-plate"]=100}) do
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
rcon.print("orbital fixture t="..game.tick.." starter="..p.get_item_count("space-platform-starter-pack").." silo="..p.get_item_count("rocket-silo").." rocket_silo_tech="..tostring(f.technologies["rocket-silo"].researched))
