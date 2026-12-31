local p=game.get_player("ThinkShip")
local q=p.force.platforms[1]
if p.physical_surface.name~="vulcanus" or not p.character or not q.paused or not q.space_location or q.space_location.name~="vulcanus" or q.weight~=319600 then error("requires the completed voyage trial") end
if storage.think_return_kit or p.get_item_count("metallurgic-science-pack")>0 then error("return supplies already present") end
storage.think_return_kit=game.tick
local kit={["steel-plate"]=1000,["concrete"]=1000,["pipe"]=100,["processing-unit"]=300,["electric-engine-unit"]=200,["rocket-fuel"]=100,["low-density-structure"]=100,["metallurgic-science-pack"]=100}
for name,n in pairs(kit) do
 local got=p.insert{name=name,count=n}
 if got<n then rcon.print(name.." "..got.."/"..n) end
end
rcon.print("return setup t="..game.tick.." location="..q.space_location.name.." packs="..p.get_item_count("metallurgic-science-pack"))
