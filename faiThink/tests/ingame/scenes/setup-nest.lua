local p=game.get_player("ThinkTest")
local s=p.surface
local enemy=game.forces.enemy
local q=s.find_non_colliding_position("biter-spawner",{79,0},20,1)
if q and not s.find_entities_filtered{type="unit-spawner",position=q,radius=35}[1] then
  s.create_entity{name="biter-spawner",position=q,force=enemy}
end
local spawned=0
for i=1,3 do
  local spot=s.find_non_colliding_position("small-biter",{p.position.x+11,p.position.y+i},6,1)
  if spot then
    local u=s.create_entity{name="small-biter",position=spot,force=enemy}
    if u then
      u.commandable.set_command{type=defines.command.attack,target=p.character,distraction=defines.distraction.by_enemy}
      spawned=spawned+1
    end
  end
end
rcon.print("tick="..game.tick.." spawned="..spawned.." hp="..p.character.health)
