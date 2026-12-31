local f=game.get_player("ThinkShip").force
local statuses={}
for k,n in pairs(defines.entity_status) do statuses[n]=k end
for i,pf in pairs(f.platforms) do
  if pf.hub then
    local g=pf.surface
    local totals={}
    local function count(name) totals[name]=(totals[name] or 0)+1 end
    local parts={}
    local function add(name,n) parts[name]=(parts[name] or 0)+n end
    for _,e in pairs(g.find_entities_filtered{type={"transport-belt","underground-belt","splitter","asteroid-collector","assembling-machine","furnace","ammo-turret","pump","thruster","storage-tank","inserter"}}) do
      local r=(e.type=="furnace" or e.type=="assembling-machine") and e.get_recipe()
      local status=statuses[e.status] or "idle"
      if r then
        local fluids=""
        for k,n in pairs(e.get_fluid_contents()) do fluids=fluids.." "..k.."="..math.floor(n) end
        rcon.print(r.name.." "..e.position.x..","..e.position.y.." "..status.." produced="..e.products_finished..fluids)
      elseif e.type=="ammo-turret" then add("loaded",e.get_inventory(defines.inventory.turret_ammo).get_item_count("firearm-magazine"))
      elseif e.type=="transport-belt" or e.type=="underground-belt" or e.type=="splitter" then
        for j=1,e.get_max_transport_line_index() do
          for _,q in pairs(e.get_transport_line(j).get_contents()) do add(q.name,q.count) end
        end
      elseif e.type~="inserter" then count(e.name.." "..status) end
    end
    rcon.print(helpers.table_to_json(totals).." belt "..helpers.table_to_json(parts).." t="..game.tick)
  end
end
