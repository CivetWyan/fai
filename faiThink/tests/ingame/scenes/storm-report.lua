local p=game.get_player("ThinkStorm")
local s=p.physical_surface
local states={}
for k,n in pairs(defines.entity_status) do states[n]=k end
rcon.print("t="..game.tick.." "..s.name.." "..p.position.x..","..p.position.y)
local nums={}
for _,e in pairs(s.find_entities_filtered{force=p.force}) do
 nums[e.name]=(nums[e.name] or 0)+1
 if e.type=="assembling-machine" or e.type=="furnace" or e.type=="mining-drill" then
  local recipe=e.type~="mining-drill" and e.get_recipe()
  local text=(recipe and recipe.name or e.name).." "..e.position.x..","..e.position.y.." "..(states[e.status] or "?")
  if recipe then text=text.." n="..e.products_finished.." "..helpers.table_to_json(e.get_fluid_contents()) end
  rcon.print(text)
 elseif e.type=="container" then
  local inv=e.get_inventory(defines.inventory.chest)
  if inv and not inv.is_empty() then
   local items={}
   for _,r in pairs(inv.get_contents()) do items[r.name]=r.count end
   rcon.print("box #"..e.unit_number.." "..helpers.table_to_json(items))
  end
 end
end
for _,name in ipairs({"recycling","holmium-processing","electromagnetic-plant","electromagnetic-science-pack"}) do
 if p.force.technologies[name].researched then nums["tech:"..name]=1 end
end
rcon.print(helpers.table_to_json(nums))
