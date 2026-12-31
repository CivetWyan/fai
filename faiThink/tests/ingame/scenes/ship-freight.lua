local p=game.get_player("ThinkShip")
local f=p.force
if p.physical_surface.name~="nauvis" or not storage.think_convoy or storage.think_freight or not f.platforms[2] or f.platforms[2].weight~=319600 then error("only after both test hulls are built") end
local bill={["steel-plate"]=1400,concrete=1100,["processing-unit"]=500,["electronic-circuit"]=400,pipe=300,["copper-cable"]=240,accumulator=200,["refined-concrete"]=200,["electric-engine-unit"]=200,["iron-gear-wheel"]=180,["stone-brick"]=100,["copper-plate"]=100,["plastic-bar"]=100,["rocket-fuel"]=100,["low-density-structure"]=100,["small-electric-pole"]=50,["medium-electric-pole"]=50,["steel-chest"]=50,["fast-inserter"]=50,["pipe-to-ground"]=50,["wooden-chest"]=40,inserter=35,["assembling-machine-2"]=8,["chemical-plant"]=8,["electric-mining-drill"]=8,["offshore-pump"]=2,["cargo-landing-pad"]=1}
local inv=p.get_main_inventory()
if inv.count_empty_stacks(false,false)<71 then error("need room for both manifests") end
storage.think_freight=game.tick
local count=0
for k,n in pairs(bill) do
 if inv.insert{name=k,count=n}~=n then error(k) end
 count=count+n
end
rcon.print("t="..game.tick.." T2 Fulgora cargo="..count.." free="..inv.count_empty_stacks(false,false))
