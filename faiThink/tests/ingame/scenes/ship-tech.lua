local f=game.get_player("ThinkShip").force
for _,name in ipairs({"lamp","solar-energy","logistics"}) do f.technologies[name].researched=true end
rcon.print("t="..game.tick.." lamp+solar+logistics")
