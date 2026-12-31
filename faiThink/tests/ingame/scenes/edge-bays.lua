local f=game.get_player("ThinkEdge").force
local v=f.platforms[1]
local phase="bays"
if not v or not v.hub or not v.paused or not v.space_location or v.space_location.name~="nauvis"
or v.surface.count_entities_filtered{name="cargo-bay"}~=0 or v.surface.count_entities_filtered{type="thruster"}>0
or storage["think_"..phase] then error("wrong stage for cold trial supplies") end
local inv=v.hub.get_inventory(defines.inventory.hub_main)
local kit={["cargo-bay"]=8,["space-platform-foundation"]=140}
local missing=0
for name,n in pairs(kit) do
 local need=n-inv.get_item_count(name)
 if need>0 then inv.insert{name=name,count=need} end
 if inv.get_item_count(name)<n then missing=missing+1 rcon.print("shortage "..name.." "..inv.get_item_count(name)) end
end
if missing==0 then storage["think_"..phase]=game.tick end
rcon.print("t="..game.tick.." "..phase.." complete="..tostring(missing==0).." slots="..inv.count_empty_stacks(false,false))
