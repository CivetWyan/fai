local p=game.get_player("ThinkSpace")
for name,n in pairs({["rail"]=60,["train-stop"]=2,["locomotive"]=2,["cargo-wagon"]=1,["coal"]=100,["small-electric-pole"]=40,["electric-mining-drill"]=1,["inserter"]=8,["fast-inserter"]=8,["wooden-chest"]=6,["steel-chest"]=2}) do
  if p.get_item_count(name)<n then p.insert{name=name,count=n-p.get_item_count(name)} end
end
rcon.print("rail fixture t="..game.tick.." rails="..p.get_item_count("rail").." wagons="..p.get_item_count("cargo-wagon"))
