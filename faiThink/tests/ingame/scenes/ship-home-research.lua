local f=game.get_player("ThinkShip").force
local ship=f.platforms[1]
if not ship or not ship.paused or not ship.space_location or ship.space_location.name~="nauvis" or ship.weight~=319600 then error("expected the pre-departure checkpoint") end
local allowed={}
for _,name in ipairs({"automation","logistic","chemical","military","production","utility","space"}) do allowed[name.."-science-pack"]=true end
local total=0
for pass=1,40 do
  local changed=0
  for name,t in pairs(f.technologies) do
    if t.enabled and not t.researched and not t.prototype.research_trigger and t.prototype.max_level<1000 then
      local ok=true
      for _,p in pairs(t.prerequisites) do if not p.researched then ok=false end end
      for _,r in pairs(t.research_unit_ingredients) do if not allowed[r.name] then ok=false end end
      if ok and #t.research_unit_ingredients>0 then
        t.researched=true
        changed=changed+1
      end
    end
  end
  total=total+changed
  if changed==0 then break end
end
rcon.print("t="..game.tick.." technologies granted="..total.." weight="..ship.weight)
