local p=game.get_player("ThinkShip")
local f=p.force
local pf=f.platforms[1]
if not pf or not pf.hub or pf.weight~=319600 or f.platforms[2] or p.physical_surface.name~="nauvis" or storage.think_convoy then error("use once after the first round trip") end
local crates={{14.5,"processing-unit",2000},{17.5,"low-density-structure",2000},{20.5,"rocket-fuel",900}}
for _,b in ipairs(crates) do
  local e=p.physical_surface.find_entity("steel-chest",{b[1],16.5})
  if not e or e.force~=f then error("missing silo input "..b[2]) end
  b.inv=e.get_inventory(defines.inventory.chest)
end
storage.think_convoy=game.tick
for _,b in ipairs(crates) do
  local n=b.inv.get_item_count(b[2])
  if n<b[3] then b.inv.insert{name=b[2],count=b[3]-n} end
  rcon.print(b[2].."="..b.inv.get_item_count(b[2]))
end
rcon.print("t="..game.tick.." starter pack="..p.insert{name="space-platform-starter-pack",count=1}.." extra boxes="..p.insert{name="steel-chest",count=6})
