
-- ===================================================================================
-- HP perception export (appended to control.lua of the LOCAL MIRROR copy only).
-- Pure reads: never writes `storage`, never changes game state, never calls RNG.
-- Output: one line per export on stdout: "HPJ <json>" (print() is local-only I/O).
-- Visibility rules (what a human player can know):
--   * live detail only in chunks the force currently sees (LuaForce.is_chunk_visible:
--     the character's own vision + radar live coverage), limited to the view rect
--     around the player (screen-sized) for full detail;
--   * radar-covered chunks: map-view level summary (entity counts, enemies, resources);
--   * everything else (charted but not visible) is NOT read here: the daemon keeps its
--     own "last seen" memory from earlier exports; uncharted chunks are never read.
-- Placeholders substituted by hpd.py: __HP_NAME__, __HP_VW__, __HP_VH__
-- ===================================================================================
do
local HP_NAME = "__HP_NAME__"
local VW, VH = __HP_VW__, __HP_VH__          -- half width/height of the live view (tiles)
local handler = require("event_handler")
local json = helpers.table_to_json

local function out(kind, t)
  t.k = kind
  t.t = game.tick
  print("HPJ " .. json(t))
end

local VEHICLE_TYPES = {car = true, ["spider-vehicle"] = true, locomotive = true, ["cargo-wagon"] = true,
                       ["fluid-wagon"] = true, ["artillery-wagon"] = true}
local function rev(t) local r = {} for k, v in pairs(t) do r[v] = k end return r end
local STATUS = rev(defines.entity_status)
local CONTROLLER = rev(defines.controllers)
local GUITYPE = rev(defines.gui_type)
local SILO = rev(defines.rocket_silo_status)
local PSTATE = rev(defines.space_platform_state)
local TSTATE = rev(defines.train_state)
local ALERT = rev(defines.alert_type)
local WIRECON = rev(defines.wire_connector_id)
local SIGSTATE = rev(defines.signal_state)
local CHAINSTATE = rev(defines.chain_signal_state)
local RAIL_TYPES = {["straight-rail"] = true, ["curved-rail-a"] = true, ["curved-rail-b"] = true,
  ["half-diagonal-rail"] = true, ["legacy-straight-rail"] = true, ["legacy-curved-rail"] = true,
  ["elevated-straight-rail"] = true, ["elevated-curved-rail-a"] = true, ["elevated-curved-rail-b"] = true,
  ["elevated-half-diagonal-rail"] = true, ["rail-ramp"] = true}
local BELT_TYPES = {["transport-belt"] = true, ["underground-belt"] = true, splitter = true, loader = true,
  ["loader-1x1"] = true, ["lane-splitter"] = true, ["linked-belt"] = true}
local ROLLING = {locomotive = true, ["cargo-wagon"] = true, ["fluid-wagon"] = true, ["artillery-wagon"] = true}
local COMPASS = {"N", "NNE", "NE", "ENE", "E", "ESE", "SE", "SSE", "S", "SSW", "SW", "WSW", "W", "WNW", "NW", "NNW"}
local CMPSTATE = defines.cargo_destination and rev(defines.cargo_destination) or {}
local function r2(v) return math.floor(v * 100 + 0.5) / 100 end
local FLUID_TILES, FLUID_CHAR, FLUID_NAMES = nil, nil, nil   -- fluid tile names / grid chars (built on first view export)
local function pos(p) return {r2(p.x), r2(p.y)} end

local solid_cache = {}       -- prototype name -> collides with the character (local cache only)
local char_layers = nil
local function is_solid(e)
  local n = e.name
  local s = solid_cache[n]
  if s == nil then
    -- collides when the entity's collision mask shares a layer with the character's mask
    -- (e.g. offshore pump: object/train/is_object, no "player" layer, but still blocks walking)
    if char_layers == nil then
      local cp = prototypes.entity["character"]
      char_layers = (cp and cp.collision_mask and cp.collision_mask.layers) or {player = true}
    end
    local m = e.prototype.collision_mask
    s = false
    if m and m.layers then
      for l, _ in pairs(m.layers) do
        if char_layers[l] then s = true; break end
      end
    end
    solid_cache[n] = s
  end
  return s
end

local function contents(inv, limit)
  if not (inv and inv.valid) then return nil end
  local r = {}
  local c = inv.get_contents()
  for i, it in ipairs(c) do
    if limit and i > limit then r[#r + 1] = {"...", #c - limit}; break end
    if it.quality and it.quality ~= "normal" then
      r[#r + 1] = {it.name, it.count, it.quality}
    else
      r[#r + 1] = {it.name, it.count}
    end
  end
  return r
end

local function slots(inv)
  -- slot-level view (needed by slot-indexed actions); only non-empty slots
  if not (inv and inv.valid) then return nil end
  local r = {}
  local spoil = nil
  local labels = nil
  for i = 1, #inv do
    local s = inv[i]
    if s.valid_for_read then
      local q = s.quality and s.quality.name or "normal"
      local row = {i, s.name, s.count}
      if q ~= "normal" then row[4] = q end
      r[#r + 1] = row
      -- blueprints / books / planners: the name a human sees when hovering the slot
      if s.is_blueprint or s.is_blueprint_book or s.is_deconstruction_item or s.is_upgrade_item then
        pcall(function() if s.label and s.label ~= "" then labels = labels or {}; labels[tostring(i)] = s.label end end)
      end
      -- spoil timers (Space Age): {slot, percent spoiled 0..1, ticks until spoiled}
      local okp, sp = pcall(function() return s.spoil_percent end)
      if okp and sp and sp > 0 then
        local okt, st = pcall(function() return s.spoil_tick end)
        spoil = spoil or {}
        spoil[#spoil + 1] = {i, r2(sp), (okt and st and st > 0) and (st - game.tick) or nil}
      end
    end
  end
  return {size = #inv, free = inv.count_empty_stacks(), slots = r, spoil = spoil, labels = labels}
end

local function stack(s)
  if not (s and s.valid and s.valid_for_read) then return nil end
  local q = s.quality and s.quality.name or "normal"
  local t = {name = s.name, count = s.count}
  if q ~= "normal" then t.quality = q end
  if s.type == "blueprint" or s.type == "blueprint-book" or s.type == "deconstruction-item"
     or s.type == "upgrade-item" or s.type == "copy-paste-tool" or s.type == "selection-tool" then
    t.type = s.type
    -- the name a human sees when hovering the item
    pcall(function() if s.label and s.label ~= "" then t.label = s.label end end)
  end
  return t
end

local inv_names = nil
local function inventory_names()
  if inv_names then return inv_names end
  inv_names = {}
  for k, v in pairs(defines.inventory) do
    inv_names[v] = inv_names[v] or k        -- several names share an index; any is fine
  end
  return inv_names
end


-- ------------------------------------------------------------------ Space Age / mid-game helpers (read only)
local function sig(x)
  -- SignalID -> compact table
  if not x then return nil end
  local n = x.name
  if type(n) ~= "string" and n and n.name then n = n.name end
  local q = x.quality
  if q and type(q) ~= "string" then q = q.name end
  return {x.type or "item", n, (q and q ~= "normal") and q or nil}
end

-- connector ids 0/1 mean input red/green on combinators but plain red/green on everything else
local IO_COMB = {["arithmetic-combinator"] = true, ["decider-combinator"] = true, ["selector-combinator"] = true}
local function con_name(ent, cid)
  if IO_COMB[ent.type] then
    return ({[defines.wire_connector_id.combinator_input_red] = "input_red",
             [defines.wire_connector_id.combinator_input_green] = "input_green",
             [defines.wire_connector_id.combinator_output_red] = "output_red",
             [defines.wire_connector_id.combinator_output_green] = "output_green"})[cid] or WIRECON[cid]
  end
  return ({[defines.wire_connector_id.circuit_red] = "red", [defines.wire_connector_id.circuit_green] = "green"})[cid]
         or WIRECON[cid]
end
local function sigtxt(x)   -- "iron-plate", "signal-red", "fluid:water", "item:iron-plate@rare" style
  local v = sig(x)
  if not v then return nil end
  local t = v[2] or "?"
  if v[1] == "fluid" then t = "fluid:" .. t end
  if v[3] then t = t .. "@" .. v[3] end
  return t
end

local function cond(c)
  if not c then return nil end
  return {first = sig(c.first_signal), cmp = c.comparator, second = sig(c.second_signal), constant = c.constant}
end

local function surface_kind(s)
  if not (s and s.valid) then return nil end
  if s.platform then return "platform" end
  if s.planet then return "planet" end
  return "other"
end

local function req_point(e)
  -- the requester-side LuaLogisticPoint of an entity (holds trash_not_requested / enabled)
  local ok, pts = pcall(e.get_logistic_point)
  if not ok or not pts then return nil end
  if pts.object_name == "LuaLogisticPoint" then pts = {pts} end
  for _, pt in pairs(pts) do
    if pt.valid and (pt.mode == defines.logistic_mode.requester or pt.mode == defines.logistic_mode.buffer) then return pt end
  end
  return nil
end

local function sections(ls, max_filters, show_import)
  -- LuaLogisticSections -> {trash_not_requested?, sections = [{index, group, active, manual, multiplier,
  --   filters = [{slot, name, type?, quality?, comparator?, min, max?, min_delivery?, import_from?}]}]}
  -- `slot` is the 1-based slot in the GUI grid (empty slots are skipped but keep their numbers).
  if not ls then return nil end
  local r, clipped = {}, false
  for _, sec in pairs(ls.sections) do
    if #r >= 12 then clipped = true; break end
    local f = {}
    local n = sec.filters_count or #(sec.filters or {})
    for i = 1, n do
      if #f >= (max_filters or 60) then clipped = true; break end
      local ok, flt = pcall(sec.get_slot, i)
      if not ok then flt = (sec.filters or {})[i] end
      local v = flt and flt.value
      if v and v.name then
        local nm = v.name
        if type(nm) ~= "string" and nm.name then nm = nm.name end
        local row = {slot = i, name = nm, min = flt.min}
        if v.type and v.type ~= "item" then row.type = v.type end
        local q = v.quality
        if q then q = type(q) == "string" and q or q.name end
        if q and q ~= "normal" then row.quality = q end
        if not q then row.quality = "any" end
        if v.comparator and v.comparator ~= "=" then row.comparator = v.comparator end
        if flt.max and flt.max < 4294967295 then row.max = flt.max end   -- nil = no maximum
        if flt.minimum_delivery_count and flt.minimum_delivery_count > 0 then row.min_delivery = flt.minimum_delivery_count end
        if flt.import_from and show_import then
          local imp = flt.import_from
          row.import_from = type(imp) == "string" and imp or imp.name
        end
        f[#f + 1] = row
      end
    end
    local sr = {index = sec.index, group = sec.group ~= "" and sec.group or nil, active = sec.active,
                manual = sec.is_manual, filters = f}
    pcall(function() if sec.multiplier and sec.multiplier ~= 1 then sr.multiplier = sec.multiplier end end)
    r[#r + 1] = sr
  end
  return r, clipped
end

-- Keep the original compact request list for callers using it. An AI
-- checking a cargo order also needs to see a disabled section and the source.
local function request_observation(e, row, key)
  local ls = e.get_logistic_sections()
  if ls then row[key], row.requests_truncated = sections(ls, 60, e.type == "space-platform-hub") end
  local point = req_point(e)
  if point then row.requests_enabled = point.enabled end
end

local function platform_orders(e, row)
  row.use_transitional_requests = e.use_transitional_requests
  local dst = e.transitional_request_target
  if dst and dst.valid then row.request_platform = dst.index end
end

local function grid_detail(g)
  if not (g and g.valid) then return nil end
  local eq = {}
  for i, e in pairs(g.equipment) do
    if i > 60 then break end
    local row = {e.name, e.position.x, e.position.y}
    if e.max_energy and e.max_energy > 0 then row[4] = math.floor(e.energy * 100 / e.max_energy) end
    if e.prototype and e.prototype.type == "equipment-ghost" then row[5] = "ghost" end
    eq[#eq + 1] = row
  end
  return {w = g.width, h = g.height, equipment = eq, shield = r2(g.shield), max_shield = r2(g.max_shield),
          battery = math.floor(g.available_in_batteries), battery_cap = math.floor(g.battery_capacity),
          movement_bonus = r2(g.movement_bonus)}
end

local function train_info(tr)
  if not (tr and tr.valid) then return nil end
  local t = {id = tr.id, state = TSTATE[tr.state], manual = tr.manual_mode, speed = r2(tr.speed * 60 * 3.6),
             carriages = #tr.carriages, group = tr.group ~= "" and tr.group or nil}
  if tr.station and tr.station.valid then t.station = tr.station.backer_name end
  if tr.path_end_stop and tr.path_end_stop.valid then t.going_to = tr.path_end_stop.backer_name end
  local fe = tr.front_stock
  if fe and fe.valid then t.pos = pos(fe.position); t.front_stock = fe.unit_number end
  pcall(function()
    local cs = {}
    for _, c in pairs(tr.carriages) do cs[#cs + 1] = c.unit_number end
    t.carriage_units = cs                                  -- front to back
    local lm = tr.locomotives
    t.front_movers, t.back_movers = #lm.front_movers, #lm.back_movers
    -- rail under the train's front / back end and which way that end points along the rail
    local f, b = tr.front_end, tr.back_end
    t.front_end = {rail = f.rail.unit_number, dir = f.direction == 0 and "front" or "back"}
    t.back_end = {rail = b.rail.unit_number, dir = b.direction == 0 and "front" or "back"}
    if tr.signal and tr.signal.valid then t.waiting_at_signal = tr.signal.unit_number end
    t.has_path = tr.has_path
  end)
  local ok, sch = pcall(tr.get_schedule)
  if ok and sch then
    local recs = {}
    local ok2, rl = pcall(sch.get_records)
    if ok2 and rl then
      for i, r in pairs(rl) do
        if i > 12 then break end
        local wc = {}
        for j, w in pairs(r.wait_conditions or {}) do
          if j > 4 then break end
          wc[#wc + 1] = {w.type, w.compare_type, w.ticks, w.condition and cond(w.condition) or nil}
        end
        recs[#recs + 1] = {station = r.station, temporary = r.temporary, wait = wc,
                           created_by_interrupt = r.created_by_interrupt or nil, allows_unloading = r.allows_unloading}
      end
    end
    t.schedule = {current = sch.current, records = recs}
    pcall(function() if sch.group and sch.group ~= "" then t.schedule.group = sch.group end end)
    pcall(function()
      local function wcs(list, cap)
        local o = {}
        for k, w in pairs(list or {}) do
          if k > cap then break end
          o[#o + 1] = {w.type, w.compare_type, w.ticks, w.condition and cond(w.condition) or nil, w.station}
        end
        return o
      end
      local il = {}
      for i, it in pairs(sch.get_interrupts()) do
        if i > 10 then break end
        local ts = {}
        for j, r in pairs(it.targets or {}) do
          if j > 6 then break end
          ts[#ts + 1] = {station = r.station, temporary = r.temporary, wait = wcs(r.wait_conditions, 4),
                         allows_unloading = r.allows_unloading}
        end
        il[#il + 1] = {name = it.name, conditions = wcs(it.conditions, 6), targets = ts,
                       inside_interrupt = it.inside_interrupt}
      end
      if #il > 0 then t.schedule.interrupts = il end
    end)
  end
  local c = tr.get_contents()
  if c and #c > 0 then
    local l = {}
    for i, it in ipairs(c) do if i > 6 then break end l[#l + 1] = {it.name, it.count} end
    t.cargo = l
  end
  local fl = {}
  for n, a in pairs(tr.get_fluid_contents()) do fl[#fl + 1] = {n, r2(a)} end
  if #fl > 0 then t.fluid = fl end
  return t
end

local function silo_info(e)
  local d = {status = SILO[e.rocket_silo_status], parts = e.rocket_parts,
             parts_required = e.prototype.rocket_parts_required}
  local ok, auto = pcall(function() return e.send_to_orbit_automatically end)
  if ok then d.auto = auto end
  pcall(platform_orders, e, d)
  local ri = e.get_inventory(defines.inventory.rocket_silo_rocket)
  if ri and ri.valid then d.rocket_cargo = contents(ri, 20) end
  d.rocket_ready = e.rocket_silo_status == defines.rocket_silo_status.rocket_ready
  return d
end

local function circuit_detail(e)
  local ok, cb = pcall(e.get_control_behavior)
  if not ok or not cb then return nil end
  local d = {type = cb.object_name}
  local function try(k, f) local ok2, v = pcall(f); if ok2 and v ~= nil then d[k] = v end end
  try("enable_disable", function() return cb.circuit_enable_disable end)
  try("condition", function() return cond(cb.circuit_condition) end)
  try("logistic", function() return cb.connect_to_logistic_network end)
  try("logistic_condition", function() return cb.connect_to_logistic_network and cond(cb.logistic_condition) or nil end)
  try("disabled", function() return cb.disabled end)
  for _, k in pairs({"read_contents", "read_contents_mode", "circuit_read_resources", "circuit_resource_read_mode",
                     "circuit_exclusive_mode_of_operation", "circuit_hand_read_mode", "read_from_train",
                     "send_to_train", "set_trains_limit", "read_stopped_train", "read_trains_count", "set_recipe",
                     "read_contents", "read_ingredients", "read_recipe_finished", "read_working", "output_signal",
                     "circuit_mode_of_operation", "read_signal", "close_signal", "red_output_signal",
                     "orange_output_signal", "green_output_signal", "blue_output_signal"}) do
    try(k, function() local v = cb[k]; if type(v) == "table" and (v.name or v.type) then return sig(v) end return v end)
  end
  if e.type == "inserter" then
    try("set_filters", function() return cb.circuit_set_filters end)
    try("read_hand", function() return cb.circuit_read_hand_contents end)
    try("set_stack_size", function() return cb.circuit_set_stack_size end)
  elseif e.type == "arithmetic-combinator" then
    try("arithmetic", function()
      local p = cb.parameters
      return {first = sig(p.first_signal), first_constant = p.first_constant, op = p.operation,
              second = sig(p.second_signal), second_constant = p.second_constant, output = sig(p.output_signal),
              first_nets = p.first_signal_networks, second_nets = p.second_signal_networks}
    end)
  elseif e.type == "decider-combinator" then
    try("decider", function()
      local p = cb.parameters
      local cs, os = {}, {}
      for i, c in pairs(p.conditions or {}) do
        if i > 8 then break end
        cs[#cs + 1] = {first = sig(c.first_signal), cmp = c.comparator, second = sig(c.second_signal),
                       constant = c.constant, compare_type = c.compare_type,
                       first_nets = c.first_signal_networks, second_nets = c.second_signal_networks}
      end
      for i, o in pairs(p.outputs or {}) do
        if i > 8 then break end
        os[#os + 1] = {signal = sig(o.signal), copy_count_from_input = o.copy_count_from_input, constant = o.constant,
                       nets = o.networks}
      end
      return {conditions = cs, outputs = os}
    end)
  elseif e.type == "constant-combinator" then
    try("enabled", function() return cb.enabled end)
    try("sections", function() return sections(cb) end)
  elseif e.type == "lamp" then
    try("use_colors", function() return cb.use_colors end)
  elseif e.type == "selector-combinator" then
    try("selector", function()
      local p = cb.parameters
      local qf = p.quality_filter
      return {op = p.operation, select_max = p.select_max, index_signal = sig(p.index_signal),
              index_constant = p.index_constant, index_comparator = p.index_comparator,
              count_signal = sig(p.count_signal), random_update_interval = p.random_update_interval,
              quality_filter = qf and {qf.quality and (qf.quality.name or qf.quality) or nil, qf.comparator} or nil,
              select_quality_from_signal = p.select_quality_from_signal,
              quality_source_static = p.quality_source_static and (p.quality_source_static.name or p.quality_source_static) or nil,
              quality_source_signal = sig(p.quality_source_signal),
              quality_destination_signal = sig(p.quality_destination_signal),
              select_highest_quality = p.select_highest_quality,
              time = (p.game_tick_signal or p.day_tick_signal or p.day_length_signal)
                     and {sig(p.game_tick_signal), sig(p.day_tick_signal), sig(p.day_length_signal)} or nil}
    end)
  elseif e.type == "programmable-speaker" then
    try("speaker_circuit", function()
      local c = cb.circuit_parameters
      return c and {signal_value_is_pitch = c.signal_value_is_pitch, instrument_id = c.instrument_id,
                    note_id = c.note_id, stop_playing_sounds = c.stop_playing_sounds} end)
    try("speaker_alert", function()
      local a = e.alert_parameters
      return a and {show_alert = a.show_alert, show_on_map = a.show_on_map,
                    icon = sigtxt(a.icon_signal_id), message = a.alert_message} end)
    try("speaker_params", function()
      local q = e.parameters
      return q and {volume = q.playback_volume, mode = q.playback_mode, polyphony = q.allow_polyphony,
                    volume_by_signal = q.volume_controlled_by_signal, volume_signal = sigtxt(q.volume_signal_id)} end)
  elseif e.type == "display-panel" then
    try("messages", function()
      local out = {}
      for i, m in pairs(cb.messages or {}) do
        out[#out + 1] = {text = m.text, icon = sigtxt(m.icon), condition = cond(m.condition)}
      end
      return out
    end)
  end
  return d
end

local bp_detail
local bp_params_cache = {}
local last_export = {key = nil, t = 0}
local function bp_detail_raw(s)
  -- contents of a blueprint / book item a human can see (cursor, opened item, setup GUI); read only
  if not (s and s.valid) then return nil end
  local rec = s.object_name == "LuaRecord"
  if not rec and not s.valid_for_read then return nil end
  local d = {}
  if (rec and s.type == "blueprint") or (not rec and s.is_blueprint) then
    if rec then d.record = true end
    d.label = s.label
    local counts, n, list = {}, 0, {}
    local x1, y1, x2, y2, fx1, fy1, fx2, fy2
    for _, be in pairs(s.get_blueprint_entities() or {}) do
      counts[be.name] = (counts[be.name] or 0) + 1; n = n + 1
      local bp = be.position
      x1 = math.min(x1 or bp.x, bp.x); y1 = math.min(y1 or bp.y, bp.y)
      x2 = math.max(x2 or bp.x, bp.x); y2 = math.max(y2 or bp.y, bp.y)
      local pr = prototypes.entity[be.name]
      local tw, th = pr and pr.tile_width or 1, pr and pr.tile_height or 1
      if be.direction == 4 or be.direction == 12 then tw, th = th, tw end
      fx1 = math.min(fx1 or bp.x - tw / 2, bp.x - tw / 2); fy1 = math.min(fy1 or bp.y - th / 2, bp.y - th / 2)
      fx2 = math.max(fx2 or bp.x + tw / 2, bp.x + tw / 2); fy2 = math.max(fy2 or bp.y + th / 2, bp.y + th / 2)
      if n <= 60 then
        local r = {be.name, r2(bp.x), r2(bp.y)}
        if be.direction and be.direction ~= 0 then r[4] = be.direction end
        if be.mirror then r[5] = "mirror" end
        list[#list + 1] = r
      end
    end
    d.entities = counts; d.entity_count = n
    -- positions relative to the middle of the entity centres (roughly where the mouse is in the preview);
    -- size = the tiles the entities cover (width, height)
    if n > 0 then
      local cx, cy = (x1 + x2) / 2, (y1 + y2) / 2
      d.size = {r2(fx2 - fx1), r2(fy2 - fy1)}
      for _, r in pairs(list) do r[2] = r2(r[2] - cx); r[3] = r2(r[3] - cy) end
    end
    if n <= 60 then d.list = list end
    local tl = s.get_blueprint_tiles()
    d.tiles = tl and #tl or 0
    if tl and #tl > 0 then
      local tc = {}
      for _, t in pairs(tl) do tc[t.name] = (tc[t.name] or 0) + 1 end
      d.tile_counts = tc
    end
    local ic = {}
    for _, i in pairs(s.preview_icons or {}) do ic[#ic + 1] = sig(i.signal) end
    d.icons = ic
    pcall(function() local g = s.blueprint_snap_to_grid; if g then d.snap_to_grid = {g.x, g.y} end end)
    pcall(function()
      if d.snap_to_grid then
        d.absolute_snapping = s.blueprint_absolute_snapping or nil
        local r = s.blueprint_position_relative_to_grid
        if r and (r.x ~= 0 or r.y ~= 0) then d.grid_offset = {r.x, r.y} end
      end
    end)
    pcall(function() local ds = s.blueprint_description; if ds and ds ~= "" then d.description = ds end end)
    -- parameters of a parametrised blueprint (what the "fill in parameters" window asks for when placing)
    if not rec and n <= 2000 then
      pcall(function()
        local key = tostring(s.item_number) .. ":" .. n
        local c = bp_params_cache[key]
        if not c or c.t + 120 < game.tick then          -- re-read every 2 s (parametrising keeps the item_number)
          if table_size(bp_params_cache) > 200 then bp_params_cache = {} end
          local j = helpers.json_to_table(helpers.decode_string(s.export_stack():sub(2)))
          c = {v = (j and j.blueprint and j.blueprint.parameters) or false, t = game.tick}
          bp_params_cache[key] = c
        end
        if c.v and #c.v > 0 then d.parameters = c.v end
      end)
    end
  elseif s.is_blueprint_book then
    d.label = s.label
    d.active = s.active_index
    local bi = s.get_inventory(defines.inventory.item_main)
    d.count = bi and #bi - bi.count_empty_stacks() or 0
    local cur = bi and s.active_index and s.active_index >= 1 and s.active_index <= #bi and bi[s.active_index]
    if cur and cur.valid_for_read and cur.is_blueprint then d.active_bp = bp_detail(cur)
    elseif cur and cur.valid_for_read and cur.is_blueprint_book then d.active_book = bp_detail(cur) end
    -- the pages a human sees when opening the book: slot, kind, label, size
    if bi then
      local pages = {}
      for i = 1, #bi do
        local it = bi[i]
        if it.valid_for_read and #pages < 2000 then   -- the book window scrolls through every page
          local pg = {slot = i, name = it.name}
          pcall(function() if it.label and it.label ~= "" then pg.label = it.label end end)
          if it.is_blueprint then
            local ok, n = pcall(it.get_blueprint_entity_count)
            pg.entity_count = ok and n or 0
          elseif it.is_blueprint_book then
            local ii = it.get_inventory(defines.inventory.item_main)
            pg.count = ii and #ii - ii.count_empty_stacks() or 0
          end
          pages[#pages + 1] = pg
        end
      end
      d.pages = pages
    end
  else
    return nil
  end
  return d
end
-- big blueprints (thousands of entities) are expensive to walk: cache their detail for a while, keyed by the
-- item number (+ the active page of books); small ones are read fresh every time
local bp_cache = {}
bp_detail = function(s)
  local key
  pcall(function()
    if s.object_name ~= "LuaRecord" and s.valid_for_read and s.item_number then
      local n = 0
      if s.is_blueprint then n = s.get_blueprint_entity_count()
      elseif s.is_blueprint_book then n = 100000 end
      if n > 2000 then
        local chain, b = {}, s
        for _ = 1, 8 do
          if not (b and b.valid_for_read and b.is_blueprint_book) then break end
          local bi = b.get_inventory(defines.inventory.item_main)
          chain[#chain + 1] = tostring(b.active_index) .. "/" .. tostring(bi and (#bi - bi.count_empty_stacks()) or 0)
          b = bi and b.active_index and b.active_index >= 1 and b.active_index <= #bi and bi[b.active_index]
        end
        key = s.item_number .. ":" .. table.concat(chain, ".")
      end
    end
  end)
  local c = key and bp_cache[key]
  if c and game.tick - c.t < 600 then return c.d end
  local ok, d = pcall(bp_detail_raw, s)
  if not ok then d = {error = tostring(d)} end
  if key then
    for k, v in pairs(bp_cache) do if game.tick - v.t >= 600 then bp_cache[k] = nil end end
    bp_cache[key] = {t = game.tick, d = d}
  end
  return d
end

local function entity_detail(e)
  -- the content of an entity GUI (what a human sees when it is opened)
  local d = {name = e.name, type = e.type, pos = pos(e.position), unit = e.unit_number,
             dir = e.supports_direction and e.direction or nil, status = STATUS[e.status or -1]}
  if e.is_entity_with_health then d.health = r2(e.health) ; d.max_health = e.max_health end
  local ok, rec = pcall(function() return e.get_recipe and e.get_recipe() end)
  if ok and rec then d.recipe = rec.name end
  if e.type == "assembling-machine" or e.type == "furnace" or e.type == "rocket-silo" then
    d.crafting_progress = r2(e.crafting_progress)
    d.products_finished = e.products_finished
    if e.type == "furnace" and e.previous_recipe then
      local pr = e.previous_recipe
      d.previous_recipe = pr.name and pr.name.name or nil
    end
  end
  if e.type == "mining-drill" then
    d.mining_progress = r2(e.mining_progress)
    if e.mining_target and e.mining_target.valid then d.mining_target = e.mining_target.name end
  end
  if e.type == "lab" then d.speed_bonus = r2(e.speed_bonus) end
  if e.type == "inserter" then
    d.held = stack(e.held_stack)
    d.drop = pos(e.drop_position); d.pickup = pos(e.pickup_position)
    pcall(function()       -- inserter GUI: "use filters" checkbox, mode and filter slots
      d.use_filters = e.use_filters; d.filter_mode = e.inserter_filter_mode
      local f = {}
      for i = 1, e.filter_slot_count do local x = e.get_filter(i); if x then f[#f+1] = x.name end end
      d.filters = f
    end)
  end
  if e.type == "rocket-silo" then d.rocket_silo_status = e.rocket_silo_status; d.silo = silo_info(e) end
  if e.type == "programmable-speaker" then
    pcall(function() d.speaker = {params = e.parameters, alert = e.alert_parameters} end)
  end
  local cd = circuit_detail(e)
  if cd then d.circuit = cd end
  if e.type == "space-platform-hub" or e.type == "logistic-container" or e.type == "character"
     or e.type == "cargo-landing-pad" then
    local ok, ls = pcall(e.get_logistic_sections)
    if ok and ls then
      d.requests = sections(ls, nil, e.type == "space-platform-hub")
      local pt = req_point(e)
      if pt then
        pcall(function() d.trash_not_requested = pt.trash_not_requested end)
        pcall(function() d.requests_enabled = pt.enabled end)
      end
    end
    if e.type == "logistic-container" then
      pcall(function() d.logistic_mode = e.prototype.logistic_mode end)
      pcall(function()
        if e.prototype.logistic_mode == "storage" then
          local f = e.storage_filter
          if f then
            local q = f.quality and (f.quality.name or f.quality) or "normal"
            d.storage_filter = q ~= "normal" and {f.name.name or f.name, q} or {f.name.name or f.name}
          else d.storage_filter = false end
        end
      end)
      pcall(function() if e.prototype.logistic_mode == "requester" then d.request_from_buffers = e.request_from_buffers end end)
    end
  end
  if e.type == "locomotive" or e.type == "cargo-wagon" or e.type == "fluid-wagon" then d.train = train_info(e.train) end
  if e.type == "car" or e.type == "spider-vehicle" or e.type == "locomotive" then
    d.speed = r2((e.speed or 0) * 60 * 3.6); d.orientation = r2(e.orientation or 0)
  end
  if e.type == "spider-vehicle" or e.type == "car" then
    pcall(function()
      d.label = e.entity_label
      local c = e.color; if c then d.color = {r2(c.r), r2(c.g), r2(c.b)} end
      local dr = e.get_driver(); if dr and dr.valid then d.driver = dr.player and dr.player.name or dr.name end
      local ps = e.get_passenger(); if ps and ps.valid then d.passenger = ps.player and ps.player.name or ps.name end
    end)
    pcall(function()
      local at = e.vehicle_automatic_targeting_parameters
      if at then d.auto_target = {with_driver = at.auto_target_with_gunner, without_driver = at.auto_target_without_gunner} end
    end)
  end
  if e.type == "spider-vehicle" then
    pcall(function()
      local ad = {}
      for _, p2 in pairs(e.autopilot_destinations or {}) do ad[#ad + 1] = pos(p2) end
      d.autopilot = ad
      local ft = e.follow_target
      if ft and ft.valid then d.follow = {name = ft.name, pos = pos(ft.position), offset = e.follow_offset and pos(e.follow_offset) or nil} end
      d.logistics_while_moving = e.enable_logistics_while_moving
      local ok, ls = pcall(e.get_logistic_sections)
      if ok and ls then d.requests = sections(ls) end
      local pt = req_point(e)
      if pt then
        pcall(function() d.trash_not_requested = pt.trash_not_requested end)
        pcall(function() d.requests_enabled = pt.enabled end)
      end
    end)
  end
  if e.grid then d.grid = grid_detail(e.grid) end
  if e.energy and e.energy > 0 then d.energy = math.floor(e.energy) end
  if e.temperature then d.temperature = r2(e.temperature) end
  local b = e.burner
  if b then
    d.burner = {fuel = contents(b.inventory), heat = math.floor(b.heat),
                burning = b.currently_burning and b.currently_burning.name.name or nil,
                remaining = math.floor(b.remaining_burning_fuel)}
  end
  local invs = {}
  local names = inventory_names()
  local mx = e.get_max_inventory_index and e.get_max_inventory_index() or 0
  for i = 1, mx do
    local inv = e.get_inventory(i)
    if inv and inv.valid and (#inv > 0 or inv.name == "rocket_silo_rocket") then
      local s = slots(inv)
      s.index = i
      s.name = inv.name or names[i]
      invs[#invs + 1] = s
    end
  end
  if #invs > 0 then d.inventories = invs end
  local fl = e.fluids_count
  if fl and fl > 0 then
    local f = {}
    for i = 1, fl do
      local x = e.get_fluid(i)
      if x then f[#f + 1] = {i, x.name, r2(x.amount), r2(x.temperature or 0)}
      else f[#f + 1] = {i} end
    end
    d.fluids = f
  end
  if e.type == "train-stop" then d.backer_name = e.backer_name end
  if e.type == "space-platform-hub" or e.type == "cargo-landing-pad" then d.hub = true end
  return d
end

-- --------------------------------------------------------------------- self
local last_research_count = -1
local function export_self(p)
  local c = p.character
  local t = {name = p.name, index = p.index, controller = CONTROLLER[p.controller_type],
             physical_controller = CONTROLLER[p.physical_controller_type],
             surface = p.surface.name, planet = p.surface.planet and p.surface.planet.name or nil,
             platform = p.surface.platform and p.surface.platform.name or nil,
             pos = pos(p.position), connected = p.connected,
             walking = p.walking_state.walking, walk_dir = p.walking_state.direction,
             mining = p.mining_state.mining, in_combat = p.in_combat,
             shooting = p.shooting_state and p.shooting_state.state or nil,
             cursor = stack(p.cursor_stack),
             cursor_ghost = p.cursor_ghost and p.cursor_ghost.name and p.cursor_ghost.name.name or nil,
             selected = p.selected and p.selected.valid and {p.selected.name, pos(p.selected.position)} or nil,
             vehicle = p.vehicle and p.vehicle.valid and {p.vehicle.name, pos(p.vehicle.position)} or nil,
             driving = p.driving, ticks_to_respawn = p.ticks_to_respawn,
             opened_gui_type = GUITYPE[p.opened_gui_type],
             crafting_queue_size = c and c.valid and p.crafting_queue_size or 0,
             crafting_queue_progress = c and c.valid and r2(p.crafting_queue_progress or 0) or 0}
  -- multi-surface awareness: where the body is vs. where the camera is (remote view / hub / cargo pod)
  t.surface_kind = surface_kind(p.surface)
  -- a blueprint held from the library / clipboard (Ctrl+C, Ctrl+V) is a record, not an item stack
  pcall(function()
    local cr = p.cursor_record
    if cr and cr.valid then t.cursor_record = {type = cr.type, label = cr.label ~= "" and cr.label or nil} end
  end)
  pcall(function() if p.is_cursor_blueprint() then t.cursor_is_blueprint = true end end)
  -- Ctrl+Z / Ctrl+Y: how many steps can be undone / redone
  pcall(function()
    local u = p.undo_redo_stack
    t.undo_steps = u.get_undo_item_count(); t.redo_steps = u.get_redo_item_count()
  end)
  local ps = p.physical_surface
  if ps and ps.valid then
    t.physical_surface = ps.name
    t.physical_kind = surface_kind(ps)
    t.physical_planet = ps.planet and ps.planet.name or nil
    t.physical_platform = ps.platform and ps.platform.name or nil
    t.physical_platform_index = ps.platform and ps.platform.index or nil
  end
  t.physical_pos = pos(p.physical_position)
  t.surface_index = p.surface_index
  t.remote_view = p.controller_type == defines.controllers.remote and
                  (p.physical_controller_type ~= defines.controllers.remote or p.surface_index ~= p.physical_surface_index) or false
  local okh, hub = pcall(function() return p.hub end)
  if okh and hub and hub.valid then
    t.in_hub = {hub.surface.platform and hub.surface.platform.name or hub.surface.name, hub.unit_number}
    t.remote_view = p.surface_index ~= p.physical_surface_index
  end
  local okp, pod = pcall(function() return p.cargo_pod end)
  if okp and pod and pod.valid then
    t.cargo_pod = {state = pod.cargo_pod_state, surface = pod.surface.name, pos = pos(pod.position)}
    local okd, dest = pcall(function() return pod.cargo_pod_destination end)
    if okd and dest then t.cargo_pod.dest_type = CMPSTATE[dest.type] or dest.type
      t.cargo_pod.dest_surface = dest.surface and (type(dest.surface) == "userdata" and dest.surface.name or dest.surface) or nil end
  end
  local veh = p.vehicle
  if veh and veh.valid then
    local vd = {name = veh.name, type = veh.type, pos = pos(veh.position), unit = veh.unit_number,
                speed = r2((veh.speed or 0) * 60 * 3.6), orientation = r2(veh.orientation or 0),
                health = veh.is_entity_with_health and r2(veh.health) or nil}
    local okr, rs = pcall(function() return p.riding_state end)
    if okr and rs then vd.riding = {rs.acceleration, rs.direction} end
    local fi = veh.get_fuel_inventory and veh.get_fuel_inventory()
    if fi and fi.valid then vd.fuel = contents(fi, 3) end
    if veh.type == "car" or veh.type == "spider-vehicle" then
      local tr = veh.get_inventory(defines.inventory.car_trunk)
      if tr and tr.valid then vd.trunk = contents(tr, 10) end
      local am = veh.get_inventory(defines.inventory.car_ammo)
      if am and am.valid then vd.ammo = contents(am, 3) end
    end
    if veh.train then vd.train = train_info(veh.train) end
    t.vehicle_state = vd
  end
  if p.mining_state.mining and p.mining_state.position then t.mining_pos = pos(p.mining_state.position) end
  if c and c.valid then
    t.health = r2(c.health); t.max_health = c.max_health
    t.char_pos = pos(c.position); t.direction = c.direction
    t.mining_progress = r2(p.character_mining_progress or 0)
    t.reach = c.reach_distance; t.build_distance = c.build_distance
    t.resource_reach = c.resource_reach_distance; t.pickup_distance = c.item_pickup_distance
    t.speed = r2(c.character_running_speed * 1000) / 1000
    t.gun_index = c.selected_gun_index
  end
  if c and c.valid and p.crafting_queue then
    local q = {}
    for i, it in ipairs(p.crafting_queue) do
      if i > 20 then break end
      q[#q + 1] = {it.recipe, it.count, it.prerequisite}
    end
    t.crafting_queue = q
  end
  -- the character's own logistics tab (inventory screen): requests, on/off, trash-unrequested
  if c and c.valid then
    pcall(function()
      local ls = c.get_logistic_sections()
      if ls then
        t.requests = sections(ls)
        local pt = req_point(c)
        if pt then t.requests_enabled = pt.enabled; t.trash_not_requested = pt.trash_not_requested end
      end
    end)
  end
  out("self", t)
end

local function export_inv(p)
  local t = {}
  local main = p.get_main_inventory()
  t.main = slots(main)
  local function get(id) local ok, inv = pcall(p.get_inventory, id); return ok and inv or nil end
  t.guns = slots(get(defines.inventory.character_guns))
  t.ammo = slots(get(defines.inventory.character_ammo))
  t.armor = slots(get(defines.inventory.character_armor))
  t.trash = slots(get(defines.inventory.character_trash))
  local ai = get(defines.inventory.character_armor)
  if ai and ai.valid and ai[1] and ai[1].valid_for_read and ai[1].grid then t.armor_grid = grid_detail(ai[1].grid) end
  t.cursor_bp = bp_detail(p.cursor_stack)
  if not t.cursor_bp then
    local okr, cr = pcall(function() return p.cursor_record end)
    if okr and cr and cr.valid then t.cursor_bp = bp_detail(cr) end
  end
  local okb, bts = pcall(function() return p.blueprint_to_setup end)
  if okb and bts and bts.valid_for_read then t.blueprint_to_setup = bp_detail(bts) end
  local o = p.opened
  if not (o and o.valid and o.object_name == "LuaItemStack") then last_export.key = nil end
  if o and o.valid then
    if o.object_name == "LuaEntity" then
      t.opened = entity_detail(o)
    elseif o.object_name == "LuaItemStack" then
      t.opened = {item = stack(o), blueprint = bp_detail(o)}
      if o.valid_for_read and (o.is_blueprint or o.is_blueprint_book or o.is_deconstruction_item or o.is_upgrade_item) then
        -- the export string is computed once per opening (a big book exports to megabytes)
        -- 'Export string': computed and sent ONCE per opening as its own message (a big book is ~350 KB)
        -- only after it stayed open 5 s (exporting a big book stalls the mirror for seconds; quick open/close
        -- for taking a page out / putting one in must not pay for it - with 1 s, a lagging mirror kept the book
        -- open long enough to export on every book_put, which made it lag more)
        local key = tostring(o.item_number) .. ":" .. tostring(p.opened_gui_type)
        local hand_full = p.cursor_stack and p.cursor_stack.valid_for_read
        if last_export.key ~= key then
          last_export = {key = key, t = game.tick, done = false}
        elseif hand_full and not last_export.done then
          -- holding something = putting a page in / just took one out, not reading the export string: restart
          -- the 5 s (book_put on a 10 MB book with a lagging mirror kept exporting it, stalling the mirror more)
          last_export.t = game.tick
        elseif not last_export.done and game.tick - last_export.t >= 300 then
          last_export.done = true
          local okx, ex = pcall(function() return o.export_stack() end)
          out("bp_export", {item = stack(o), item_number = o.item_number, string = okx and ex or nil,
                            error = (not okx) and tostring(ex) or nil})
        end
        if o.is_upgrade_item then
          pcall(function()
            local m = {}
            for i = 1, o.mapper_count do
              local f, to = o.get_mapper(i, "from"), o.get_mapper(i, "to")
              if (f and f.name) or (to and to.name) then
                local r = {index = i, from = f and f.name or nil, to = to and to.name or nil}
                if f and f.quality then r.from_quality = f.quality; r.from_comparator = f.comparator end
                if to and to.quality and to.quality ~= "normal" then r.to_quality = to.quality end
                if (f and f.type == "item") or (to and to.type == "item") then r.kind = "module" end
                m[#m + 1] = r
              end
            end
            t.opened.mappers = m
          end)
        end
        if o.is_deconstruction_item then
          pcall(function()
            local EM = {[defines.deconstruction_item.entity_filter_mode.whitelist] = "whitelist",
                        [defines.deconstruction_item.entity_filter_mode.blacklist] = "blacklist"}
            local TM = {[defines.deconstruction_item.tile_filter_mode.whitelist] = "whitelist",
                        [defines.deconstruction_item.tile_filter_mode.blacklist] = "blacklist"}
            local TS = rev(defines.deconstruction_item.tile_selection_mode)
            local ef, tf = {}, {}
            for i = 1, o.entity_filter_count do
              local f = o.get_entity_filter(i)
              if f then
                local r = {slot = i, name = f.name}
                if f.quality then r.quality = f.quality; r.comparator = f.comparator end
                ef[#ef + 1] = r
              end
            end
            for i = 1, o.tile_filter_count do
              local f = o.get_tile_filter(i)
              if f then tf[#tf + 1] = {slot = i, name = type(f) == "string" and f or f.name} end
            end
            t.opened.decon = {entity_mode = EM[o.entity_filter_mode], tile_mode = TM[o.tile_filter_mode],
                              trees_and_rocks_only = o.trees_and_rocks_only, tile_selection = TS[o.tile_selection_mode],
                              entity_filters = ef, tile_filters = tf}
          end)
        end
      end
    elseif o.object_name == "LuaEquipmentGrid" then
      t.opened = {grid = true, detail = grid_detail(o)}
    else
      t.opened = {object = o.object_name, name = o.name}
    end
  end
  out("inv", t)
end

-- --------------------------------------------------------------------- research
local function export_research(p, full)
  local force = p.force
  local t = {}
  local cr = force.current_research
  t.current = cr and cr.name or nil
  t.progress = r2(force.research_progress or 0)
  local q = {}
  for _, tech in pairs(force.research_queue or {}) do q[#q + 1] = tech.name end
  t.queue = q
  local n = 0
  local done, avail = {}, {}
  for name, tech in pairs(force.technologies) do
    if tech.researched then n = n + 1; done[#done + 1] = name
    elseif tech.enabled then
      local ok = true
      for _, pre in pairs(tech.prerequisites) do if not pre.researched then ok = false; break end end
      if ok then avail[#avail + 1] = name end
    end
  end
  t.researched_count = n
  -- Infinite levels can change without adding another completed technology.
  t.mining_productivity_pct = r2(force.mining_drill_productivity_bonus * 100)
  if full or n ~= last_research_count then
    t.researched = done
    t.available = avail
    last_research_count = n
  end
  out("research", t)
end

-- --------------------------------------------------------------------- view
local LIVE_R = 2    -- a character keeps the 5x5 chunks around it live (seen in game); all of it is "clearly visible"
local function view_area(p)
  local c = p.position
  local cx, cy = math.floor(c.x / 32), math.floor(c.y / 32)
  -- A large platform spans more than the character's ordinary view.
  -- export_view still filters each chunk with LuaForce.is_chunk_visible.
  if p.surface.platform and p.controller_type == defines.controllers.remote then
    return {{(cx - 3) * 32, (cy - 3) * 32}, {(cx + 4) * 32, (cy + 4) * 32}}
  end
  return {{math.min(c.x - VW, (cx - LIVE_R) * 32), math.min(c.y - VH, (cy - LIVE_R) * 32)},
          {math.max(c.x + VW, (cx + LIVE_R + 1) * 32), math.max(c.y + VH, (cy + LIVE_R + 1) * 32)}}
end

local function chunk_of(x, y) return math.floor(x / 32), math.floor(y / 32) end

-- Production screen, current surface. The lifetime counts enumerate names across
-- qualities, but get_flow_count defaults to normal quality only (2.1.26).
local function flow_rates(stats, category, emit)
  local input = category == "input"
  local counts = input and stats.input_counts or stats.output_counts
  local count = input and stats.get_input_count or stats.get_output_count
  local precision = defines.flow_precision_index
  local function read(id, key)
    local one = stats.get_flow_count{name=id, category=category, precision_index=precision.one_minute}
    local ten = stats.get_flow_count{name=id, category=category, precision_index=precision.ten_minutes}
    if one > 0 or ten > 0 then emit(key, one, ten) end
  end
  for name, total in pairs(counts) do
    local normal = count(name)
    if normal > 0 then read(name, name) end
    if total > normal then
      for quality in pairs(prototypes.quality) do
        if quality ~= "normal" then
          local id = {name=name, quality=quality}
          if count(id) > 0 then read(id, name .. "@" .. quality) end
        end
      end
    end
  end
end

-- The force item statistics getter allocates an empty stats object on a new
-- surface. Doing that only on the mirror changes its CRC. Keep local snapshots
-- instead, pairing only consecutive observations of the same visible machine.
local last_production
local function machine_rates(s, force)
  local prev = last_production
  if not prev or prev.surface ~= s.index or prev.force ~= force.index or prev.tick + 600 ~= game.tick then
    prev = {machines={}, samples={}}
  end
  local machines, samples, delta = {}, prev.samples, {}
  local visible, paired = 0, 0
  local types = {"assembling-machine", "furnace", "rocket-silo"}
  for _, e in pairs(s.find_entities_filtered{type=types, force=force}) do
    local cx, cy = chunk_of(e.position.x, e.position.y)
    if force.is_chunk_visible(s, {cx, cy}) then
      visible = visible + 1
      local recipe, quality = e.get_recipe()
      if not recipe and e.type == "furnace" and e.previous_recipe then
        recipe, quality = e.previous_recipe.name, e.previous_recipe.quality
      end
      if recipe and e.unit_number then
        local suffix = quality and quality.name and quality.name ~= "normal" and "@" .. quality.name or ""
        local id, count = recipe.name .. suffix, e.products_finished
        local old = prev.machines[e.unit_number]
        machines[e.unit_number] = {recipe=id, count=count}
        if old and old.recipe == id and count >= old.count then
          paired = paired + 1
          local function add(parts, field)
            for _, part in pairs(parts) do
              -- Random yields cannot be inferred from a completed craft count.
              local span = part.shared_probability
              if part.type == "item" and part.amount and (part.independent_probability or 1) == 1
                  and (not span or (span.min == 0 and span.max == 1)) then
                local key = part.name .. (part.affected_by_quality == false and "" or suffix)
                local row = delta[key] or {}
                row[field] = (row[field] or 0) + part.amount * (count - old.count)
                delta[key] = row
              end
            end
          end
          if count > old.count then
            add(recipe.products, "produced")
            add(recipe.ingredients, "consumed")
          end
        end
      end
    end
  end
  -- Ten-second buckets. A first observation establishes a baseline, never output.
  if prev.tick then
    table.insert(samples, 1, delta)
    if #samples > 60 then table.remove(samples) end
  end
  last_production = {surface=s.index, force=force.index, tick=game.tick, machines=machines, samples=samples}
  local items = {}
  for i, sample in ipairs(samples) do
    for key, counts in pairs(sample) do
      local row = items[key] or {}
      for field, n in pairs(counts) do
        local one, ten = field .. "_1m", field .. "_10m"
        if i <= 6 then row[one] = (row[one] or 0) + n end
        row[ten] = (row[ten] or 0) + n
      end
      items[key] = row
    end
  end
  for _, row in pairs(items) do
    for field, n in pairs(row) do
      local buckets = field:sub(-3) == "10m" and 60 or 6
      row[field] = r2(n * 6 / math.min(#samples, buckets))
    end
  end
  return items, {source="products_finished", visible=visible, paired=paired,
                 coverage=visible > 0 and r2(paired / visible) or 0, observed_ticks=#samples * 600}
end

local function export_production(p)
  local s, force = p.surface, p.force
  local items, sample = machine_rates(s, force)
  local networks, seen = {}, {}
  local function record(row, field, one, ten)
    one, ten = r2(one), r2(ten)
    if one > 0 then row[field .. "_1m"] = one end
    if ten > 0 then row[field .. "_10m"] = ten end
  end
  -- A visible own pole exposes its whole grid. Network inputs are loads,
  -- outputs are generators. Both are averaged in joules/tick, not items/min.
  local function power(grid, category, row, field)
    local one, ten = 0, 0
    flow_rates(grid, category, function(_, a, b) one, ten = one + a, ten + b end)
    record(row, field, one * 60, ten * 60)
  end
  for _, pole in pairs(s.find_entities_filtered{type="electric-pole", force=force}) do
    local cx, cy = chunk_of(pole.position.x, pole.position.y)
    if force.is_chunk_visible(s, {cx, cy}) then
      local id = pole.electric_network_id
      if id and not seen[id] then
        seen[id] = true
        local grid, row = pole.electric_network_statistics, {}
        if grid then
          power(grid, "output", row, "generated_w")
          power(grid, "input", row, "consumed_w")
          if next(row) then
            row.electric_net = id
            networks[#networks + 1] = row
          end
        end
      end
    end
  end
  sample.surface, sample.items_per_minute, sample.networks = s.name, items, networks
  out("production", sample)
end

local TREE_LIKE = {tree = true, ["simple-entity"] = true, ["optimized-decorative"] = true}

local GROUND_CACHE, GROUND_CH, GROUND_NAME, GROUND_N = {}, {}, {}, 0
local GROUND_CHARS = "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789!$%&*+-=@^~"
local dense_ground = false
local ground_period = 30
local function export_view(p)
  local s = p.surface
  local force = p.force
  local a = view_area(p)
  local x0, y0 = math.floor(a[1][1]), math.floor(a[1][2])
  local x1, y1 = math.ceil(a[2][1]), math.ceil(a[2][2])
  -- visible chunks inside the view
  local vis, vis2 = {}, {}
  local cx0, cy0 = chunk_of(x0, y0)
  local cx1, cy1 = chunk_of(x1 - 1, y1 - 1)
  local vlist = {}
  -- Only inspect the same chunks the live view can already see. A roaming
  -- resident does not have to be in frame for its map marking to be visible.
  local territory, territory_checked
  if s.name == "vulcanus" then territory, territory_checked = {}, true end
  for cx = cx0, cx1 do
    for cy = cy0, cy1 do
      if force.is_chunk_visible(s, {cx, cy}) then
        vis[cx .. "," .. cy] = true
        vis2[cx] = vis2[cx] or {}; vis2[cx][cy] = true
        vlist[#vlist + 1] = {cx, cy}
        if territory then
          local ok, shown = pcall(function()
            local t = s.get_territory_for_chunk({cx, cy})
            if not t or not t.valid then return false end
            local mode = t.visibility_condition
            return mode == "always" or (mode == "has-unit" and #t.get_segmented_units() > 0)
          end)
          if not ok then territory_checked = false
          elseif shown then territory[#territory + 1] = {cx, cy} end
        end
      end
    end
  end
  local floor = math.floor
  local function visible(x, y)
    local c = vis2[floor(x / 32)]
    return c and c[floor(y / 32)]
  end
  local W, H = x1 - x0, y1 - y0
  -- occupancy grid for walking: '#' blocked, '.' free, '?' not visible, 'w' water/void tile
  local grid = {}
  for j = 1, H do
    local row = {}
    local cyj = floor((y0 + j - 1) / 32)
    for i = 1, W do
      local c = vis2[floor((x0 + i - 1) / 32)]
      row[i] = (c and c[cyj]) and "." or "?"
    end
    grid[j] = row
  end
  -- fluid tiles (offshore-pump sources: water, lava, heavy-oil ocean, ammonia ocean ...): some are walkable
  -- (oil ocean), so they get their own grid: one char per tile, '.' none, letter per fluid (fluid_legend)
  local fluid_grid, fluid_legend = nil, nil
  pcall(function()
    if not FLUID_TILES then
      FLUID_TILES, FLUID_CHAR, FLUID_NAMES = {}, {}, {}
      local used = {}
      local pref = {water = "W", lava = "L", ["heavy-oil"] = "O", ammonia = "A", ["crude-oil"] = "C"}
      for tn, tp in pairs(prototypes.tile) do
        if tp.fluid then
          local fn = tp.fluid.name
          if not FLUID_CHAR[fn] then
            local c = pref[fn] or string.upper(string.sub(fn, 1, 1))
            if used[c] then c = "*" end
            used[c] = true; FLUID_CHAR[fn] = c
          end
          FLUID_NAMES[#FLUID_NAMES + 1] = tn; FLUID_TILES[tn] = fn
        end
      end
    end
    local ft = s.find_tiles_filtered{area = {{x0, y0}, {x1, y1}}, name = FLUID_NAMES}
    if #ft > 0 then
      local fg = {}
      for j = 1, H do local row = {} for i = 1, W do row[i] = "." end fg[j] = row end
      fluid_legend = {}
      for _, tl in pairs(ft) do
        local tp = tl.position
        local fn = FLUID_TILES[tl.name]
        local c = FLUID_CHAR[fn]
        local i, j = tp.x - x0 + 1, tp.y - y0 + 1
        if fg[j] and fg[j][i] and grid[j][i] ~= "?" then fg[j][i] = c; fluid_legend[c] = fn end
      end
      fluid_grid = {}
      for j = 1, H do fluid_grid[j] = table.concat(fg[j]) end
    end
  end)
  -- ground layer (what the floor looks like: grass, concrete, landfill ...): one char per tile,
  -- '?' = not visible, chars are per-export and explained by ground_legend
  local ground, ground_legend = nil, {}
  pcall(function()
    -- floor tiles change rarely and reading every tile is the most expensive part of the view: cached per chunk,
    -- a few stale chunks re-read per export (each at least every ~300 ticks), new chunks read at once
    local refresh = 4
    local gg = {}
    for j = 1, H do
      local row = {}
      for i = 1, W do row[i] = grid[j][i] == "?" and "?" or " " end
      gg[j] = row
    end
    local used = {}
    for cx = cx0, cx1 do
      for cy = cy0, cy1 do
        if vis[cx .. "," .. cy] then
          local key = s.index .. ":" .. cx .. "," .. cy
          local gc = GROUND_CACHE[key]
          if not gc or (game.tick - gc.t > 300 and refresh > 0) then
            if gc then refresh = refresh - 1 end
            local rows = {}
            for j = 1, 32 do local r = {} for i = 1, 32 do r[i] = " " end rows[j] = r end
            for _, tl in pairs(s.find_tiles_filtered{area = {{cx * 32, cy * 32}, {cx * 32 + 32, cy * 32 + 32}}}) do
              local c = GROUND_CH[tl.name]
              if not c then
                GROUND_N = GROUND_N + 1
                c = GROUND_CHARS:sub(GROUND_N, GROUND_N)
                if c == "" then c = "#" end
                GROUND_CH[tl.name] = c; GROUND_NAME[c] = tl.name
              end
              rows[tl.position.y - cy * 32 + 1][tl.position.x - cx * 32 + 1] = c
            end
            gc = {t = game.tick, rows = rows}
            GROUND_CACHE[key] = gc
          end
          for j = 1, 32 do
            local gj = cy * 32 + j - 1 - y0 + 1
            local row = gg[gj]
            if row then
              local src = gc.rows[j]
              for i = 1, 32 do
                local gi = cx * 32 + i - 1 - x0 + 1
                if row[gi] == " " then local c = src[i]; row[gi] = c; used[c] = true end
              end
            end
          end
        end
      end
    end
    for c in pairs(used) do if GROUND_NAME[c] then ground_legend[c] = GROUND_NAME[c] end end
    ground = {}
    for j = 1, H do ground[j] = table.concat(gg[j]) end
  end)
  local tiles = s.find_tiles_filtered{area = {{x0, y0}, {x1, y1}}, collision_mask = "player"}
  local tile_names = {}
  for _, tl in pairs(tiles) do
    local tp = tl.position
    local i, j = tp.x - x0 + 1, tp.y - y0 + 1
    if grid[j] and grid[j][i] == "." then grid[j][i] = "w" end
    tile_names[tl.name] = (tile_names[tl.name] or 0) + 1
  end
  local ents, trees, rocks, enemies, others, fish = {}, {}, {}, {}, {}, {}
  local named_trees = {}
  local marked = {}       -- trees / rocks marked for deconstruction (red cross)
  local trains, train_seen = {}, {}
  local rail_ents, sig_rows = {}, {}
  local fluid_ents, belt_ents = {}, {}
  local circ_nets = {}
  local log_nets = {}
  local function onscreen(x, y) return x >= x0 and x <= x1 and y >= y0 and y <= y1 and visible(x, y) end
  -- a building counts as seen when any part of it is in a visible chunk (a machine half on screen is seen whole)
  local function seen(e)
    local ep = e.position
    if visible(ep.x, ep.y) then return true end
    local ok, bb = pcall(function() return e.bounding_box end)
    if not ok or not bb then return false end
    if e.type == "cliff" and bb.orientation and bb.orientation ~= 0 then
      local x, y = (bb.left_top.x + bb.right_bottom.x) / 2, (bb.left_top.y + bb.right_bottom.y) / 2
      local theta = bb.orientation * 2 * math.pi
      local c, sn = math.cos(theta), math.sin(theta)
      for _, u in ipairs({bb.left_top.x - x, bb.right_bottom.x - x}) do
        for _, v in ipairs({bb.left_top.y - y, bb.right_bottom.y - y}) do
          if visible(x + c*u - sn*v, y + sn*u + c*v) then return true end
        end
      end
      return false
    end
    local l, t, r, b = bb.left_top.x + 0.05, bb.left_top.y + 0.05, bb.right_bottom.x - 0.05, bb.right_bottom.y - 0.05
    return visible(l, t) or visible(r, t) or visible(l, b) or visible(r, b)
  end
  local res = {}
  -- Read the visible wire ends and control settings without collecting
  -- every lane, moving stack and neighbouring entity in the main bus.
  local function read_wires(e, row)
    local cons = e.get_wire_connectors(false)
    if not cons then row.wires_checked = true return end
    local w, nets = {}, {}
    for cid, cn in pairs(cons) do
      local cname = con_name(e, cid) or tostring(cid)
      if cname ~= "pole_copper" and not cname:find("copper") then
        local l = {}
        for _, wc in pairs(cn.connections) do
          local t = wc.target
          local o = t and t.owner
          if o and o.valid and wc.origin == defines.wire_origin.player then
            if onscreen(o.position.x, o.position.y) then
              l[#l + 1] = {unit = o.unit_number, name = o.name, pos = pos(o.position), at = con_name(o, t.wire_connector_id)}
            else l[#l + 1] = {off_view = true} end
          end
        end
        local net = e.get_circuit_network(cid)
        if #l > 0 or net then
          local c = {wires = l}
          if net then
            c.net = net.network_id
            local sg = {}
            for i, x in pairs(net.signals or {}) do
              if i > 40 then break end
              sg[#sg + 1] = {sigtxt(x.signal) or "?", x.count}
            end
            c.signals = sg
            circ_nets[net.network_id] = circ_nets[net.network_id] or {id = net.network_id,
              color = cname:find("red") and "red" or "green", members = {}, signals = sg}
            local m = circ_nets[net.network_id].members
            if #m < 60 then m[#m + 1] = {unit = e.unit_number, name = e.name, at = cname} end
          end
          w[cname] = c
        end
      end
    end
    row.wires_checked = true
    if next(w) then
      row.circuit_wires = w
      -- Read back only wired, filtered arms. Packed views omit their GUI details.
      if e.type == "inserter" then
        pcall(function()
          if not e.use_filters then return end
          local filters = {}
          for i = 1,e.filter_slot_count do
            local f = e.get_filter(i)
            if f then filters[#filters+1] = f.name end
          end
          row.filters = filters
          row.filter_mode = e.inserter_filter_mode
          row.stack_override = e.inserter_stack_size_override
        end)
      end
      local cd = circuit_detail(e)
      if cd then row.circuit = cd end
    end
  end
  -- Sample local supply lines and station aprons in compact views.
  -- A train being scheduled does not show that any cargo was discharged.
  local aprons = {}
  if "__HP_COMPACT__" == "1" then
    for _, stop in pairs(s.find_entities_filtered{area={{x0,y0},{x1,y1}},type="train-stop",force=force}) do
      if stop.valid and seen(stop) then
        -- Allow a full one-locomotive, eight-wagon consist. Bound
        -- the wider read to a strip parallel to the observed stop.
        local horizontal = (stop.direction % 8) == 4
        aprons[#aprons+1] = {x=stop.position.x, y=stop.position.y,
                              rx=horizontal and 68 or 18, ry=horizontal and 18 or 68}
        if #aprons == 12 then break end
      end
    end
  end
  local function read_lanes(e,row)
    local lanes, any = {}, false
    for li = 1, math.min(2, e.get_max_transport_line_index()) do
      local tl = e.get_transport_line(li)
      local c = {}
      for _, it in pairs(tl.get_contents()) do
        local nm = it.name
        if it.quality and it.quality ~= "normal" then nm = nm .. "@" .. it.quality end
        c[#c + 1] = {nm, it.count}
      end
      lanes[li == 1 and "left" or "right"] = c
      if #c > 0 then any = true end
    end
    row.lanes_read = true -- distinguish an observed empty belt from missing coverage
    if any then row.belt = lanes end
  end
  local player_pos = p.position
  local n_ents = 0
  local spill = {} -- visible footprints beyond the detailed network/inventory budget
  for _, e in pairs(s.find_entities_filtered{area = {{x0, y0}, {x1, y1}}}) do
    local ep = e.position
    if e.valid and seen(e) then
      local ty = e.type
      if is_solid(e) then
        local bb = e.bounding_box
        local ix0 = math.max(1, math.floor(bb.left_top.x + 0.05) - x0 + 1)
        local ix1 = math.min(W, math.ceil(bb.right_bottom.x - 0.05) - x0)
        local iy0 = math.max(1, math.floor(bb.left_top.y + 0.05) - y0 + 1)
        local iy1 = math.min(H, math.ceil(bb.right_bottom.y - 0.05) - y0)
        if ty == "cliff" and bb.orientation and bb.orientation ~= 0 then
          -- The runtime bounding box is a rotated rectangle. An unrotated
          -- raster creates imaginary passages through diagonal cliff chains.
          local cx, cy = (bb.left_top.x+bb.right_bottom.x)/2, (bb.left_top.y+bb.right_bottom.y)/2
          local hx, hy = (bb.right_bottom.x-bb.left_top.x)/2, (bb.right_bottom.y-bb.left_top.y)/2
          local theta = bb.orientation*2*math.pi
          local c, sn = math.cos(theta), math.sin(theta)
          local ux, uy = math.abs(c), math.abs(sn)
          local dx, dy = hx*ux+hy*uy, hx*uy+hy*ux
          local radius = 0.46*(ux+uy)
          for j = math.max(1,math.floor(cy-dy+0.04)-y0+1),math.min(H,math.ceil(cy+dy-0.04)-y0) do
            for i = math.max(1,math.floor(cx-dx+0.04)-x0+1),math.min(W,math.ceil(cx+dx-0.04)-x0) do
              local a,b = x0+i-0.5-cx, y0+j-0.5-cy
              if grid[j][i] == "." and math.abs(c*a+sn*b) < hx+radius and math.abs(c*b-sn*a) < hy+radius then
                grid[j][i] = "#"
              end
            end
          end
        elseif ty ~= "character" then
          for j = iy0, iy1 do for i = ix0, ix1 do
            if grid[j][i] == "." then grid[j][i] = "#" end
          end end
        end
      end
      if ty == "resource" then
        local r = res[e.name]
        if not r then r = {count = 0, amount = 0, tiles = {}}; res[e.name] = r end
        r.count = r.count + 1; r.amount = r.amount + e.amount
        r.tiles[#r.tiles + 1] = {math.floor(ep.x), math.floor(ep.y), e.amount}
      elseif ty == "tree" then
        trees[#trees + 1] = {r2(ep.x), r2(ep.y)}
        if e.surface.name == "gleba" and #named_trees < 800 and e.force.name == "neutral" then
          named_trees[#named_trees + 1] = {e.name, r2(ep.x), r2(ep.y)}
        end
        if e.to_be_deconstructed() then marked[#marked + 1] = {e.name, r2(ep.x), r2(ep.y)} end
      elseif ty == "simple-entity" then
        rocks[#rocks + 1] = {e.name, r2(ep.x), r2(ep.y)}
        if e.to_be_deconstructed() then marked[#marked + 1] = {e.name, r2(ep.x), r2(ep.y)} end
      elseif ty == "fish" then
        fish[#fish+1] = {r2(ep.x), r2(ep.y)}
      elseif ty == "corpse" or ty == "highlight-box" or ty == "particle-source" or ty == "smoke-with-trigger"
          or ty == "explosion" or ty == "flying-text" or ty == "optimized-decorative" or ty == "deconstructible-tile-proxy" then
        -- not interesting / not interactable
      elseif e.force and e.force.name == "enemy" then
        enemies[#enemies + 1] = {e.name, ty, r2(ep.x), r2(ep.y), e.is_entity_with_health and r2(e.health) or nil}
      else
        n_ents = n_ents + 1
        if n_ents <= 12000 then
          local row = {name = e.name, type = ty, pos = pos(ep)}
          if ty == "cliff" then
            local bb = e.bounding_box
            row.cliff_box = {bb.left_top.x, bb.left_top.y, bb.right_bottom.x, bb.right_bottom.y, bb.orientation or 0}
            row.solid = true
          end
          pcall(function() local q = e.quality; if q and q.name ~= "normal" then row.quality = q.name end end)
          if e.supports_direction then row.dir = e.direction end
          if e.unit_number then row.unit = e.unit_number end
          if e.force and e.force ~= force then row.force = e.force.name end
          if e.is_entity_with_health and e.health and e.max_health and e.health < e.max_health then
            row.health = r2(e.health); row.max_health = r2(e.max_health)
          end
          if ty == "entity-ghost" or ty == "tile-ghost" then row.ghost = e.ghost_name end
          pcall(function() if e.to_be_deconstructed() then row.deconstruct = true end end)
          pcall(function()
            if e.to_be_upgraded() then
              local ut, uq = e.get_upgrade_target()
              row.upgrade_to = ut and ut.name or true
              if uq and uq.name ~= "normal" then row.upgrade_quality = uq.name end
            end
          end)
          if ty == "item-entity" then row.item = stack(e.stack) end
          if ty == "character" and e.player then row.player = e.player.name end
          if ty == "assembling-machine" or ty == "furnace" or ty == "mining-drill" or ty == "lab" or ty == "boiler"
             or ty == "generator" or ty == "inserter" or ty == "rocket-silo" or ty == "radar" or ty == "pump"
             or ty == "offshore-pump" or ty == "electric-pole" or ty == "container" or ty == "logistic-container"
             or ty == "reactor" or ty == "agricultural-tower" or ty == "ammo-turret" or ty == "electric-turret"
             or ty == "roboport" then
            local st = e.status
            if st then row.status = STATUS[st] end
          end
          if ty == "assembling-machine" or ty == "furnace" or ty == "rocket-silo" then
            local ok, rec = pcall(e.get_recipe)
            if ok and rec then row.recipe = rec.name end
            -- A visible machine's completed crafts are shown in its tooltip.
            -- Keep these counters even when a large factory needs summary rows.
            if e.force == force and not row.deconstruct then
              row.products_finished = e.products_finished
            end
          end
          if ty == "solar-panel" or ty == "accumulator" or ty == "fusion-generator" or ty == "fusion-reactor" then
            row.status = STATUS[e.status or -1]
          end
          -- Only group visible equipment that belongs to the observing force.
          if e.force == force then
            local grid = e.electric_network_id
            if grid then row.electric_net = grid end
            if e.frozen then row.frozen = true end
          end
          -- A construction client needs each belt's physical identity and orientation.
          -- Serializing every individual moving stack can stall the local replay.
          if "__HP_COMPACT__" == "1" and (ty == "transport-belt" or (ty == "inserter" and n_ents > 1500))
            and math.abs(ep.x-player_pos.x)<=8 and math.abs(ep.y-player_pos.y)<=8 then
            pcall(read_wires, e, row)
            if ty == "inserter" then pcall(function() row.use_filters = e.use_filters end) end
          end
          if "__HP_COMPACT__" == "1" and (ty == "transport-belt" or ty == "splitter" or ty == "underground-belt") then
            if ty == "underground-belt" then
              row.io = e.belt_to_ground_type
              local other = e.underground_belt_neighbour
              row.pair = other and other.valid and {unit=other.unit_number,pos=pos(other.position)} or false
            end
            -- A terminal needs a witnessed downstream connection even when the
            -- moving stacks and lane diagnostics are omitted. Keep just ids.
            pcall(function()
              local outs = {}
              for _, n in pairs(e.belt_neighbours.outputs or {}) do
                if n.valid then
                  local q = n.position
                  outs[#outs + 1] = onscreen(q.x, q.y) and {unit = n.unit_number} or {off_view = true}
                end
              end
              row.belt_out = outs
              local ins = {}
              for _, n in pairs(e.belt_neighbours.inputs or {}) do
                if n.valid then
                  local q = n.position
                  ins[#ins + 1] = onscreen(q.x, q.y) and {unit=n.unit_number} or {off_view=true}
                end
              end
              row.belt_in = ins
            end)
            if e.force == force and math.abs(ep.x-player_pos.x)<=32 and math.abs(ep.y-player_pos.y)<=32 then
              pcall(read_lanes,e,row)
            elseif #aprons > 0 and e.force == force then
              for _, q in ipairs(aprons) do
                if math.abs(ep.x-q.x)<=q.rx and math.abs(ep.y-q.y)<=q.ry then
                  pcall(read_lanes,e,row)
                  break
                end
              end
            end
            ents[#ents + 1] = row
          -- Ammo counts drive supply decisions even beyond the detailed-row budget.
          -- Health and maximum health are already emitted above for all damaged entities.
          elseif n_ents > 1500 and ty ~= "ammo-turret" and ty ~= "container" and ty ~= "logistic-container" and ty ~= "furnace" and ty ~= "boiler"
              and ("__HP_COMPACT__" ~= "1" or (ty ~= "assembling-machine" and ty ~= "lab" and ty ~= "rocket-silo"
              and ty ~= "roboport" and ty ~= "cargo-landing-pad"
              and ty ~= "pipe" and ty ~= "pipe-to-ground" and ty ~= "pump"
              and ty ~= "mining-drill" and ty ~= "fluid-turret" and ty ~= "train-stop"
              and ty ~= "rail-signal" and not ROLLING[ty]
              -- Keep both copper endpoints visible for a nearby manual connection.
              and not (ty == "electric-pole" and math.abs(ep.x-player_pos.x)<=12
                and math.abs(ep.y-player_pos.y)<=12))) then
            if ty == "underground-belt" then
              pcall(function()
                row.io = e.belt_to_ground_type
                local other = e.underground_belt_neighbour
                row.pair = other and other.valid and {unit=other.unit_number,pos=pos(other.position)} or false
              end)
            end
            -- A destroyed assembler can leave its feeder holding the
            -- wrong product from a mixed belt. Preserve just the visible
            -- hand and drop position for blocked arms in compact views.
            if ty == "inserter" and row.status == "waiting_for_space_in_destination" and "__HP_COMPACT__" == "1" then
              local hs = e.held_stack
              if hs and hs.valid_for_read then
                row.hand = {hs.name, hs.count}
                row.drop = pos(e.drop_position)
              end
            end
            row.summary = true
            spill[#spill + 1] = row
          else
          if ty == "container" or ty == "logistic-container" or ty == "car" or ty == "cargo-wagon" then
            local inv = e.get_inventory(defines.inventory.chest)
            if inv and inv.valid then
              local sorting = s.name == "fulgora" or s.name == "gleba"
              row.items = contents(inv, sorting and 16 or 6)
              if inv.supports_bar() then row.usable_slots = inv.get_bar()-1 end
            end
          end
          if ty == "cargo-landing-pad" and e.force == force then
            pcall(request_observation, e, row, "request_sections")
            local inv = e.get_inventory(defines.inventory.cargo_landing_pad_main)
            if inv and inv.valid then
              row.items = contents(inv, 100)
              row.slots = #inv
              row.empty_slots = inv.count_empty_stacks(false, false)
            end
          end
          -- logistic chests / landing pad: chest kind and the requests (alt-mode / hover show the request icons)
          if ty == "logistic-container" or ty == "cargo-landing-pad" then
            pcall(function()
              if ty == "logistic-container" then
                row.logistic_mode = e.prototype.logistic_mode
                if row.logistic_mode == "storage" then
                  local f = e.storage_filter
                  if f then
                    local q = f.quality and (f.quality.name or f.quality) or "normal"
                    row.storage_filter = q ~= "normal" and {f.name.name or f.name, q} or {f.name.name or f.name}
                  end
                end
              end
              local ok, ls = pcall(e.get_logistic_sections)
              if not (ok and ls) then return end
              local rq = {}
              for _, sec in pairs(ls.sections) do
                if sec.active then
                  for i = 1, sec.filters_count do
                    local flt = sec.get_slot(i)
                    local v = flt and flt.value
                    if v and v.name and #rq < 20 then
                      local q = v.quality
                      if q then q = type(q) == "string" and q or q.name end
                      local nm = type(v.name) == "string" and v.name or v.name.name
                      rq[#rq + 1] = (q and q ~= "normal") and {nm, flt.min, q} or (q and {nm, flt.min} or {nm, flt.min, "any"})
                    end
                  end
                end
              end
              if #rq > 0 then row.requests = rq end
            end)
          end
          -- Only the machine's visible module slots, never the recipe or cargo
          -- inventory. Preserve the actual index for ordinary slot clicks.
          if (ty == "lab" or ty == "rocket-silo") and e.force == force then
            local modules = e.get_module_inventory()
            if modules and modules.valid and modules.index and #modules > 0 then
              row.modules = slots(modules)
              row.modules.index = modules.index
            end
          end
          if ty == "lab" and e.force == force then
            local input = e.get_inventory(defines.inventory.lab_input)
            if input and input.valid then row.input = contents(input, 16) end
          end
          if ty == "furnace" or ty == "assembling-machine" or ty == "mining-drill" or ty == "boiler"
             or ty == "burner-generator" or ty == "inserter" or ty == "car" or ty == "locomotive" then
            local fi = e.get_fuel_inventory()
            if fi and fi.valid then row.fuel = contents(fi, 3) end
            if ty == "furnace" or ty == "assembling-machine" then
              local oi = e.get_output_inventory()
              if oi and oi.valid and not oi.is_empty() then row.output = contents(oi, 3) end
              local ii = e.get_inventory(defines.inventory.crafter_input)
              if ii and ii.valid and not ii.is_empty() then row.input = contents(ii, 4) end
            end
          end
          -- electric poles: wire reach / supply area (shown in game when holding or hovering a pole) and
          -- the copper wires that are drawn between poles
          if ty == "electric-pole" then
            pcall(function()
              local pr, q = e.prototype, e.quality
              row.wire_reach = r2(pr.get_max_wire_distance(q))
              row.supply = r2(pr.get_supply_area_distance(q))
              local wires = {}
              local cn = e.get_wire_connector(defines.wire_connector_id.pole_copper, false)
              if cn then
                for _, w in pairs(cn.connections) do
                  local o = w.target and w.target.owner
                  if o and o.valid then wires[#wires + 1] = {unit = o.unit_number, name = o.name, pos = pos(o.position)} end
                end
              end
              row.wires = wires
            end)
          end
          -- roboports: logistic / construction area (drawn when hovering or holding one), the robots and repair
          -- packs inside (roboport GUI), and which logistic network it belongs to (roboport GUI network panel)
          if ty == "roboport" then
            pcall(function()
              local c = e.logistic_cell
              if not c then return end
              row.logistic_radius = r2(c.logistic_radius)
              row.construction_radius = r2(c.construction_radius)
              row.robots_in = contents(e.get_inventory(defines.inventory.roboport_robot), 10)
              row.repair_in = contents(e.get_inventory(defines.inventory.roboport_material), 10)
              row.charging = c.charging_robot_count
              row.waiting_to_charge = c.to_charge_robot_count
              local nb = {}
              for _, o in pairs(c.neighbours or {}) do
                local ow = o.owner
                if ow and ow.valid then nb[#nb + 1] = {unit = ow.unit_number, name = ow.name, pos = pos(ow.position)} end
              end
              row.cell_links = nb
              local net = c.logistic_network
              if net and net.valid then
                row.logistic_net = net.network_id
                if not log_nets[net.network_id] then
                  local n = {id = net.network_id,
                             logistic_robots = {available = net.available_logistic_robots, total = net.all_logistic_robots},
                             construction_robots = {available = net.available_construction_robots, total = net.all_construction_robots},
                             roboports = {}}
                  -- robots of the whole network by kind (incl. quality): flying ones + the ones docked in roboports
                  local kinds, flying = {}, 0
                  local function add(k, q, c)
                    if q and q ~= "normal" then k = k .. "@" .. q end
                    kinds[k] = (kinds[k] or 0) + c
                  end
                  for _, rb in pairs(net.robots or {}) do
                    if rb.valid then add(rb.name, rb.quality and rb.quality.name, 1); flying = flying + 1 end
                  end
                  for _, cell in pairs(net.cells or {}) do
                    local ow = cell.owner
                    if ow and ow.valid then
                      n.roboports[#n.roboports + 1] = {unit = ow.unit_number, name = ow.name, pos = pos(ow.position),
                                                       mobile = cell.mobile or nil}
                      if ow.type == "roboport" then
                        local inv = ow.get_inventory(defines.inventory.roboport_robot)
                        if inv and inv.valid then
                          for _, it in pairs(inv.get_contents()) do add(it.name, it.quality, it.count) end
                        end
                      end
                    end
                  end
                  local kl = {}
                  for k, c in pairs(kinds) do kl[#kl + 1] = {k, c} end
                  table.sort(kl, function(a, b) return a[1] < b[1] end)
                  n.robots_by_kind = kl
                  n.flying = flying
                  log_nets[net.network_id] = n
                end
              else
                row.logistic_net = false
              end
            end)
          end
          -- turrets: what the tooltip / range overlay shows (range, dead zone, firing arc, rate of fire incl.
          -- research bonus, ammo kinds, energy / fluid per shot) and where the barrel points
          if ty == "ammo-turret" or ty == "electric-turret" or ty == "fluid-turret" or ty == "artillery-turret" then
            pcall(function()
              local ap = e.prototype.attack_parameters
              if not ap then return end
              local f = e.force
              local cats = ap.ammo_categories or {}
              local a = {kind = ap.type, range = r2(ap.range), min_range = r2(ap.min_range or 0),
                         arc = r2(ap.turn_range or 1), cooldown = r2(ap.cooldown), range_mode = ap.range_mode,
                         ammo = cats, damage_modifier = r2(ap.damage_modifier or 1)}
              local speed, dmg = 0, 0
              for _, c in pairs(cats) do
                pcall(function() speed = math.max(speed, f.get_gun_speed_modifier(c)) end)
                pcall(function() dmg = math.max(dmg, f.get_ammo_damage_modifier(c)) end)
              end
              pcall(function() dmg = dmg + f.get_turret_attack_modifier(e.name) end)
              a.speed_bonus = r2(speed); a.damage_bonus = r2(dmg)
              a.shots_per_s = r2(60 / math.max(ap.cooldown, 1) * (1 + speed))
              local q = e.quality
              local rm = (q and q.range_multiplier) or 1
              if rm ~= 1 then a.quality_range_multiplier = r2(rm) end
              pcall(function() a.max_health = r2(e.max_health) end)
              if ty == "artillery-turret" then
                -- quality range multiplier is applied to artillery here (checked against the in-game tooltip)
                pcall(function()
                  a.range_bonus = r2(f.artillery_range_modifier)
                  a.range = r2(ap.range * rm * (1 + f.artillery_range_modifier))
                end)
              end
              local at = ap.ammo_type
              if at and at.energy_consumption and at.energy_consumption > 0 then a.energy_per_shot = at.energy_consumption end
              if ap.fluid_consumption then a.fluid_per_shot = r2(ap.fluid_consumption) end
              if ap.fluids then
                local fl = {}
                for _, x in pairs(ap.fluids) do fl[#fl + 1] = {x.type, r2(x.damage_modifier or 1)} end
                a.fluids = fl
              end
              a.aim = r2(e.orientation or 0)                           -- 0 = north, 0.25 = east (barrel direction)
              pcall(function()                                         -- not available on artillery
                local t = e.shooting_target
                if t and t.valid then a.target = {name = t.name, pos = pos(t.position)} end
              end)
              row.attack = a
            end)
          end
          -- heat connections (heat pipes / reactors / heat exchangers / heating towers ...): the game draws the
          -- heat connection patches on the entity sprite. heat_ports: at = tile inside, to = tile it must meet,
          -- connected = entity attached there; heat pipes just list their attached neighbours (heat_links)
          if ty == "heat-pipe" or ty == "reactor" or ty == "boiler" or ty == "heat-interface" then
            pcall(function()
              local pr = e.prototype
              local hb = pr.heat_buffer_prototype or pr.heat_energy_source_prototype
              if not hb or not hb.connections then return end
              local nbs = {}
              for _, n in pairs(e.heat_neighbours or {}) do if n.valid then nbs[#nbs + 1] = n end end
              if ty == "heat-pipe" then
                local l = {}
                for _, n in pairs(nbs) do l[#l + 1] = {name = n.name, pos = pos(n.position)} end
                row.heat_links = l
                return
              end
              local d = e.supports_direction and e.direction or 0
              local function rot(x, y)
                for _ = 1, math.floor(d / 4) % 4 do x, y = -y, x end
                return x, y
              end
              local DV = {[0] = {0, -1}, [4] = {1, 0}, [8] = {0, 1}, [12] = {-1, 0}}
              local ports = {}
              for _, c in pairs(hb.connections) do
                local cx, cy = c.position.x or c.position[1], c.position.y or c.position[2]
                cx, cy = rot(cx, cy)
                local dv = DV[(c.direction + d) % 16] or {0, -1}
                local ax, ay = ep.x + cx, ep.y + cy
                local tx, ty2 = ax + dv[1], ay + dv[2]
                local hit = false
                for _, n in pairs(nbs) do
                  local bb = n.bounding_box
                  if tx > bb.left_top.x and tx < bb.right_bottom.x and ty2 > bb.left_top.y and ty2 < bb.right_bottom.y then
                    hit = {name = n.name, pos = pos(n.position)}
                  end
                end
                ports[#ports + 1] = {at = {r2(ax), r2(ay)}, to = {r2(tx), r2(ty2)}, connected = hit}
              end
              if #ports > 0 then row.heat_ports = ports end
            end)
          end
          -- fluid connection points (drawn as arrows in game when hovering / placing):
          -- at = tile inside the entity, to = tile outside it must meet, connected = what is attached there
          if ty ~= "pipe" and ty ~= "pipe-to-ground" and (e.fluids_count or 0) > 0 then
            local ports = {}
            for fi = 1, math.max(1, e.fluids_count) do
              pcall(function()
                for _, c in pairs(e.get_fluid_box_pipe_connections(fi)) do
                  local t = c.target
                  ports[#ports + 1] = {at = pos(c.position), to = c.target_position and pos(c.target_position) or nil,
                                       flow = c.flow_direction, kind = c.connection_type, box = fi,
                                       connected = (t and t.valid) and {name = t.name, pos = pos(t.position)} or false}
                end
              end)
            end
            if #ports > 0 then row.ports = ports end
          end
          -- plain pipes: which sides join a neighbour (the pipe sprite shows exactly these arms)
          if ty == "pipe" then
            pcall(function()
              local l = {}
              for _, c in pairs(e.get_fluid_box_pipe_connections(1)) do
                local t = c.target
                if t and t.valid and c.target_position then
                  local dx, dy = c.target_position.x - c.position.x, c.target_position.y - c.position.y
                  local side = math.abs(dx) > math.abs(dy) and (dx > 0 and "E" or "W") or (dy > 0 and "S" or "N")
                  l[side] = {name = t.name, pos = pos(t.position), unit = t.unit_number}
                end
              end
              row.links = l
            end)
          end
          if (e.fluids_count or 0) > 0 then fluid_ents[#fluid_ents + 1] = {e, row} end
          pcall(read_wires, e, row)
          if ty == "inserter" then pcall(function() row.use_filters = e.use_filters end) end
          -- display panels: what the panel shows in the world (text/icon), and whether it is on the map
          if ty == "display-panel" then
            pcall(function()
              row.display = {text = e.display_panel_text, icon = sigtxt(e.display_panel_icon),
                             always_show = e.display_panel_always_show, show_in_chart = e.display_panel_show_in_chart}
            end)
          end
          -- belts: what feeds this belt and where it delivers (the game draws belts joined / turned / side-loaded)
          if BELT_TYPES[ty] then
            belt_ents[#belt_ents + 1] = {e, row}
            pcall(function()
              local nb = e.belt_neighbours
              local function ref(n)
                local r = {unit = n.unit_number, name = n.name, pos = pos(n.position)}
                if not onscreen(n.position.x, n.position.y) then r = {off_view = true} end
                return r
              end
              local ins, outs = {}, {}
              for _, n in pairs(nb.inputs or {}) do
                if n.valid then
                  local r = ref(n)
                  -- fed from the side: the feeder points across this (straight) belt -> it fills one lane only
                  if ((ty == "transport-belt" and e.belt_shape == "straight") or ty == "underground-belt") and n.supports_direction
                     and (n.direction - e.direction) % 8 == 4 then
                    r.side = ((n.direction - e.direction) % 16 == 4) and "left_lane" or "right_lane"
                  end
                  ins[#ins + 1] = r
                end
              end
              for _, n in pairs(nb.outputs or {}) do if n.valid then outs[#outs + 1] = ref(n) end end
              row.belt_in = ins; row.belt_out = outs
              -- per lane of THIS belt (left / right, looking along its direction): which feeder supplies it and
              -- from which of the feeder's lanes.  Straight / turn feed keeps lanes (left->left, right->right);
              -- a side feed squeezes both lanes of the feeder into the one lane on its side.
              local lane_in = {left = {}, right = {}}
              for _, r in ipairs(ins) do
                if r.side == "left_lane" then lane_in.left[#lane_in.left + 1] = {from = r.pos or "off_view", lanes = "both"}
                elseif r.side == "right_lane" then lane_in.right[#lane_in.right + 1] = {from = r.pos or "off_view", lanes = "both"}
                else
                  lane_in.left[#lane_in.left + 1] = {from = r.pos or "off_view", lanes = "left"}
                  lane_in.right[#lane_in.right + 1] = {from = r.pos or "off_view", lanes = "right"}
                end
              end
              if #ins > 0 then row.lane_in = lane_in end
              if ty == "transport-belt" then row.shape = e.belt_shape end   -- straight / left / right (turn)
            end)
            if ty == "splitter" then
              pcall(function()
                row.input_priority = e.splitter_input_priority; row.output_priority = e.splitter_output_priority
                local f = e.splitter_filter; if f then row.filter = f.name end
              end)
            end
            if ty == "linked-belt" then
              pcall(function()
                row.io = e.linked_belt_type
                local n = e.linked_belt_neighbour
                row.pair = (n and n.valid) and {unit = n.unit_number, pos = pos(n.position)} or false
              end)
            end
          end
          -- underground pairing (the game highlights the other end when hovering)
          if ty == "underground-belt" then
            pcall(function()
              row.io = e.belt_to_ground_type                       -- "input" / "output"
              local n = e.underground_belt_neighbour
              row.pair = (n and n.valid) and {unit = n.unit_number, pos = pos(n.position)} or false
            end)
          end
          if ty == "pipe-to-ground" then
            -- direction points at the above-ground connection; the underground side is the opposite one
            pcall(function()
              local dv = ({[0] = {0, -1}, [4] = {1, 0}, [8] = {0, 1}, [12] = {-1, 0}})[e.direction] or {0, -1}
              local under, above = nil, {}
              for _, group in pairs(e.fluidbox_neighbours or {}) do
                for _, n in pairs(type(group) == "table" and group or {}) do
                  if n.valid then
                    local dx, dy = n.position.x - ep.x, n.position.y - ep.y
                    local r = {unit = n.unit_number, name = n.name, pos = pos(n.position)}
                    if dx * dv[1] + dy * dv[2] < 0 then under = r else above[#above + 1] = r end
                  end
                end
              end
              row.pair = under or false                            -- false = underground end not connected
              if #above > 0 then row.above = above end
            end)
          end
          if ty == "transport-belt" or ty == "underground-belt" or ty == "splitter" then
            row.status = nil
            -- lane 1 = left, lane 2 = right (relative to the belt direction); every item kind on each lane
            read_lanes(e,row)
          end
          if ty == "ammo-turret" then        -- ammo icon in alt-mode, count in the tooltip
            local ai = e.get_inventory(defines.inventory.turret_ammo)
            if ai and ai.valid and not ai.is_empty() then row.ammo = contents(ai, 2) end
          end
          if ty == "inserter" then           -- the item is drawn in the inserter's hand
            local hs = e.held_stack
            if hs and hs.valid_for_read then row.hand = {hs.name, hs.count} end
            -- pickup / drop spots (shown in game when hovering the inserter)
            pcall(function() row.pickup = pos(e.pickup_position); row.drop = pos(e.drop_position) end)
          end
          if ty == "pipe" or ty == "storage-tank" or ty == "pipe-to-ground" or ty == "offshore-pump"
             or ty == "boiler" or ty == "generator" or ty == "thruster" or ty == "fluid-turret"
             or (ty == "assembling-machine" and e.fluids_count > 0) then
            local fl = {}
            for fname, amt in pairs(e.get_fluid_contents()) do fl[#fl + 1] = {fname, r2(amt)} end
            if #fl > 0 then row.fluid = fl end
          end
          -- planets (Space Age): heat / freezing / plants / agricultural tower contents
          if ty == "reactor" or ty == "heat-pipe" or ty == "assembling-machine" or ty == "furnace" or ty == "mining-drill"
             or ty == "inserter" or ty == "lab" or ty == "boiler" or ty == "agricultural-tower" or ty == "pump"
             or ty == "offshore-pump" or ty == "transport-belt" or ty == "heat-interface" then
            pcall(function()
              local t = e.temperature
              if t then row.temp = r2(t) end
              if e.frozen then row.frozen = true end
            end)
          end
          if ty == "reactor" then
            pcall(function() local fi = e.get_fuel_inventory(); if fi and not fi.is_empty() then row.fuel = contents(fi, 3) end end)
          end
          if ty == "plant" then pcall(function() row.grown_in = math.max(0, e.tick_grown - game.tick) end) end
          if ty == "agricultural-tower" then
            pcall(function()
              local ii = e.get_inventory(defines.inventory.agricultural_tower_input)
              if ii and not ii.is_empty() then row.input = contents(ii, 4) end
              local oi = e.get_inventory(defines.inventory.agricultural_tower_output)
              if oi and not oi.is_empty() then row.output = contents(oi, 4) end
            end)
          end
          if ty == "lightning-attractor" or ty == "accumulator" then pcall(function() row.energy = math.floor(e.energy) end) end
          if ty == "furnace" or ty == "mining-drill" then
            pcall(function()
              if (e.fluids_count or 0) > 0 then
                local fl = {}
                for fname, amt in pairs(e.get_fluid_contents()) do fl[#fl + 1] = {fname, r2(amt)} end
                if #fl > 0 then row.fluid = fl end
              end
            end)
          end
          if ty == "rocket-silo" then
            row.parts = e.rocket_parts; row.silo_status = SILO[e.rocket_silo_status]
            if e.force == force then
              -- Workshop inputs visible to the crew, separate from the payload GUI.
              local input = e.get_inventory(defines.inventory.crafter_input)
              if input and input.valid then row.input = contents(input, 4) end
              pcall(platform_orders, e, row)
            end
          end
          -- rails: which rail continues at each end (front/back) for each turn (l/s/r) - the track as drawn
          if RAIL_TYPES[ty] then
            rail_ents[#rail_ents + 1] = {e, row}
            pcall(function()
              local links = {}
              for dn, d in pairs({front = defines.rail_direction.front, back = defines.rail_direction.back}) do
                local l = {}
                for cn, c in pairs({l = defines.rail_connection_direction.left, s = defines.rail_connection_direction.straight,
                                    r = defines.rail_connection_direction.right}) do
                  local o = e.get_connected_rail{rail_direction = d, rail_connection_direction = c}
                  if o and o.valid then l[cn] = onscreen(o.position.x, o.position.y) and o.unit_number or "off_view" end
                end
                if next(l) then links[dn] = l end
              end
              row.links = links
              local ly = e.get_rail_end(defines.rail_direction.front).location.rail_layer
              if ly and ly ~= 0 then row.layer = "elevated" end
            end)
          end
          -- signals: colour shown on the signal + the rail it is attached to
          if ty == "rail-signal" or ty == "rail-chain-signal" then
            pcall(function()
              sig_rows[e.unit_number] = row
              row.signal = SIGSTATE[e.signal_state]
              if ty == "rail-chain-signal" then row.chain = CHAINSTATE[e.chain_signal_state] end
              -- the colour a player sees on it (chain signal: own block, then its exit signals)
              local SH = {open = "green", closed = "red", reserved = "yellow", reserved_by_circuit_network = "red"}
              local shows = SH[row.signal] or row.signal
              if row.chain and row.signal == "open" then
                shows = ({all_open = "green", partially_open = "blue", none_open = "red"})[row.chain] or shows
              end
              row.shows = shows
              local rr = {}
              for _, r in pairs(e.get_connected_rails()) do rr[#rr + 1] = r.unit_number end
              row.rails = rr
            end)
          end
          -- train stops: name (alt mode), colour, train limit, the rail + direction trains stop in
          if ty == "train-stop" then
            pcall(function()
              row.station = e.backer_name
              local c = e.color; if c then row.color = {r2(c.r), r2(c.g), r2(c.b)} end
              local lim = e.trains_limit
              if lim and lim < 4294967295 then row.trains_limit = lim end
              row.trains_count = e.trains_count
              local cr = e.connected_rail
              if cr and cr.valid then
                row.rail = cr.unit_number
                row.rail_dir = e.connected_rail_direction == defines.rail_direction.front and "front" or "back"
              end
              local stt = e.get_stopped_train(); if stt and stt.valid then row.stopped_train = stt.id end
            end)
          end
          -- rolling stock: which way it faces (orientation 0 = north, 0.25 = east), name, colour, signed speed
          if ROLLING[ty] then
            pcall(function()
              local o = e.orientation or 0
              row.orientation = r2(o); row.facing = COMPASS[math.floor(o * 16 + 0.5) % 16 + 1]
              row.speed = r2((e.speed or 0) * 60 * 3.6)
              if ty == "locomotive" then
                row.label = e.backer_name
                local c = e.color; if c then row.color = {r2(c.r), r2(c.g), r2(c.b)} end
                local tr = e.train
                if tr then
                  for _, m in pairs(tr.locomotives.front_movers) do if m == e then row.moves = "with_train_front" end end
                  for _, m in pairs(tr.locomotives.back_movers) do if m == e then row.moves = "with_train_back" end end
                end
              end
            end)
          end
          if (ty == "locomotive" or ty == "cargo-wagon" or ty == "fluid-wagon") and e.train then
            row.train_id = e.train.id
            if not train_seen[e.train.id] and #trains < 10 then
              train_seen[e.train.id] = true
              local okt, ti = pcall(train_info, e.train)
              if okt and ti then trains[#trains + 1] = ti end
            end
          end
          if ty == "car" or ty == "spider-vehicle" then
            pcall(function()
              local lb = e.entity_label; if lb and lb ~= "" then row.label = lb end
              local c = e.color; if c then row.color = {r2(c.r), r2(c.g), r2(c.b)} end
              local dr = e.get_driver(); if dr and dr.valid then row.driver = dr.player and dr.player.name or dr.name end
              local ps = e.get_passenger(); if ps and ps.valid then row.passenger = ps.player and ps.player.name or ps.name end
              row.health = r2(e.health); row.max_health = r2(e.max_health)
              -- the body is drawn (and hovered) above the ground position: runtime selection box
              local sb = e.selection_box
              row.sel = {r2(sb.left_top.x), r2(sb.left_top.y), r2(sb.right_bottom.x), r2(sb.right_bottom.y)}
            end)
            row.speed = r2((e.speed or 0) * 60 * 3.6); row.orientation = r2(e.orientation or 0)
            local fi = e.get_fuel_inventory and e.get_fuel_inventory()
            if fi and fi.valid then row.fuel = contents(fi, 3) end
          end
          ents[#ents + 1] = row
          end
        end
      end
    end
  end
  -- A machine can have separate inlet/outlet boxes. Merge only observed
  -- physical connections between the two specific box indices. Keep the
  -- single fluid_net shorthand for entities that touch just one network.
  local fluid_networks = nil
  pcall(function()
    if #fluid_ents == 0 then return end
    local idx, par, nodes = {}, {}, {}
    local function find(i) while par[i] ~= i do par[i] = par[par[i]]; i = par[i] end return i end
    for _, fe in ipairs(fluid_ents) do
      local ids = {}
      local e = fe[1]
      if e.unit_number then idx[e.unit_number] = ids end
      for box = 1, e.fluids_count do
        local i = #nodes + 1
        nodes[i] = {entity = e, row = fe[2], box = box}
        ids[box], par[i] = i, i
      end
    end
    for i, v in ipairs(nodes) do
      local ok = pcall(function()
        for _, edge in pairs(v.entity.get_fluid_box_neighbours(v.box)) do
          local n = edge.entity
          if n and n.valid then
            local ids = idx[n.unit_number]
            local j = ids and ids[edge.index]
            if j then par[find(j)] = find(i)
            elseif not onscreen(n.position.x, n.position.y) then v.outside = true
            else v.unknown = true end
          end
        end
      end)
      if not ok then v.unknown = true end
    end
    local nid, nets, seen, related = {}, {}, {}, {}
    for i, v in ipairs(nodes) do
      local r = find(i)
      if not nid[r] then
        nets[#nets + 1] = {id = #nets + 1, members = 0, boxes = 0, fluids = {}}
        nid[r], seen[r] = #nets, {}
      end
      local net, row = nets[nid[r]], v.row
      net.boxes = net.boxes + 1
      -- Expose the game's pipeline extent even when the ends of the
      -- pipe are outside the local view. A full pipe can be disabled.
      if not net.extent and (row.type == "pipe" or row.type == "pipe-to-ground") then
        pcall(function()
          if v.entity.has_fluid_segment(v.box) then
            local bounds = v.entity.get_fluid_segment_extent_bounding_box(v.box)
            local a, b = bounds.left_top, bounds.right_bottom
            net.extent = {a.x, a.y, b.x, b.y}
          end
        end)
      end
      if not seen[r][row] then
        seen[r][row] = true
        net.members = net.members + 1
      end
      local ids = related[row] or {}
      related[row], ids[v.box] = ids, net.id
      local ok, f = pcall(function() return v.entity.get_fluid(v.box) end)
      if ok and f and f.name and f.amount > 0 then net.fluids[f.name] = true end
      if not ok or v.unknown then net.incomplete = true end
      if row.type == "pipe" then
        local nl = 0
        for _ in pairs(row.links or {}) do nl = nl + 1 end
        if nl <= 1 then
          net.dead_ends = net.dead_ends or {}
          net.dead_ends[#net.dead_ends + 1] = {pos = row.pos, side = "pipe"}
        end
      else
        for _, pt in pairs(row.ports or {}) do
          if pt.box == v.box and pt.connected then
            net.io = net.io or {}
            net.io[#net.io + 1] = {name = row.name, unit = row.unit, pos = row.pos, at = pt.at, flow = pt.flow,
                                  box = pt.box, via = pt.connected.pos}
          end
        end
        if row.type == "pipe-to-ground" and (row.pair == false or not row.above) then
          net.dead_ends = net.dead_ends or {}
          net.dead_ends[#net.dead_ends + 1] = {pos = row.pos, side = row.pair == false and "underground" or "above"}
        end
      end
      if v.outside then net.off_screen = net.off_screen or {}; net.off_screen[#net.off_screen + 1] = row.pos end
    end
    for row, ids in pairs(related) do
      local one = ids[1]
      for _, id in ipairs(ids) do if id ~= one then one = nil; break end end
      row.fluid_net = one
      if #ids > 1 then row.fluid_nets = ids end
    end
    fluid_networks = {}
    for _, n in ipairs(nets) do
      local fl = {}
      for k in pairs(n.fluids) do fl[#fl + 1] = k end
      table.sort(fl)
      if #fl > 1 then n.mixed = true end
      n.fluids = fl
      fluid_networks[#fluid_networks + 1] = n
    end
  end)
  -- belt lines on screen: belts joined by input/output (an underground pair counts as joined).
  -- starts = nothing feeds it, ends = it delivers nowhere (items pile up there), off_screen = runs on past the edge
  local belt_lines = nil
  pcall(function()
    if #belt_ents == 0 then return end
    local idx, par = {}, {}
    for i, be in ipairs(belt_ents) do idx[be[1].unit_number] = i; par[i] = i end
    local function find(i) while par[i] ~= i do par[i] = par[par[i]]; i = par[i] end return i end
    local function join(i, n) local j = n and n.valid and idx[n.unit_number]; if j then par[find(j)] = find(i) end end
    for i, be in ipairs(belt_ents) do
      pcall(function()
        local nb = be[1].belt_neighbours
        for _, n in pairs(nb.outputs or {}) do join(i, n) end
        for _, n in pairs(nb.inputs or {}) do join(i, n) end
      end)
      pcall(function() if be[1].type == "underground-belt" then join(i, be[1].underground_belt_neighbour) end end)
      pcall(function() if be[1].type == "linked-belt" then join(i, be[1].linked_belt_neighbour) end end)
    end
    local lid, lines = {}, {}
    for i, be in ipairs(belt_ents) do
      local r = find(i)
      if not lid[r] then lines[#lines + 1] = {id = #lines + 1, members = 0, starts = {}, ends = {}}; lid[r] = #lines end
      local l = lines[lid[r]]
      local row = be[2]
      l.members = l.members + 1
      row.belt_line = l.id
      local paired = row.type == "underground-belt" and row.pair
      local offin, offout = false, false
      for _, x in pairs(row.belt_in or {}) do if x.off_view then offin = true end end
      for _, x in pairs(row.belt_out or {}) do if x.off_view then offout = true end end
      if offin or offout then l.off_screen = l.off_screen or {}; l.off_screen[#l.off_screen + 1] = row.pos end
      -- an underground entrance delivers into its exit (not listed as a belt output)
      if #(row.belt_in or {}) == 0 and not (paired and row.io == "output") then l.starts[#l.starts + 1] = row.pos end
      if #(row.belt_out or {}) == 0 and not (paired and row.io == "input") then l.ends[#l.ends + 1] = row.pos end
    end
    belt_lines = lines
  end)
  -- rail segments (track between signals, as the game splits it) and blocks (segments joined without
  -- signals - what the block colouring shows when holding a signal).  Only visible rails/ends are named.
  local rail_segments, rail_blocks = nil, nil
  pcall(function()
    if #rail_ents == 0 then return end
    local seg_of, segs = {}, {}
    local function sref(x)
      if not (x and x.valid) then return nil end
      local v = {unit = x.unit_number, name = x.name}
      if onscreen(x.position.x, x.position.y) then v.pos = pos(x.position) else v.off_view = true end
      return v
    end
    for _, er in ipairs(rail_ents) do
      local e, row = er[1], er[2]
      if not seg_of[e.unit_number] and #segs < 200 then
        local id = #segs + 1
        local sg = {id = id, rails = {}, length = e.get_rail_segment_length(), ends = {}, rep = e}
        for _, r in pairs(e.get_rail_segment_rails(defines.rail_direction.front)) do
          seg_of[r.unit_number] = id
          if onscreen(r.position.x, r.position.y) then sg.rails[#sg.rails + 1] = r.unit_number end
        end
        seg_of[e.unit_number] = id
        for dn, d in pairs({front = defines.rail_direction.front, back = defines.rail_direction.back}) do
          local er2, edir = e.get_rail_segment_end(d)
          local en = {side = dn}
          if onscreen(er2.position.x, er2.position.y) then
            en.rail = er2.unit_number; en.rail_dir = edir == 0 and "front" or "back"
          else en.off_view = true end
          en.signal_in = sref(e.get_rail_segment_signal(d, true))     -- trains entering the segment here pass it
          en.signal_out = sref(e.get_rail_segment_signal(d, false))   -- trains leaving the segment here pass it
          pcall(function() local st = e.get_rail_segment_stop(d); if st and st.valid then en.stop = st.backer_name end end)
          -- segments on the other side of this end (several at a junction)
          local nb = {}
          for _, c in pairs({0, 1, 2}) do
            local o = er2.get_connected_rail{rail_direction = edir, rail_connection_direction = c}
            if o and o.valid then nb[#nb + 1] = o end
          end
          en._nb = nb
          sg.ends[#sg.ends + 1] = en
        end
        segs[id] = sg
      end
      row.seg = seg_of[e.unit_number]
    end
    -- neighbours across each end (only segments that have a visible rail get an id)
    for _, sg in ipairs(segs) do
      for _, en in ipairs(sg.ends) do
        local ids = {}
        for _, o in pairs(en._nb) do
          local sid = seg_of[o.unit_number]
          if sid then ids[#ids + 1] = sid elseif onscreen(o.position.x, o.position.y) then ids[#ids + 1] = "?" else ids[#ids + 1] = "off_view" end
        end
        en._nb = nil
        if #ids > 0 then en.to_segments = ids end
        -- the signal row says which way it controls: from segment -> into segment
        -- a signal at a junction guards several segments: collect all of them
        local function gov(sref_, from, to)
          local r = sref_ and sig_rows[sref_.unit]
          if not r then return end
          local c = r.controls
          if not c then r.controls = {from_segment = from, to_segment = to}; return end
          local function add(k, x)
            local cur = c[k]
            if type(cur) ~= "table" then cur = {cur} end
            for _, v in ipairs(type(x) == "table" and x or {x}) do
              local dup = false
              for _, w in ipairs(cur) do if w == v then dup = true end end
              if not dup then cur[#cur + 1] = v end
            end
            c[k] = (#cur == 1) and cur[1] or cur
          end
          add("from_segment", from); add("to_segment", to)
        end
        local other = (#ids == 1) and ids[1] or ids
        gov(en.signal_out, sg.id, other)
        gov(en.signal_in, other, sg.id)
      end
    end
    -- blocks: union segments whose rails are in the same rail block
    local blk = {}
    for i = 1, #segs do blk[i] = i end
    local function find(i) while blk[i] ~= i do i = blk[i] end return i end
    if #segs <= 120 then
      for i = 1, #segs do for j = i + 1, #segs do
        if find(i) ~= find(j) and segs[i].rep.is_rail_in_same_rail_block_as(segs[j].rep) then blk[find(j)] = find(i) end
      end end
    end
    local bid, blocks = {}, {}
    rail_segments = {}
    for i, sg in ipairs(segs) do
      local r = find(i)
      if not bid[r] then
        blocks[#blocks + 1] = {id = #blocks + 1, segments = {}, occupied = false}
        bid[r] = #blocks
      end
      local b = blocks[bid[r]]
      b.segments[#b.segments + 1] = i
      sg.block = b.id
      pcall(function() if sg.rep.trains_in_block > 0 then b.occupied = true end end)
      sg.rep = nil
      rail_segments[#rail_segments + 1] = sg
    end
    rail_blocks = blocks
  end)
  -- The detail list is sampled. Keep a separate occupancy layer in dense
  -- views so unused land can still be distinguished from unlisted ore.
  -- Only reuse visible, already enumerated resource positions.
  local resource_grid
  for _, r in pairs(res) do
    if #r.tiles > 400 then
      local marks = {}
      for j = 1, H do
        local line = {}
        for i = 1, W do line[i] = grid[j][i] == "?" and "?" or "." end
        marks[j] = line
      end
      for _, rr in pairs(res) do
        for _, t in ipairs(rr.tiles) do
          local i, j = t[1]-x0+1, t[2]-y0+1
          if marks[j] and marks[j][i] == "." then marks[j][i] = "R" end
        end
      end
      resource_grid = {}
      for j = 1, H do resource_grid[j] = table.concat(marks[j]) end
      break
    end
  end
  -- resources: summarise per name; tile list capped
  local resl = {}
  for name, r in pairs(res) do
    local tl = r.tiles
    -- Empty outskirts have room for a larger local ore list. The nearest
    -- 400 tiles of a working field can all be covered by the old drills.
    -- Keep the occupancy layer and the tighter cap in dense factory views.
    local limit = n_ents < 1800 and 1600 or 400
    if #tl > limit then
      -- Keep the nearest visible tiles. The others stay marked as occupied.
      local px, py = p.position.x, p.position.y
      table.sort(tl, function(a, b) return (a[1]-px)^2 + (a[2]-py)^2 < (b[1]-px)^2 + (b[2]-py)^2 end)
      local keep = {}
      for i = 1, limit do keep[i] = tl[i] end
      tl = keep
    end
    resl[#resl + 1] = {name = name, count = r.count, amount = r.amount, tiles = tl}
  end
  local rows = {}
  for j = 1, H do rows[j] = table.concat(grid[j]) end
  if #trees > 800 then local k = {} for i = 1, 800 do k[i] = trees[i] end; trees = k end
  local tn = {}
  for name, cnt in pairs(tile_names) do tn[#tn + 1] = {name, cnt} end
  dense_ground = not s.platform and n_ents > 3600
  -- Large late-game frames contain 10k+ entities. Replaying the next
  -- frame before the last was encoded can delay even walking receipts.
  -- Keep the position, alert and inventory clocks independent below.
  ground_period = n_ents > 8000 and 120 or n_ents > 5600 and 90 or dense_ground and 60 or 30
  out("view", {surface = s.name, surface_kind = surface_kind(s), trains = trains,
               rail_segments = rail_segments, rail_blocks = rail_blocks, fluid_networks = fluid_networks, belt_lines = belt_lines,
               logistic_networks = (function() local l = {} for _, n in pairs(log_nets) do l[#l + 1] = n end return #l > 0 and l or nil end)(),
               circuit_networks = (function() local l = {} for _, n in pairs(circ_nets) do l[#l + 1] = n end return #l > 0 and l or nil end)(),
               origin = {x0, y0}, size = {W, H}, grid = rows, chunks = vlist,
               territory = territory, territory_checked = territory_checked,
               entities = ents, entities_total = n_ents, trees = trees, rocks = rocks, fish = fish, enemies = enemies,
               named_trees = #named_trees > 0 and named_trees or nil,
               entities_extra = #spill > 0 and spill or nil,
               marked_for_deconstruction = #marked > 0 and marked or nil,
               resources = resl, resource_grid = resource_grid, blocking_tiles = tn, fluid_grid = fluid_grid, fluid_legend = fluid_legend,
               ground = ground, ground_legend = ground_legend})
end

-- --------------------------------------------------------------------- radar live coverage
local VISION_TYPES, EXPLORER_TYPES = nil, nil
local function radar_surface(p, s, limit)
  local force = p.force
  -- which own entities give the force sight (shown as info only: the live chunks below come straight
  -- from the game's own visibility, whatever provides it - radar, landing pad, spidertron, team mates ...)
  if not VISION_TYPES then
    VISION_TYPES, EXPLORER_TYPES = {}, {}
    local seen = {}
    for _, pr in pairs(prototypes.entity) do
      local ok, v = pcall(pr.get_max_distance_of_nearby_sector_revealed)
      if ok and v and v > 0 and not seen[pr.type] then seen[pr.type] = true; VISION_TYPES[#VISION_TYPES + 1] = pr.type end
      local ok2, v2 = pcall(function() return pr.chunk_exploration_radius end)
      if ok2 and v2 and v2 > 0 and not seen[pr.type] then seen[pr.type] = true; EXPLORER_TYPES[#EXPLORER_TYPES + 1] = pr.type end
    end
  end
  local sources = {}
  local function src(r, extra)
    local cx, cy = chunk_of(r.position.x, r.position.y)
    -- a human only knows about own things that are on the charted map
    if #sources >= 100 or not force.is_chunk_charted(s, {cx, cy}) then return end
    local row = {name = r.name, unit = r.unit_number, pos = pos(r.position)}
    for k, v in pairs(extra) do row[k] = v end
    sources[#sources + 1] = row
  end
  for _, r in pairs(s.find_entities_filtered{type = VISION_TYPES, force = force}) do
    local ex = {radius_chunks = r.prototype.get_max_distance_of_nearby_sector_revealed()}
    pcall(function() if r.type == "radar" and r.status ~= defines.entity_status.working then ex.status = STATUS[r.status] end end)
    src(r, ex)
  end
  if #EXPLORER_TYPES > 0 then
    for _, r in pairs(s.find_entities_filtered{type = EXPLORER_TYPES, force = force}) do
      local ex = {kind = "vehicle"}
      pcall(function() local lb = r.entity_label; if lb and lb ~= "" then ex.label = lb end end)
      src(r, ex)
    end
  end
  -- live chunks: every chunk the game currently shows the force, nearest first
  local cand = {}
  local px, py = 0, 0
  if s == p.surface then px, py = chunk_of(p.position.x, p.position.y) end
  for c in s.get_chunks() do
    if force.is_chunk_visible(s, c) then cand[#cand + 1] = {c.x, c.y} end
  end
  table.sort(cand, function(u, v) return (u[1]-px)^2 + (u[2]-py)^2 < (v[1]-px)^2 + (v[2]-py)^2 end)
  local chunks = {}
  local n = 0
  for _, c in ipairs(cand) do
    do
      n = n + 1
      if n > limit then break end
      local area = {{c[1] * 32, c[2] * 32}, {c[1] * 32 + 32, c[2] * 32 + 32}}
      local counts = {}
      local enemies = {}
      local resources = {}
      local g = nil          -- built only when something blocks: most chunks are open ground
      local function mark(i, j, ch)
        if not g then
          g = {}
          for jj = 1, 32 do local row = {} for ii = 1, 32 do row[ii] = "." end g[jj] = row end
        end
        if g[j][i] == "." then g[j][i] = ch end
      end
      for _, tl in pairs(s.find_tiles_filtered{area = area, collision_mask = "player"}) do
        local i, j = tl.position.x - area[1][1] + 1, tl.position.y - area[1][2] + 1
        if i >= 1 and i <= 32 and j >= 1 and j <= 32 then mark(i, j, "w") end
      end
      local lay, lay_cut = {}, false
      for _, e in pairs(s.find_entities_filtered{area = area}) do
        local ty = e.type
        local ep = e.position
        if ty ~= "character" and ty ~= "unit" and is_solid(e) then
          local bb = e.bounding_box
          local i0 = math.max(1, math.floor(bb.left_top.x + 0.05) - area[1][1] + 1)
          local i1 = math.min(32, math.ceil(bb.right_bottom.x - 0.05) - area[1][1])
          local j0 = math.max(1, math.floor(bb.left_top.y + 0.05) - area[1][2] + 1)
          local j1 = math.min(32, math.ceil(bb.right_bottom.y - 0.05) - area[1][2])
          for j = j0, j1 do for i = i0, i1 do mark(i, j, "#") end end
        end
        if ty == "spider-leg" or ep.x < area[1][1] or ep.x >= area[2][1] or ep.y < area[1][2] or ep.y >= area[2][2] then
          -- counted in the chunk its position is in (big entities overlap several chunks); legs are part of the spider
        elseif ty == "resource" then
          resources[e.name] = (resources[e.name] or 0) + e.amount
        elseif e.force and e.force.name == "enemy" and ty ~= "corpse" then
          enemies[#enemies + 1] = {e.name, r2(e.position.x), r2(e.position.y)}
        elseif ty ~= "tree" and ty ~= "simple-entity" and ty ~= "fish" and ty ~= "corpse"
            and ty ~= "explosion" and ty ~= "smoke-with-trigger" and ty ~= "particle-source" then
          counts[e.name] = (counts[e.name] or 0) + 1
          if #lay < 400 then
            local r = {e.name, ty, r2(ep.x), r2(ep.y), false}
            if e.supports_direction then r[5] = e.direction end
            if VEHICLE_TYPES[ty] then r[6] = e.unit_number end    -- vehicles move: keep them apart by id
            lay[#lay + 1] = r
          else lay_cut = true end
        end
      end
      local rows, free = {}, g == nil
      if g then for j = 1, 32 do rows[j] = table.concat(g[j]) end end
      local cl = {}
      for k, v in pairs(counts) do cl[#cl + 1] = {k, v} end
      local rl = {}
      for k, v in pairs(resources) do rl[#rl + 1] = {k, v} end
      if #enemies > 50 then local k = {} for i = 1, 50 do k[i] = enemies[i] end; k[51] = {"...", #enemies}; enemies = k end
      chunks[#chunks + 1] = {c = c, e = cl, en = enemies, r = rl, g = (not free) and rows or nil, free = free or nil,
                             l = lay, l_cut = lay_cut or nil}
    end
  end
  local live = {}
  for i, c in ipairs(cand) do if i > 5000 then break end live[i] = c end
  return {surface = s.name, sources = sources, live_chunks = #cand, live = live, chunks = chunks}
end

-- surfaces a player can look at (map / remote view): planets, and space platforms of the own force
local function viewable_surfaces(p)
  local l = {}
  for _, s in pairs(game.surfaces) do
    if s ~= p.surface then
      local ok = false
      pcall(function()
        if s.platform then ok = s.platform.force == p.force
        elseif s.planet then ok = true end
      end)
      if ok then l[#l + 1] = s end
    end
  end
  return l
end

local function export_radar(p)
  local t = radar_surface(p, p.surface, 400)
  -- live sight on the other planets / platforms (what remote view shows there)
  local others, budget = {}, 300
  for _, s in ipairs(viewable_surfaces(p)) do
    if budget <= 0 then break end
    local r = radar_surface(p, s, budget)
    if r.live_chunks > 0 or #r.sources > 0 then
      others[#others + 1] = r
      budget = budget - #r.chunks
    end
  end
  t.other_surfaces = others
  out("radar", t)
end

local function charted_surface(p, s)
  local force = p.force
  local l = {}
  -- enemy territories (Vulcanus demolishers) as the map draws them: only on charted chunks and only
  -- territories the map shows (visibility_condition "always", or "has-unit" while a guard lives)
  local terr, shown = {}, {}
  local has_terr = s.planet ~= nil and pcall(function() return s.get_territory_for_chunk end)
  -- pollution cloud of the map view (nauvis: pollution, gleba: spores ...): per charted chunk, non-zero only
  local pname = nil
  pcall(function() local pt = s.pollutant_type; if pt then pname = pt.name end end)
  local pol, pol_max = {}, 0
  for c in s.get_chunks() do
    if force.is_chunk_charted(s, c) then
      l[#l + 1] = {c.x, c.y}
      if pname then
        local v = s.get_pollution{c.x * 32 + 16, c.y * 32 + 16}
        if v and v >= 0.05 then
          pol[#pol + 1] = {c.x, c.y, math.floor(v * 10 + 0.5) / 10}
          if v > pol_max then pol_max = v end
        end
      end
      if has_terr and #terr < 6000 then
        local ok, t = pcall(s.get_territory_for_chunk, {c.x, c.y})
        if ok and t and t.valid then
          local pp = t.get_patrol_path()[1]
          local key = pp and (pp.x .. ":" .. pp.y) or "?"
          local v = shown[key]
          if v == nil then
            local vc = t.visibility_condition
            local units = t.get_segmented_units()
            v = (vc == "always" or (vc == "has-unit" and #units > 0))
                and (units[1] and units[1].valid and units[1].prototype.name or "territory") or false
            shown[key] = v
          end
          if v then terr[#terr + 1] = {c.x, c.y, v} end
        end
      end
      if #l >= 6000 then break end
    end
  end
  return {surface = s.name, chunks = l, territory = terr,
          pollutant = pname, pollution = pol, pollution_max = pname and math.floor(pol_max * 10 + 0.5) / 10 or nil}
end

local function export_charted(p)
  local t = charted_surface(p, p.surface)
  local others = {}
  for _, s in ipairs(viewable_surfaces(p)) do
    local c = charted_surface(p, s)
    if #c.chunks > 0 then others[#others + 1] = c end
  end
  t.other_surfaces = others
  out("charted", t)
end

-- --------------------------------------------------------------------- world: players, alerts, platforms
-- Only our own platforms. A full tank is not evidence that both fluids
-- made it through the local pipes to the same thruster.
local function platform_drive(pf)
  local surface = pf.surface
  local drive = {paired = 0, total = 0, fuel = 0, oxidizer = 0, pairs = {},
                 tanks = 0, t = game.tick, damaged = 0,
                 ghosts = surface.count_entities_filtered{type = {"entity-ghost", "tile-ghost"}}}
  for _, e in pairs(surface.find_entities_filtered{type = {"thruster", "storage-tank"}}) do
    local fluid = e.get_fluid_contents()
    local f = fluid["thruster-fuel"] or 0
    local o = fluid["thruster-oxidizer"] or 0
    drive.fuel = drive.fuel + f
    drive.oxidizer = drive.oxidizer + o
    if e.type == "thruster" then
      drive.total = drive.total + 1
      if f >= 0.01 and o >= 0.01 then drive.paired = drive.paired + 1 end
      if e.health < e.max_health then drive.damaged = drive.damaged + 1 end
      if drive.total <= 80 then
        drive.pairs[drive.total] = {pos(e.position), math.floor(f * 100) / 100, math.floor(o * 100) / 100, STATUS[e.status] or e.status}
      end
    else
      drive.tanks = drive.tanks + 1
    end
  end
  -- Count working fluid at the machinery. A full cargo bay of barrels
  -- alone does not indicate that the cooling circuit has been primed.
  local thermal = {reactors = 0, generators = 0, operating = 0, nuclear = 0,
                   cold = 0, hot = 0, plasma = 0, max_c = 0, statuses = {}}
  for _, e in pairs(surface.find_entities_filtered{type = {"fusion-reactor", "fusion-generator", "reactor"}}) do
    if e.type == "reactor" then
      thermal.nuclear = thermal.nuclear + 1
      thermal.max_c = math.max(thermal.max_c, r2(e.temperature))
    else
      local f = e.get_fluid_contents()
      thermal.cold = thermal.cold + (f["fluoroketone-cold"] or 0)
      thermal.hot = thermal.hot + (f["fluoroketone-hot"] or 0)
      thermal.plasma = thermal.plasma + (f["fusion-plasma"] or 0)
      if e.type == "fusion-reactor" then
        local label = STATUS[e.status] or tostring(e.status)
        thermal.statuses[label] = (thermal.statuses[label] or 0) + 1
        thermal.reactors = thermal.reactors + 1
        if e.status == defines.entity_status.working then thermal.operating = thermal.operating + 1 end
      else
        thermal.generators = thermal.generators + 1
      end
    end
  end
  if thermal.nuclear + thermal.reactors + thermal.generators > 0 then
    thermal.cold = r2(thermal.cold)
    thermal.hot = r2(thermal.hot)
    thermal.plasma = r2(thermal.plasma)
    drive.thermal = thermal
  end
  drive.fuel = r2(drive.fuel)
  drive.oxidizer = r2(drive.oxidizer)
  drive.truncated = drive.total > #drive.pairs
  return drive
end

-- the alerts panel (bottom right of the screen) and the map's alert icons
local function alert_rows(p)
  local al = {}
  local ok, alerts = pcall(p.get_alerts, {})
  if ok and alerts then
    for si, bytype in pairs(alerts) do
      for atype, list in pairs(bytype) do
        for i, a in pairs(list) do
          if #al >= 40 then break end
          local sf = game.get_surface(si)
          local row = {surface = sf and sf.name or si, type = ALERT[atype] or atype, tick = a.tick}
          if a.target and a.target.valid then
            row.target = a.target.name; row.pos = pos(a.target.position); row.unit = a.target.unit_number
          elseif a.position then row.pos = pos(a.position) end
          if a.prototype then row.proto = a.prototype.name end
          if a.message then row.message = a.message end
          if a.icon then row.icon = sigtxt(a.icon) end
          al[#al + 1] = row
        end
      end
    end
  end
  return al
end

-- fast watch (every 10 ticks): moving enemies inside what the force currently sees on the player's surface,
-- plus the alerts. The daemon diffs these and pushes "enemy_sighted" / "alert" events to subscribers.
local MOBILE_ENEMY = {"unit", "spider-unit", "segmented-unit"}
-- searching the whole surface costs ~13 ms on a big map with many biters (it was most of the mirror's lag):
-- every 10 ticks only around the player (WATCH_NEAR tiles), the whole surface once a second; far rows from the
-- last full scan are kept in between
local WATCH_NEAR = 192
local watch_far = {surface = nil, rows = {}, cut = false}
local function export_watch(p)
  local s = p.surface
  local force = p.force
  local vis = {}
  local floor = math.floor
  local pp = p.position
  local x1, y1, x2, y2 = pp.x - WATCH_NEAR, pp.y - WATCH_NEAR, pp.x + WATCH_NEAR, pp.y + WATCH_NEAR
  local function rows(list, skip_near)
    local r, cut = {}, false
    for _, e in pairs(list) do
      local ep = e.position
      if not (skip_near and ep.x >= x1 and ep.x <= x2 and ep.y >= y1 and ep.y <= y2) then
        local cx, cy = floor(ep.x / 32), floor(ep.y / 32)
        local k = cx * 65536 + cy
        local v = vis[k]
        if v == nil then v = force.is_chunk_visible(s, {cx, cy}); vis[k] = v end
        if v then
          if #r >= 300 then cut = true break end
          r[#r + 1] = {e.unit_number, e.name, r2(ep.x), r2(ep.y), r2(e.health or 0)}
        end
      end
    end
    return r, cut
  end
  if watch_far.surface ~= s.name or game.tick % 60 == 0 then
    watch_far.rows, watch_far.cut = rows(s.find_entities_filtered{type = MOBILE_ENEMY, force = "enemy"}, true)
    watch_far.surface = s.name
  end
  local en, cut = rows(s.find_entities_filtered{type = MOBILE_ENEMY, force = "enemy", area = {{x1, y1}, {x2, y2}}})
  for _, r in pairs(watch_far.rows) do
    if #en >= 300 then cut = true break end
    en[#en + 1] = r
  end
  cut = cut or watch_far.cut
  out("watch", {surface = s.name, enemies = en, enemies_cut = cut or nil, alerts = alert_rows(p)})
end

-- The end screen is a transient event. Keep its tick in the local observer
-- until the next world export, without touching the scenario or its storage.
local finish
local function export_world(p)
  local t = {}
  if finish then
    t.victory = finish.player_won
    t.finish_tick = finish.tick
  end
  local pl = {}
  for _, op in pairs(game.players) do
    local row = {name = op.name, connected = op.connected, force = op.force.name, admin = op.admin,
                 spectator = op.controller_type == defines.controllers.spectator,
                 online_time = op.online_time, afk = op.afk_time}
    -- a human sees other players' positions only where the map is visible to them
    -- where their character physically is (what others see on the map), not where their map / remote view camera is
    local ps, pp = op.surface, op.position
    pcall(function() if op.physical_surface then ps, pp = op.physical_surface, op.physical_position end end)
    if op.connected and ps and p.force.is_chunk_visible(ps, {math.floor(pp.x / 32), math.floor(pp.y / 32)})
       and op.force == p.force then
      row.surface = ps.name; row.pos = pos(pp)
      if op.controller_type == defines.controllers.remote then row.in_remote_view = true end
    end
    pl[#pl + 1] = row
  end
  t.players = pl
  t.alerts = alert_rows(p)
  local plats = {}
  for idx, pf in pairs(p.force.platforms) do
    if pf.valid then
      local row = {index = pf.index, name = pf.name, state = PSTATE[pf.state] or pf.state, paused = pf.paused,
                   weight = pf.weight, connection = pf.space_connection and pf.space_connection.name or nil,
                   damaged_tiles = #(pf.damaged_tiles or {}),
                   location = pf.space_location and pf.space_location.name or nil,
                   last_location = pf.last_visited_space_location and pf.last_visited_space_location.name or nil,
                   speed = pf.speed and r2(pf.speed) or nil, distance = pf.distance and math.floor(pf.distance * 1000000 + 0.5) / 1000000 or nil,
                   deletion = pf.scheduled_for_deletion, surface = pf.surface and pf.surface.name or nil,
                   surface_index = pf.surface and pf.surface.index or nil}
      local sch = pf.schedule
      if sch then
        local recs = {}
        for _, r in pairs(sch.records or {}) do
          local wc = {}
          for j, w in pairs(r.wait_conditions or {}) do
            if j > 4 then break end
            wc[#wc + 1] = {w.type, w.compare_type, w.ticks, w.condition and cond(w.condition) or nil}
          end
          recs[#recs + 1] = {station = r.station, temporary = r.temporary, wait = wc}
        end
        row.schedule = {current = sch.current, records = recs}
      end
      local hub = pf.hub
      if hub and hub.valid then
        local inv = hub.get_inventory(defines.inventory.hub_main)
        row.hub = {health = r2(hub.health), unit = hub.unit_number, pos = pos(hub.position),
                   contents = contents(inv, 60)}
        if inv and inv.valid then
          row.hub.slots = #inv
          row.hub.empty_slots = inv.count_empty_stacks(false, false)
        end
        pcall(request_observation, hub, row.hub, "requests")
        local okt, drive = pcall(platform_drive, pf)
        if okt then
          row.drive = drive
          row.thrusters = drive.total
        else
          row.thrusters = pf.surface.count_entities_filtered{name = "thruster"}
        end
      end
      plats[#plats + 1] = row
    end
  end
  t.platforms = plats
  local planets = {}
  for name, pl in pairs(game.planets) do
    local okp, un = pcall(p.force.is_space_location_unlocked, name)
    planets[#planets + 1] = {name = name, unlocked = okp and un or false,
                             has_surface = pl.surface ~= nil and pl.surface.valid or false,
                             surface_index = (pl.surface and pl.surface.valid) and pl.surface.index or nil}
  end
  t.planets = planets
  -- the trains window (T): every train of our force on any surface, with state, destination, schedule and
  -- where it is (the window shows each on a minimap).  Contents / fuel are not shown there: those come from
  -- the view (or opening the locomotive) when the train is in sight.
  pcall(function()
    local tl = {}
    for _, tr in pairs(game.train_manager.get_trains{force = p.force}) do
      if #tl >= 50 then break end
      local ti = train_info(tr)
      if ti then
        local o = {id = ti.id, state = ti.state, manual = ti.manual, speed = ti.speed, carriages = ti.carriages,
                   group = ti.group, station = ti.station, going_to = ti.going_to, pos = ti.pos,
                   has_path = ti.has_path, schedule = ti.schedule}
        local fs = tr.front_stock
        if fs and fs.valid then o.surface = fs.surface.name; o.front_name = fs.name; o.label = fs.backer_name end
        tl[#tl + 1] = o
      end
    end
    t.trains = tl
    local names, seen_ = {}, {}
    for _, st in pairs(game.train_manager.get_train_stops{force = p.force}) do
      if not seen_[st.backer_name] and #names < 200 then seen_[st.backer_name] = true; names[#names + 1] = st.backer_name end
    end
    table.sort(names)
    t.station_names = names           -- what the schedule's station dropdown offers
  end)
  out("world", t)
end

-- --------------------------------------------------------------------- scheduling
local function me()
  local p = game.get_player(HP_NAME)
  if p and p.valid and p.connected then return p end
  return nil
end

local function guarded(f, p, ...)
  local ok, err = pcall(f, p, ...)
  if not ok then print("HPJ " .. json({k = "error", t = game.tick, where = tostring(f), err = tostring(err)})) end
end

local lib = {on_nth_tick = {}, events = {}}
local first = true
local death
local function read_corpse(d)
  -- Read only the local player's newly created corpse, after the death tick.
  local surface = game.surfaces[d.surface]
  local player = game.get_player(HP_NAME)
  for _, c in pairs(surface.find_entities_filtered{type = "character-corpse", position = d.pos, radius = 3}) do
    if c.character_corpse_player_index == player.index and c.character_corpse_tick_of_death == d.tick then
      d.corpse_pos = pos(c.position)
      d.lost = contents(c.get_inventory(defines.inventory.character_corpse))
      return
    end
  end
end
lib.on_nth_tick[2] = function(e)
  if death and death.tick and e.tick > death.tick then
    guarded(read_corpse, death)
    out("died", death)
    death = nil
  end
  -- compact fast position stream (used for walking control and lag measurement)
  local p = me()
  if not p then out("tick", {}) return end
  local ws = p.walking_state
  local v = p.vehicle
  out("p", {pos = {p.position.x, p.position.y}, walking = ws.walking, dir = ws.direction,
            mining = p.mining_state.mining, surface = p.surface_index,
            o = v and v.valid and v.orientation or nil, v = v and v.valid and v.speed or nil})
end
local sent_defines = false
lib.on_nth_tick[10] = function(e)
  local p = me()
  if not p then return end
  if not sent_defines then           -- static engine constants (input action numbering), once
    sent_defines = true
    pcall(function() out("defines", {input_action = defines.input_action}) end)
  end
  guarded(export_self, p)
  guarded(export_watch, p)
  local n = e.tick
  -- Compact construction clients wait for a fresh inventory on every cursor
  -- change. Increase only their local read rate on the ground.
  local building = "__HP_COMPACT__" == "1" and not p.surface.platform and p.character
  if building or n % 30 == 0 then guarded(export_inv, p) end
  -- A passenger needs the compact ship telemetry, not a full scan of every
  -- belt once a second. Keep the full update rate for construction from home.
  -- Very dense ground views can take longer to replay than their own
  -- period. Keep movement and combat alerts current while still exporting
  -- every visible entity and waiting for a fresh view after each build.
  if n % (building and ground_period or 60) == 0 and (n % 240 == 0 or not p.surface.platform or p.physical_surface ~= p.surface) then
    guarded(export_view, p)
  end
  if n % 120 == 0 then guarded(export_world, p); guarded(export_research, p, first); first = false end
  if n % 300 == 0 then guarded(export_radar, p) end
  if n % 600 == 0 and "__HP_PRODUCTION__" ~= "0" then guarded(export_production, p) end
  if n % 1800 == 0 then guarded(export_charted, p) end
end
lib.events[defines.events.on_pre_scenario_finished] = function(e)
  finish = {player_won = e.player_won, tick = e.tick}
  out("scenario_finished", {player_won = e.player_won})
end
lib.events[defines.events.on_console_chat] = function(e)
  local who = e.player_index and game.get_player(e.player_index)
  out("chat", {player = who and who.name or "<server>", message = e.message})
end
lib.events[defines.events.on_pre_player_died] = function(e)
  local who = game.get_player(e.player_index)
  if not who or who.name ~= HP_NAME then return end
  death = {player = who.name, surface = who.physical_surface.name, pos = pos(who.physical_position)}
end
lib.events[defines.events.on_player_died] = function(e)
  local who = game.get_player(e.player_index)
  if not who or who.name ~= HP_NAME then return end
  death = death or {player = who.name, surface = who.physical_surface.name, pos = pos(who.physical_position)}
  death.tick = e.tick
  death.cause = e.cause and e.cause.valid and e.cause.name or nil
end
lib.events[defines.events.on_research_finished] = function(e)
  out("research_finished", {name = e.research.name, force = e.research.force.name})
end
lib.events[defines.events.on_player_joined_game] = function(e)
  local who = game.get_player(e.player_index); out("joined", {player = who and who.name})
end
lib.events[defines.events.on_player_left_game] = function(e)
  local who = game.get_player(e.player_index); out("left", {player = who and who.name})
end
handler.add_lib(lib)
end
