local pf=game.get_player("ThinkShip").force.platforms[1]
local s=pf.surface
local statuses={}
for k,n in pairs(defines.entity_status) do statuses[n]=k end
rcon.print("t="..game.tick.." orbital="..(pf.space_location and pf.space_location.name or "-"))
for _,e in pairs(s.find_entities_filtered{type={"inserter","transport-belt","underground-belt","assembling-machine"}}) do
 local t=statuses[e.status] or "idle"
 local detail=""
 if e.type=="inserter" then
  detail=" from="..e.pickup_position.x..","..e.pickup_position.y.." to="..e.drop_position.x..","..e.drop_position.y.." held="..(e.held_stack.valid_for_read and e.held_stack.name or "-")
 elseif e.type=="assembling-machine" then
  detail=" "..e.get_recipe().name.." n="..e.products_finished
 else
  detail=" dir="..e.direction
  for j=1,2 do
   detail=detail.." ["
   for _,q in pairs(e.get_transport_line(j).get_contents()) do detail=detail..q.name.."*"..q.count end
   detail=detail.."]"
  end
 end
 if detail:find("iron%-ore") or (e.position.x>0 and e.position.y>=17 and e.position.y<24 and e.type=="inserter") then
  rcon.print(e.position.x..","..e.position.y.." "..e.name.." "..t..detail)
 end
end
