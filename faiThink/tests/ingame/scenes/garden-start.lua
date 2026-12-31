local p=game.get_player("ThinkGarden")
if not p or not p.character or p.physical_surface.name~="nauvis" then error("only at home spawn") end
local f=p.force
local function unlock(name)
 local t=f.technologies[name]
 if not t or t.researched then return end
 for k in pairs(t.prerequisites) do unlock(k) end
 t.researched=true
end
for _,name in ipairs({"planet-discovery-gleba","automation-2","solar-energy","electric-energy-accumulators","electric-energy-distribution-1","fast-inserter","oil-processing","advanced-oil-processing","landfill","concrete","fluid-handling","electric-engine","advanced-material-processing-2","electric-mining-drill","battery","plastics"}) do unlock(name) end
local s=game.planets.gleba.surface or game.planets.gleba.create_surface()
s.request_to_generate_chunks({0,0},6)
s.force_generate_chunk_requests()
local start=s.find_non_colliding_position("character",{0,0},50,0.5)
if not start or not p.teleport(start,s) then error("spawn blocked") end
local supplies={["solar-panel"]=100,["accumulator"]=100,["small-electric-pole"]=100,["medium-electric-pole"]=50,["steel-chest"]=50,["wooden-chest"]=50,["inserter"]=50,["fast-inserter"]=100,["assembling-machine-2"]=6,["offshore-pump"]=4,["pipe"]=100,["pipe-to-ground"]=50,["iron-plate"]=400,["steel-plate"]=200,["electronic-circuit"]=400,["landfill"]=100,["transport-belt"]=200,["underground-belt"]=40,["iron-gear-wheel"]=100,["copper-plate"]=100,["copper-cable"]=100,["concrete"]=100}
for name,n in pairs(supplies) do
 local got=p.insert{name=name,count=n}
 if got<n then rcon.print(name.." "..got.."/"..n) end
end
rcon.print("t="..game.tick.." surface="..p.physical_surface.name.." position="..p.position.x..","..p.position.y)
