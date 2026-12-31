local p=game.get_player("ThinkSpace")
for name,n in pairs({["space-platform-foundation"]=10,["asteroid-collector"]=1,["rocket-fuel"]=150,["low-density-structure"]=150,["processing-unit"]=150}) do
  if p.get_item_count(name)<n then p.insert{name=name,count=n-p.get_item_count(name)} end
end
rcon.print("ground fixture t="..game.tick.." collector="..p.get_item_count("asteroid-collector").." on ground, white unlocked="..tostring(p.force.technologies["space-science-pack"].researched))
