local p=game.get_player("ThinkGarden")
local s=p.physical_surface
local name="medium-stomper-shell"
if s.name~="gleba" or storage.think_shells or s.count_entities_filtered{type="agricultural-tower",force=p.force}<2 then error("set up once, after both towers produce") end
local made=0
for i=1,4 do
 local pos=s.find_non_colliding_position(name,p.position,28,1)
 if not pos then break end
 local e=s.create_entity{name=name,position=pos,force="neutral",raise_built=false}
 if e then made=made+1 end
end
if made>0 then storage.think_shells=game.tick end
rcon.print("t="..game.tick.." T2 shell fixture="..made)
for _,v in ipairs(prototypes.entity[name].mineable_properties.products) do
 rcon.print(v.name.." "..(v.amount or v.amount_min or 0)..".."..(v.amount or v.amount_max or 0).." p="..(v.probability or 1))
end
