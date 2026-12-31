local p=game.get_player("ThinkPlanet")
if not p or not p.character or p.physical_surface.name~="nauvis" then error("only from an unmodified Nauvis spawn") end
local f=p.force
local function unlock(name)
  local t=f.technologies[name]
  if not t or t.researched then return end
  for k in pairs(t.prerequisites) do unlock(k) end
  t.researched=true
end
for _,name in ipairs({"planet-discovery-vulcanus","automation-2","solar-energy","electric-energy-accumulators","electric-energy-distribution-1","fast-inserter","oil-processing","advanced-oil-processing","nuclear-power","concrete","lubricant","fluid-handling","electric-engine","advanced-material-processing-2"}) do unlock(name) end
local s=game.planets.vulcanus.surface or game.planets.vulcanus.create_surface()
s.request_to_generate_chunks({0,0},6)
s.force_generate_chunk_requests()
local start=s.find_non_colliding_position("character",{0,0},50,0.5)
if not start or not p.teleport(start,s) then error("spawn blocked") end
local supplies={["solar-panel"]=24,["accumulator"]=20,["small-electric-pole"]=50,["medium-electric-pole"]=50,["steel-chest"]=40,["wooden-chest"]=40,["inserter"]=40,["fast-inserter"]=50,["transport-belt"]=100,["assembling-machine-2"]=20,["chemical-plant"]=12,["pumpjack"]=4,["offshore-pump"]=6,["steam-turbine"]=8,["steam-engine"]=8,["pipe"]=300,["pipe-to-ground"]=50,["storage-tank"]=6,["lubricant-barrel"]=12,["steel-plate"]=300,["iron-plate"]=300,["electronic-circuit"]=200,["refined-concrete"]=120,["electric-mining-drill"]=10,["electric-engine-unit"]=30,["advanced-circuit"]=40,["coal"]=100,["repair-pack"]=20}
for name,n in pairs(supplies) do
  local got=p.insert{name=name,count=n}
  if got<n then rcon.print(name.." "..got.."/"..n) end
end
rcon.print("Vulcanus start t="..game.tick.." surface="..p.physical_surface.name.." calcite="..tostring(f.technologies["calcite-processing"].researched).." tungsten="..tostring(f.technologies["tungsten-carbide"].researched))
