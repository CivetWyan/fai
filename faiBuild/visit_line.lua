-- web.visit_script supplies the built surface s and output coordinates x, y.
if not s or not s.valid then
  rcon.print(helpers.table_to_json({error="找不到已建产线的地表。"}))
  return
end
local report={surface=s.name, target={x,y}, players={}}
local function near(a,b,d)
  return (a.x-b.x)^2+(a.y-b.y)^2<=d*d
end
local target={x=x,y=y}
local function stable(q)
  return s.count_entities_filtered{area={{q.x-0.3,q.y-0.3},{q.x+0.3,q.y+0.3}},
    type={'transport-belt','underground-belt','splitter','loader','loader-1x1'},limit=1}==0
end
local function landing(name)
  -- A walkable conveyor can carry a character away immediately.
  for _,r in ipairs({0,3,6,10,16,24}) do
    for _,d in ipairs({{0,-1},{1,0},{0,1},{-1,0},{1,1},{-1,1},{-1,-1},{1,-1}}) do
      local q=s.find_non_colliding_position(name,{x+r*d[1],y+r*d[2]},6,0.5)
      if q and stable(q) then return q end
      if r==0 then break end
    end
  end
end
local function visit(p)
  if s.platform then
    p.set_controller{type=defines.controllers.remote,surface=s,position=target}
    if p.controller_type==defines.controllers.remote and p.surface==s and near(p.position,target,1) then
      return 'view'
    end
    return 'failed','没有切换到平台视图'
  end
  if p.physical_vehicle then return 'failed','请先离开载具' end
  if p.controller_type==defines.controllers.remote then p.exit_remote_view() end
  if p.controller_type==defines.controllers.remote then return 'failed','无法退出远程视图' end
  if p.controller_type~=defines.controllers.character or not p.character then
    return 'failed','请先切回角色模式'
  end
  if p.physical_surface==s and near(p.physical_position,target,6) and stable(p.physical_position) then
    return 'already'
  end
  local q=landing(p.character.name)
  if not q then return 'failed','成品区附近没有可站立的空地' end
  if not p.teleport(q,s) then return 'failed','游戏拒绝了传送' end
  if p.physical_surface~=s or p.surface~=s or not near(p.physical_position,q,0.5) then
    return 'failed','角色没有到达指定位置'
  end
  return 'moved'
end
for _,p in pairs(game.connected_players) do
  local ok,status,reason=pcall(visit,p)
  if not ok then reason=tostring(status) status='failed' end
  local pos=status=='view' and p.position or p.physical_position
  local surface=status=='view' and p.surface or p.physical_surface
  report.players[#report.players+1]={name=p.name,status=status,reason=reason,surface=surface.name,x=pos.x,y=pos.y}
end
rcon.print(helpers.table_to_json(report))
