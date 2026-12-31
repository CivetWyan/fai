local p=game.get_player("ThinkEdge")
local s,f=p.surface,p.force
local function unlock(name)
  local t=f.technologies[name]
  if not t or t.researched then return end
  for k in pairs(t.prerequisites) do unlock(k) end
  t.researched=true
end
for _,name in ipairs({"planet-discovery-aquilo","nuclear-power","automation-3","advanced-asteroid-processing","speed-module-3","efficiency-module-3","productivity-module-3","bulk-inserter","quality-module","robotics","rocket-silo","fast-inserter","construction-robotics","planet-discovery-vulcanus","space-platform-thruster","electric-energy-accumulators","efficiency-module-2","lamp","solar-energy","logistics","circuit-network","advanced-material-processing-2","gun-turret","electric-energy-distribution-2","automation-2","repair-pack"}) do unlock(name) end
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

local allowed={}
for _,name in ipairs({"automation","logistic","chemical","military","production","utility","space"}) do allowed[name.."-science-pack"]=true end
local total=0
for pass=1,40 do
  local changed=0
  for name,t in pairs(f.technologies) do
    if t.enabled and not t.researched and not t.prototype.research_trigger and t.prototype.max_level<1000 then
      local ok=true
      for _,p in pairs(t.prerequisites) do if not p.researched then ok=false end end
      for _,r in pairs(t.research_unit_ingredients) do if not allowed[r.name] then ok=false end end
      if ok and #t.research_unit_ingredients>0 then
        t.researched=true
        changed=changed+1
      end
    end
  end
  total=total+changed
  if changed==0 then break end
end
rcon.print("t="..game.tick.." home tech granted="..total)
