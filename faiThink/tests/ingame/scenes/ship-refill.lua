local p=game.get_player("ThinkShip")
local s=game.surfaces.nauvis
local e=s.find_entity("steel-chest",{20.5,16.5})
if not storage.think_freight or storage.think_refilled or not e or e.force~=p.force or e.get_item_count("rocket-fuel")>110 then error("test fuel reserve still stocked") end
storage.think_refilled=game.tick
rcon.print("t="..game.tick.." fuel added="..e.insert{name="rocket-fuel",count=900})
