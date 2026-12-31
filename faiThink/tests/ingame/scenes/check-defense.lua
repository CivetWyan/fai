local p=game.get_player("ThinkTest")
local s=p.surface
local count=s.count_entities_filtered{type="unit",position={35,0},radius=40,force="enemy"}
rcon.print("tick="..game.tick.." nearby="..count.." player="..(p.character and p.character.health or 0))
for _,e in pairs(s.find_entities_filtered{name="gun-turret",force=p.force}) do
  rcon.print("unit="..e.unit_number.." hp="..e.health.." ammo="..e.get_item_count("firearm-magazine").." kills="..e.kills)
end
