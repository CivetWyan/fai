local p=game.get_player("ThinkPlanet")
local s=p.physical_surface
local f=p.force
local states={}
for k,n in pairs(defines.entity_status) do states[n]=k end
local stats={}
local red=0
rcon.print("t="..game.tick.." "..s.name.." "..math.floor(p.physical_position.x)..","..math.floor(p.physical_position.y))
for _,e in pairs(s.find_entities_filtered{force=f}) do
  if e.type~="character" then
    if s.name=="vulcanus" then
      local box=e.bounding_box
      for x=math.floor(box.left_top.x/32),math.floor(box.right_bottom.x/32) do
        for y=math.floor(box.left_top.y/32),math.floor(box.right_bottom.y/32) do
          local territory=s.get_territory_for_chunk({x,y})
          if territory and territory.valid and (territory.visibility_condition=="always" or #territory.get_segmented_units()>0) then red=red+1 end
        end
      end
    end
    stats[e.name]=(stats[e.name] or 0)+1
    if e.type=="assembling-machine" or e.type=="mining-drill" or e.type=="furnace" or e.type=="generator" then
      local r=(e.type=="assembling-machine" or e.type=="furnace") and e.get_recipe()
      local fluids=""
      for k,n in pairs(e.get_fluid_contents()) do fluids=fluids.." "..k.."="..math.floor(n) end
      rcon.print((r and r.name or e.name).." "..e.position.x..","..e.position.y.." "..(states[e.status] or "idle").." produced="..tostring(r and e.products_finished or "-")..fluids)
    elseif e.type=="container" then
      local inv=e.get_inventory(defines.inventory.chest)
      if not inv.is_empty() then
        local list={}
        for _,it in pairs(inv.get_contents()) do list[it.name]=it.count end
        rcon.print("box #"..e.unit_number.." "..helpers.table_to_json(list))
      end
    end
  end
end
for _,k in ipairs({"calcite-processing","tungsten-carbide","foundry","big-mining-drill","tungsten-steel","metallurgic-science-pack","recycling","holmium-processing","electromagnetic-plant","electromagnetic-science-pack","agriculture","yumako","jellynut","biochamber","bioflux","agricultural-science-pack","lithium-processing","cryogenic-plant","cryogenic-science-pack"}) do
  if f.technologies[k] and f.technologies[k].researched then stats["tech:"..k]=1 end
end
rcon.print("protected overlaps="..red.." "..helpers.table_to_json(stats))
