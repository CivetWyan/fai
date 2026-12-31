-- From the repository root: lua faiBrain/tests/test_machine_rates.lua
-- Exercise the mirror's own Lua code without a Factorio server.
local file = assert(io.open("faiDo/client/perception.lua"))
local source = file:read("*a")
file:close()
local chunk = assert(source:match("(local last_production.-)local function export_production"))
local r2 = assert(source:match("local function r2%(v%).- end"))
local chunk_of = assert(source:match("local function chunk_of%(x, y%).- end"))
local rates = assert(load(r2 .. "\n" .. chunk_of .. "\n" .. chunk .. "\nreturn machine_rates"))()

local recipe = {
  name="iron-plate", ingredients={{type="item", name="iron-ore", amount=1}},
  products={{type="item", name="iron-plate", amount=1}},
}
local quality = {name="normal"}
local furnace = {
  unit_number=17, type="furnace", position={x=1,y=1}, products_finished=70,
  get_recipe=function() return recipe, quality end,
}
local force = {index=1, is_chunk_visible=function() return true end}
local surface = {index=1, find_entities_filtered=function(filter)
  assert(filter.force == force)
  return {furnace}
end}
game = {tick=0}
local function sample()
  game.tick = game.tick + 600
  return rates(surface, force)
end

local items, meta = sample()
assert(not next(items) and meta.visible == 1 and meta.coverage == 0)
-- The last two plates finished between samples. An idle furnace remembers its recipe.
furnace.products_finished = 72
furnace.get_recipe = function() end
furnace.previous_recipe = {name=recipe, quality=quality}
items, meta = sample()
assert(items["iron-plate"].produced_1m == 12 and meta.coverage == 1)
assert(items["iron-ore"].consumed_10m == 12 and meta.observed_ticks == 600)
for _=2,6 do items = sample() end
assert(items["iron-plate"].produced_1m == 2)
for _=7,60 do items, meta = sample() end
assert(not items["iron-plate"].produced_1m and items["iron-plate"].produced_10m == 0.2)
assert(meta.observed_ticks == 36000)
items = sample()
assert(not next(items))
-- Losing sight breaks the pair. Neither a new observation nor a reset is output.
force.is_chunk_visible = function() return false end
furnace.products_finished = 100
items, meta = sample()
assert(not next(items) and meta.visible == 0)
force.is_chunk_visible = function() return true end
items, meta = sample()
assert(not next(items) and meta.coverage == 0)
furnace.products_finished = 0
items, meta = sample()
assert(not next(items) and meta.coverage == 0)
