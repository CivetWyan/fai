local p=game.get_player("ThinkTest")
local s=p.surface
local targets=s.find_entities_filtered{name="gun-turret",force=p.force}
if #targets<2 then rcon.print("not ready") return end
for _,e in pairs(targets) do
  if e.get_item_count("firearm-magazine")<5 then rcon.print("not supplied") return end
end
local spawned=0
for i=1,12 do
  local goal=targets[i%2+1]
  local spot=s.find_non_colliding_position("small-biter",{goal.position.x+20,goal.position.y+i-6},8,1)
  if spot then
    local u=s.create_entity{name="small-biter",position=spot,force="enemy"}
    if u then
      u.commandable.set_command{type=defines.command.attack,target=goal,distraction=defines.distraction.by_enemy}
      spawned=spawned+1
    end
  end
end
rcon.print("tick="..game.tick.." spawned="..spawned)
