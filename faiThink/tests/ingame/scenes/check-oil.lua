local p=game.get_player("ThinkTest")
rcon.print("tick="..game.tick.." oil-processing="..tostring(p.force.technologies["oil-processing"].researched))
for _,e in pairs(p.surface.find_entities_filtered{force=p.force,type={"mining-drill","furnace","assembling-machine","offshore-pump"}}) do
  local r
  if e.type=="furnace" or e.type=="assembling-machine" then r=e.get_recipe() end
  if (e.type=="mining-drill" or e.type=="offshore-pump" or (r and (r.name=="steel-plate" or r.name=="stone-brick" or r.name=="engine-unit" or r.name=="basic-oil-processing" or r.name=="sulfur" or r.name=="plastic-bar" or r.name=="advanced-circuit" or r.name=="chemical-science-pack" or r.name=="advanced-oil-processing" or r.name=="lubricant" or r.name=="battery" or r.name=="sulfuric-acid" or r.name=="electric-engine-unit" or r.name=="processing-unit" or r.name=="concrete" or r.name=="rocket-fuel" or string.find(r.name,"solid%-fuel")))) then
    local fluids=""
    for name,n in pairs(e.get_fluid_contents()) do fluids=fluids.." "..name.."="..math.floor(n) end
    local count=r and e.products_finished or "-"
    rcon.print(e.name.." "..e.unit_number.." "..(r and r.name or "-").." finished="..count.." status="..tostring(e.status)..fluids)
  end
end
