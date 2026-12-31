local p=game.get_player("ThinkIce")
if not p or not p.character or p.physical_surface.name~="nauvis" then error("only at spawn") end
local f=p.force
local function unlock(name)
 local t=f.technologies[name]
 if not t or t.researched then return end
 for k in pairs(t.prerequisites) do unlock(k) end
 t.researched=true
end
for _,name in ipairs({"planet-discovery-aquilo","advanced-material-processing","automation-2","solar-energy","electric-energy-accumulators","electric-energy-distribution-2","fast-inserter","advanced-oil-processing","concrete","fluid-handling","electric-engine","rocketry","steel-processing","battery"}) do unlock(name) end
local s=game.planets.aquilo.surface or game.planets.aquilo.create_surface()
s.request_to_generate_chunks({0,0},6)
s.force_generate_chunk_requests()
local pos=s.find_non_colliding_position("character",{0,0},50,0.5)
if not pos or not p.teleport(pos,s) then error("spawn blocked") end
local supplies={["heat-pipe"]=200,["heating-tower"]=6,["heat-exchanger"]=2,["steam-turbine"]=2,["solar-panel"]=12,accumulator=10,["chemical-plant"]=8,["steel-furnace"]=2,["storage-tank"]=4,pumpjack=3,["offshore-pump"]=3,["pipe-to-ground"]=100,pipe=100,["fast-inserter"]=50,["steel-chest"]=40,["assembling-machine-2"]=4,["small-electric-pole"]=50,["medium-electric-pole"]=50,substation=10,["rocket-fuel"]=240,["solid-fuel"]=50,concrete=1200,["refined-concrete"]=120,superconductor=60,["processing-unit"]=60,["holmium-plate"]=50,ice=100}
for name,n in pairs(supplies) do
 local got=p.insert{name=name,count=n}
 if got<n then rcon.print(name.." "..got.."/"..n) end
end
rcon.print("t="..game.tick.." surface="..p.physical_surface.name.." position="..p.position.x..","..p.position.y)
