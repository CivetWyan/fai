local p=game.get_player("ThinkSpace")
local f=p.force
if not f.technologies["space-science-pack"].researched then error("collector first") end
local pf=f.platforms[1]
local inv=pf.hub.get_inventory(defines.inventory.hub_main)
for name,n in pairs({["space-platform-foundation"]=1550,["asteroid-collector"]=5,["solar-panel"]=80,["medium-electric-pole"]=40,["small-electric-pole"]=12,["assembling-machine-2"]=1,["electric-furnace"]=1,["crusher"]=3,["fast-inserter"]=22,["fast-transport-belt"]=70}) do
  if inv.get_item_count(name)<n then inv.insert{name=name,count=n-inv.get_item_count(name)} end
  if inv.get_item_count(name)<n then rcon.print("shortage "..name.." "..inv.get_item_count(name)) end
end
rcon.print("platform fixture t="..game.tick.." white="..inv.get_item_count("space-science-pack").." tiles="..inv.get_item_count("space-platform-foundation"))
