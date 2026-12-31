local p=game.get_player("ThinkTest")
local s=p.surface
local near=s.count_entities_filtered{type="unit",position=p.position,radius=20,force="enemy"}
local nests=s.count_entities_filtered{type="unit-spawner",position={0,0},radius=105,force="enemy"}
rcon.print("tick="..game.tick.." hp="..(p.character and p.character.health or 0).." nearby="..near.." nests="..nests.." pos="..p.position.x..","..p.position.y)
