local p=game.get_player("ThinkTest")
for _,name in ipairs({"power-armor","personal-roboport-equipment","solar-panel-equipment","battery-equipment","solar-energy","electric-energy-accumulators","logistic-robotics"}) do
  p.force.technologies[name].researched=true
end
for name,n in pairs({["power-armor"]=1,["personal-roboport-equipment"]=1,["solar-panel-equipment"]=8,["battery-equipment"]=1,["construction-robot"]=25,["logistic-robot"]=10,["repair-pack"]=12,["roboport"]=1,["storage-chest"]=1,["passive-provider-chest"]=12,["solar-panel"]=10,["accumulator"]=8,["small-electric-pole"]=50}) do
  if p.get_item_count(name)<n then p.insert{name=name,count=n-p.get_item_count(name)} end
end
local slot=p.get_inventory(defines.inventory.character_armor)[1]
if slot.valid_for_read and slot.name=="power-armor" and #slot.grid.equipment==0 then
  local inv=p.get_main_inventory()
  for i=1,#inv do
    if not inv[i].valid_for_read then inv[i].swap_stack(slot) break end
  end
end
rcon.print("mobility fixture t="..game.tick.." armor="..p.get_main_inventory().get_item_count("power-armor").." solar="..p.get_item_count("solar-panel").." bots="..p.get_item_count("construction-robot"))
