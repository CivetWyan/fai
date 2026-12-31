local p=game.get_player("ThinkIce")
local s=p.physical_surface
local states={}
for k,n in pairs(defines.entity_status) do states[n]=k end
rcon.print("t="..game.tick.." "..s.name.." "..p.position.x..","..p.position.y)
local nums={frozen=0}
for _,e in pairs(s.find_entities_filtered{force=p.force}) do
 nums[e.name]=(nums[e.name] or 0)+1
 if e.frozen then nums.frozen=nums.frozen+1 end
 if e.type=="assembling-machine" or e.type=="furnace" or e.type=="generator" or e.type=="reactor" or e.type=="boiler" or e.type=="mining-drill" then
  local recipe=(e.type=="assembling-machine" or e.type=="furnace") and e.get_recipe()
  local text=(recipe and recipe.name or e.name).." "..e.position.x..","..e.position.y.." "..(states[e.status] or "?")
  if recipe then text=text.." n="..e.products_finished end
  if e.temperature then text=text.." temp="..math.floor(e.temperature) end
  rcon.print(text.." "..helpers.table_to_json(e.get_fluid_contents()))
 elseif e.type=="container" then
  local inv=e.get_inventory(defines.inventory.chest)
  if inv and not inv.is_empty() then
   local items={}
   for _,r in pairs(inv.get_contents()) do items[r.name]=(items[r.name] or 0)+r.count end
   rcon.print("box #"..e.unit_number.." "..helpers.table_to_json(items))
  end
 end
end
for _,name in ipairs({"lithium-processing","cryogenic-plant","cryogenic-science-pack"}) do
 if p.force.technologies[name].researched then nums["tech:"..name]=1 end
end
for _,name in ipairs({"lithium","ice","ice-platform","concrete","rocket-fuel","lithium-plate","cryogenic-plant","cryogenic-science-pack"}) do
 local n=p.get_item_count(name)
 if n>0 then nums["inventory:"..name]=n end
end
rcon.print(helpers.table_to_json(nums))
