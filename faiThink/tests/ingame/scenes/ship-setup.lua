local p=game.get_player("ThinkShip")
local s,f=p.surface,p.force
local function unlock(name)
  local t=f.technologies[name]
  if not t or t.researched then return end
  for k in pairs(t.prerequisites) do unlock(k) end
  t.researched=true
end
for _,name in ipairs({"rocket-silo","fast-inserter","construction-robotics","planet-discovery-vulcanus","space-platform-thruster","electric-energy-accumulators","efficiency-module-2","lamp","solar-energy","logistics","circuit-network","advanced-material-processing-2","gun-turret","electric-energy-distribution-2","automation-2","repair-pack"}) do unlock(name) end
for name,n in pairs({["rocket-silo"]=1,["space-platform-starter-pack"]=1,["steel-chest"]=8,["fast-inserter"]=14,["small-electric-pole"]=48,["rocket-fuel"]=150,["low-density-structure"]=150,["processing-unit"]=150}) do
  if p.get_item_count(name)<n then p.insert{name=name,count=n-p.get_item_count(name)} end
end
if not s.find_entities_filtered{name="electric-energy-interface"}[1] then
  local q=s.find_non_colliding_position("electric-energy-interface",{25,-4},15,1)
  local src=s.create_entity{name="electric-energy-interface",position=q,force=f}
  src.power_production=5000000
  src.power_usage=0
  local a=s.find_non_colliding_position("substation",{q.x+2,q.y},5,1)
  s.create_entity{name="substation",position=a,force=f}
end
rcon.print("ship launch materials t="..game.tick.." starter="..p.get_item_count("space-platform-starter-pack").." platforms="..#f.platforms)
