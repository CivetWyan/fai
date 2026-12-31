local p=game.get_player("ThinkTest")
local s=p.surface
for _,u in pairs(s.find_entities_filtered{type="unit",force="enemy",position={0,0},radius=170}) do
  u.destroy()
end
if not p.character then rcon.print("respawning") return end
local q=s.find_non_colliding_position("character",{14,0},12,0.5)
if q then p.teleport(q) end
p.force.technologies["gun-turret"].researched=true
for name,n in pairs({["gun-turret"]=4,["firearm-magazine"]=90}) do
  if p.get_item_count(name)<n then p.insert{name=name,count=n-p.get_item_count(name)} end
end
rcon.print("defense fixture tick="..game.tick.." hp="..p.character.health)
