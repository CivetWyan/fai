local f=game.get_player("ThinkEdge").force
local v=f.platforms[1]
local phase="hull"
if not v or not v.hub or not v.paused or not v.space_location or v.space_location.name~="nauvis"
or v.surface.count_entities_filtered{name="cargo-bay"}~=8 or v.surface.count_entities_filtered{type="thruster"}>0
or storage["think_"..phase] then error("wrong stage for cold trial supplies") end
local inv=v.hub.get_inventory(defines.inventory.hub_main)
local kit={["arithmetic-combinator"]=11,["assembling-machine-3"]=10,["asteroid-collector"]=10,["bulk-inserter"]=11,["cargo-bay"]=152,["chemical-plant"]=14,["constant-combinator"]=14,["crusher"]=12,["decider-combinator"]=2,["efficiency-module"]=54,["fast-inserter"]=164,["foundry"]=4,["gun-turret"]=89,["heat-exchanger"]=16,["heat-pipe"]=86,["ice"]=250,["long-handed-inserter"]=24,["nuclear-reactor"]=2,["pipe"]=380,["pipe-to-ground"]=36,["pump"]=2,["repair-pack"]=80,["rocket-turret"]=24,["small-lamp"]=331,["solar-panel"]=48,["space-platform-foundation"]=6740,["speed-module-3"]=66,["stack-inserter"]=16,["steam-turbine"]=28,["stone-wall"]=110,["storage-tank"]=54,["thruster"]=10,["turbo-transport-belt"]=368,["turbo-underground-belt"]=82,["uranium-fuel-cell"]=50}
local missing=0
for name,n in pairs(kit) do
 local need=n-inv.get_item_count(name)
 if need>0 then inv.insert{name=name,count=need} end
 if inv.get_item_count(name)<n then missing=missing+1 rcon.print("shortage "..name.." "..inv.get_item_count(name)) end
end
if missing==0 then storage["think_"..phase]=game.tick end
rcon.print("t="..game.tick.." "..phase.." complete="..tostring(missing==0).." slots="..inv.count_empty_stacks(false,false))
