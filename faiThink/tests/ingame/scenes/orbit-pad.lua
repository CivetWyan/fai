local p=game.get_player("ThinkSpace")
local f=p.force
if not f.technologies["space-science-pack"].researched then error("collector first") end
for name,n in pairs({["cargo-landing-pad"]=1,["small-electric-pole"]=15,["lab"]=1,["inserter"]=3,["wooden-chest"]=2,["automation-science-pack"]=50,["logistic-science-pack"]=50,["chemical-science-pack"]=50}) do
  if p.get_item_count(name)<n then p.insert{name=name,count=n-p.get_item_count(name)} end
  if p.get_item_count(name)<n then rcon.print("shortage "..name) end
end
rcon.print("pad materials t="..game.tick.." ground white="..p.get_item_count("space-science-pack"))
