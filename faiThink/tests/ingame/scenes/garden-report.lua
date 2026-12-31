local p=game.get_player("ThinkGarden")
local s=p.physical_surface
local states={}
for k,n in pairs(defines.entity_status) do states[n]=k end
rcon.print("t="..game.tick.." "..s.name.." "..p.position.x..","..p.position.y)
local nums={}
for _,e in pairs(s.find_entities_filtered{force=p.force}) do
 nums[e.name]=(nums[e.name] or 0)+1
 if e.type=="assembling-machine" or e.type=="agricultural-tower" then
  local recipe=e.type=="assembling-machine" and e.get_recipe()
  local text=(recipe and recipe.name or e.name).." "..e.position.x..","..e.position.y.." "..(states[e.status] or "?")
  if recipe then text=text.." n="..e.products_finished.." "..helpers.table_to_json(e.get_fluid_contents()) end
  if e.type=="agricultural-tower" then
   for _,k in ipairs({"yumako","jellynut","yumako-seed","jellynut-seed","spoilage"}) do
    local n=e.get_item_count(k)
    if n>0 then text=text.." "..k.."="..n end
   end
  end
  rcon.print(text)
 elseif e.type=="container" then
  local inv=e.get_inventory(defines.inventory.chest)
  if inv and not inv.is_empty() then
   local items={}
   for _,r in pairs(inv.get_contents()) do items[r.name]=(items[r.name] or 0)+r.count end
   rcon.print("box #"..e.unit_number.." "..helpers.table_to_json(items))
  end
 end
end
for _,name in ipairs({"agriculture","yumako","jellynut","heating-tower","biochamber","bioflux","artificial-soil","agricultural-science-pack"}) do
 if p.force.technologies[name].researched then nums["tech:"..name]=1 end
end
for _,name in ipairs({"spoilage","yumako","jellynut","pentapod-egg","nutrients","biochamber","bioflux","agricultural-science-pack"}) do
 local n=p.get_item_count(name)
 if n>0 then nums["inventory:"..name]=n end
end
nums.shells=s.count_entities_filtered{name={"small-stomper-shell","medium-stomper-shell","big-stomper-shell"}}
rcon.print(helpers.table_to_json(nums))
