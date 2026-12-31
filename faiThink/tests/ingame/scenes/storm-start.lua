local p=game.get_player("ThinkStorm")
if not p or not p.character or p.physical_surface.name~="nauvis" then error("only at home spawn") end
local f=p.force
local function unlock(name)
 local t=f.technologies[name]
 if not t or t.researched then return end
 for k in pairs(t.prerequisites) do unlock(k) end
 t.researched=true
end
for _,name in ipairs({"planet-discovery-fulgora","automation-2","solar-energy","electric-energy-accumulators","electric-energy-distribution-1","fast-inserter","oil-processing","advanced-oil-processing","concrete","fluid-handling","electric-engine","advanced-material-processing-2","electric-mining-drill","battery","plastics"}) do unlock(name) end
local s=game.planets.fulgora.surface or game.planets.fulgora.create_surface()
s.request_to_generate_chunks({0,0},6)
s.force_generate_chunk_requests()
local start=s.find_non_colliding_position("character",{0,0},50,0.5)
if not start or not p.teleport(start,s) then error("spawn blocked") end
local supplies={["accumulator"]=200,["small-electric-pole"]=50,["medium-electric-pole"]=50,["steel-chest"]=50,["wooden-chest"]=40,["inserter"]=35,["fast-inserter"]=50,["assembling-machine-2"]=8,["chemical-plant"]=8,["offshore-pump"]=2,["pipe"]=200,["pipe-to-ground"]=50,["steel-plate"]=400,["electronic-circuit"]=400,["refined-concrete"]=200,["electric-mining-drill"]=8,["processing-unit"]=200,["iron-gear-wheel"]=180,["concrete"]=100,["copper-cable"]=240,["stone-brick"]=100,["copper-plate"]=100,["plastic-bar"]=100}
for name,n in pairs(supplies) do
 local got=p.insert{name=name,count=n}
 if got<n then rcon.print(name.." "..got.."/"..n) end
end
rcon.print("t="..game.tick.." surface="..p.physical_surface.name.." position="..p.position.x..","..p.position.y)
