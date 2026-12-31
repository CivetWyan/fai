local p=game.get_player("ThinkStorm")
local s=p.physical_surface
local x,y=-15.5,-17.5
local pos={x=x,y=y}
rcon.print("t="..game.tick.." "..s.name.." tile="..s.get_tile(pos).name.." distance="..p.build_distance)
for _,e in pairs(s.find_entities_filtered{area={{x-0.45,y-0.45},{x+0.45,y+0.45}}}) do
 rcon.print(e.name.." "..e.position.x..","..e.position.y)
end
for k,v in pairs(defines.build_check_type) do
 rcon.print(k.." "..tostring(s.can_place_entity{name="pipe",position=pos,force=p.force,build_check_type=v}))
end
