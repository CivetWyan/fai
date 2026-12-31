local f=game.get_player("ThinkShip").force
local pf=f.platforms[2] or f.platforms[1]
if not pf or not pf.hub or not pf.paused or pf.surface.count_entities_filtered{type="thruster"}>0 then error("supply an empty test hub only") end
local inv=pf.hub.get_inventory(defines.inventory.hub_main)
local supplies={["small-lamp"]=92,["gun-turret"]=26,["asteroid-collector"]=10,["fast-inserter"]=80,["arithmetic-combinator"]=12,["transport-belt"]=284,["constant-combinator"]=13,["electric-furnace"]=10,["solar-panel"]=14,["underground-belt"]=22,["accumulator"]=28,["pipe-to-ground"]=40,["pipe"]=67,["decider-combinator"]=1,["assembling-machine-2"]=2,["pump"]=1,["storage-tank"]=4,["chemical-plant"]=6,["thruster"]=4,["long-handed-inserter"]=4,["crusher"]=4,["space-platform-foundation"]=1298,["efficiency-module-2"]=50,["repair-pack"]=40,["firearm-magazine"]=600}
for name,n in pairs(supplies) do
  if inv.get_item_count(name)<n then inv.insert{name=name,count=n-inv.get_item_count(name)} end
  if inv.get_item_count(name)<n then rcon.print("shortage "..name.." "..inv.get_item_count(name)) end
end
rcon.print("t="..game.tick.." initial surface "..pf.name.." slots left="..inv.count_empty_stacks(false,false).." tiles="..pf.surface.count_tiles_filtered{name="space-platform-foundation"})
