local p=game.get_player("ThinkShip")
local ship=p.force.platforms[1]
local pad=game.surfaces.nauvis.find_entities_filtered{type="cargo-landing-pad",force=p.force}[1]
if not (pad and pad.unit_number==5963 and p.physical_surface.name=="nauvis" and ship and ship.paused and ship.hub and ship.weight==319600 and ship.space_location and ship.space_location.name=="nauvis" and game.tick>416785) then error("expected a returned test ship and a completed parcel run") end
local inv=ship.hub.get_inventory(defines.inventory.hub_main)
local kit={["cargo-landing-pad"]=1,["solar-panel"]=20,["accumulator"]=16,["small-electric-pole"]=50,["medium-electric-pole"]=50,["steel-chest"]=40,["wooden-chest"]=48,["inserter"]=20,["fast-inserter"]=40,["assembling-machine-2"]=6,["chemical-plant"]=4,["pumpjack"]=2,["offshore-pump"]=2,["steam-turbine"]=4,["pipe"]=160,["pipe-to-ground"]=50,["lubricant-barrel"]=3,["steel-plate"]=200,["electronic-circuit"]=160,["refined-concrete"]=80,["electric-mining-drill"]=4,["electric-engine-unit"]=20,["advanced-circuit"]=20,["coal"]=100}
if inv.count_empty_stacks(false,false)<27 then error("missing hub space") end
for k,n in pairs(kit) do if inv.get_item_count(k)>0 then error("a previous delivery is already present") end end
for k,n in pairs(kit) do if inv.insert{name=k,count=n}~=n then error("cargo did not fit") end end
for _,k in ipairs({"processing-unit","rocket-fuel","low-density-structure"}) do
 if p.insert{name=k,count=50}~=50 then error("no room") end
end
rcon.print("t="..game.tick.." spare slots="..inv.count_empty_stacks(false,false).." weight="..ship.weight)
