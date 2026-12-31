local f=game.get_player("ThinkShip").force
local states={}
for k,n in pairs(defines.entity_status) do states[n]=k end
local function at(pos) return math.floor(pos.x)..","..math.floor(pos.y) end
for _,pf in pairs(f.platforms) do
  if pf.hub then
    local g=pf.surface
    local smelted=0
    local function count(e,item)
      local total=0
      for k=1,e.get_max_transport_line_index() do
        for _,q in pairs(e.get_transport_line(k).get_contents()) do
          if q.name==item then total=total+q.count end
        end
      end
      return total
    end
    for _,e in pairs(g.find_entities_filtered{type={"furnace","inserter","splitter","assembling-machine"}}) do
      local x,y=e.position.x,e.position.y
      if e.type=="furnace" then
        smelted=smelted+e.get_output_inventory().get_item_count("iron-plate")
      elseif e.type=="splitter" and x>=0 then
        rcon.print("split "..at(e.position).." iron ore "..count(e,"iron-ore").." plates "..count(e,"iron-plate"))
      elseif e.type=="inserter" and e.drop_target and e.drop_target.type=="assembling-machine" then
        local r=e.drop_target.get_recipe()
        if r and r.name=="thruster-oxidizer" then
          local b=e.pickup_target
          local n=b and (b.type=="transport-belt" or b.type=="underground-belt") and count(b,"iron-ore") or 0
          rcon.print("intake "..at(e.position).." "..(states[e.status] or "?").." pickup "..at(e.pickup_position).." ore "..n)
        end
      elseif e.type=="assembling-machine" and e.get_recipe() and e.get_recipe().name=="thruster-oxidizer" then
        rcon.print("reaction "..at(e.position).." "..(states[e.status] or "?").." count "..e.products_finished)
      end
    end
    rcon.print("furnace output "..smelted.." t="..game.tick)
  end
end
