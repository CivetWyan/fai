# Advanced + Space Age input actions: encoders, layouts and evidence (Factorio 2.1.26 + Space Age)

> 历史协议参考。文中提及的调试输出、程序文件和早期测试记录不随仓库分发。实际接口以当前 client 源码为准。

The encoders live in `client/actions_adv.py`. Each one is a pure function that returns `(type_id, data)` for
`fnet.Client.queue_action(*...)`. Core actions such as walk, mine, build, transfers and deconstruct are in
`client/actions_core.py` and `ACTIONS_core.md`.

## How each action was derived and verified
1. **Engine loader (Linux).**
   - The action→data-struct table comes from `isCorrectDataTypeForAction`'s typeinfo table (0x469f238, index
     type-61) and is dumped in `re/adv/typemap.txt`.
   - The struct loaders `ActionData::*::*(Deserialiser&)` are in `re/adv/actiondata.asm`.
   - Nested loaders (SignalIDBase, CircuitCondition, LogisticFilter, WaitCondition, Decider/Arithmetic
     parameters, CargoDestination, PackedRailPlanFinderResult) were disassembled with `re/adv/dis.sh`.
   - Handlers: `re/adv/handlers.txt`.
2. **Emulator check.** `client/emu_check.py` runs factorio's own loader, which must consume the whole
   payload and re-serialise it byte-identically. Every encoder in `actions_adv.py` passes.
3. **Live test** on the private server `hp-test-adv`.
   - Start it with `server_adv/start.sh`: UDP 34199, RCON 27102, password in `server_adv/data/config/rconpw`.
   - The client is `client/advd.py`, a daemon that connects fnet as player "Claude". Snippets are sent with
     `client/advc.py`; the helpers are in `client/adv_t.py`.
   - Server action logging was on (`/toggle-action-logging`). Every test action appears as
     `Action performed [tick 0 <Name>]`. There were no desyncs.
   - RCON was used only for setup (items, entities, power, rocket parts, thruster fuel, teleport,
     indestructible hub) and for reading effects. It was never used to perform the action under test.
4. **No real-client capture exists** for these actions; the user's captures contain only basic actions.
   Evidence is therefore loader + emu + live effect.

**Timing rule for tests.** Our closures run about 30 ticks ahead of the server. Wait until
`c.server_tick > closure_tick + 2` before reading an effect over RCON. `adv_t.QQ` does this; reading
too early looks like "no effect".

## Common sub-structures
- **Primitives.** `u16v` / `u32v` are a u8, or 0xFF followed by the full width. A string is
  `u32v len` + bytes. FixedPoint is `i32` in 1/256 tile. MapPosition is two fixed values.
- **IDWithQuality**: `u16 id` + `u8 quality`, where the quality byte is present only if id != 0.
  Quality ids come from `ProtoIDs.quality`: normal 1, uncommon 2, rare 3 …
- **SignalIDBase**: `u8 type` + id. Types: 0 item, 1 fluid, 2 virtual, 3 recipe, 4 entity, 5 space-location,
  6 quality (id is **u8**), 7 asteroid-chunk. This comes from the jump table at 0x11c8470.
- **SignalID** = SignalIDBase + `u8 quality` if id != 0 (`A.signal(kind, id, q)`).
- **Comparator byte**: 0 `>`, 1 `<`, 2 `=`, 3 `≥`, 4 `≤`, 5 `≠`. All six were verified live.
- **CircuitCondition**: SignalID first, u8 comparator, bool second_is_signal, then SignalID or `i32` constant.
- **Logical operator byte** (decider `compare_type`, wait-condition `compare_type`): **0 = OR, 1 = AND**.
  Verified live in both places.
- **LogisticFilter**: SignalIDBase (no quality), u8 quality (0 = any), [u8 comparator if quality != 0],
  `i32 min`, `u32 max` (**0xFFFFFFFF = none**; 0x7FFFFFFF is stored as a real max of 2.1G — the old NO_MAX was wrong), `i32 minimum_delivery_count`, `u16 import_from` (space location),
  `u8` (0).
  **Empty slot (clear)** must be exactly the default: `00 0000 00 01000000 ffffffff 00000000 0000 01`
  (`logistic_filter_empty()`). LogisticFilter(Deserialiser&) THROWS on an empty signal with quality 0 and any
  other values: the server can no longer parse our stream, later actions are lost and the server drops us
  (seen on the user's server). An empty signal with quality normal is stored as a non-empty value and a 2nd
  one in the same section is rejected as a duplicate (canSetFilter). Quality 0 (any) or comparator != '='
  is only accepted with min 0 ("Can't specify non zero request with non trivial item filter condition";
  rejected at execution, stream unaffected).
- **SchedulableTargetData**: u8 kind + u32 id. Kind 0 is a train (id = LuaTrain.id); kind 1 is a space
  platform (id = LuaSpacePlatform.index).
- **ScheduleRecordPosition**: u32 record index (0-based), u32 interrupt index (0xFFFFFFFF = main schedule).
- **BoundingBox (selection)**: 4 fixed values (left_top, right_bottom) + u32 orientation.
- **Surface indices on the wire are 0-based** (LuaSurface.index - 1).
- **CargoDestination uses the internal enum**, which is not the Lua `defines.cargo_destination`
  numbering: 0 invalid, 1 orbit, 2 space_platform, 3 surface, 4 station. Layout:
  - type 1 / 4: `u32 station, u8 force, u32v surface0`
  - type 2: `u8 force, u32 platform_index`
  - type 3: `u32v surface0, MapPosition, bool`
  - then a trailing `bool` in every case.
- **Prototype ids** come from `client/protoids.py` (`ProtoIDs`), which reads the downloaded map's id mapping
  and needs no RCON. Use `P.item`, `P.recipe`, `P.fluid`, `P.quality`, `P.by_type['virtual-signal'|'planet'|…]`.

## Action table (Y = verified live with an effect check)
| id | Name | Payload | Evidence | Verified |
|---|---|---|---|---|
| 4 | ToggleDriving | — | loader, live | Y enter/exit car |
| 72 | ChangeRidingState | u8 direction (0 L, 1 S, 2 R), u8 acceleration (0 none, 1 acc, 2 brake, 3 rev) | LuaControl::luaReadRidingState, live | Y drove and steered, **after 342 heading-mode = 0** |
| 342 | UpdatePlayerSettings | 8 bools, f32, bool heading_riding_mode (byte 0xc), u8 | Player ctor defaults, gdb, live | Y. With byte 0xc = 1 (client default) the heading state overrides ChangeRidingState, which is why steering "did nothing" in the core tests |
| 256 | CreateSpacePlatform | string name, u16 space-location, IDWithQuality starter pack | loader, live | Y platforms Beta/Delta/Eps created at Nauvis, waiting for starter pack |
| 257 / 258 | Delete / CancelDelete SpacePlatform | u32 platform index | loader, live | Y. Delta (idx 3) scheduled_for_deletion 0→17977, cancel → 0 |
| 259 | RenameSpacePlatform | u32v index, string | loader, live | Y Beta→Gamma |
| 202 | LaunchRocket | CargoDestination + bool transport_player | loader, CargoDestination ctor, gdb, live | Y. Starter pack: type 2 (force 1, platform idx) gives the platform a hub. Player ride: type 1, station = platform idx, surface0 = platform surface-1, flag = 1, and the character arrives in the hub. Type 2 needs cargo in the rocket |
| 352 | SetRocketSiloSendToOrbitAutomatedMode | bool | loader, live | Y `send_to_orbit_automatically` true/false (silo GUI open) |
| 150 | SetGhostCursor | IDWithQuality item | loader, live | Y ghost in cursor (remote view in hub) |
| 181 + 69 | BuildTerrain / Build with ghost cursor on a platform | see core (BuildTerrain b1 = True) | live | Y foundation tiles and thruster built by the hub |
| 188 | AddTrainStation | string name; if "" then MapPosition; bool temporary; u32 index (0xFFFFFFFF = append); SchedulableTarget | loader, live | Y platform (`vulcanus`, `nauvis`) and train (`IronOre`, `Scandinator`) |
| 186 | RemoveTrainStation | ScheduleRecordPosition, SchedulableTarget | loader, live | Y record removed (platform and train) |
| 194 | GoToTrainStation | ScheduleRecordPosition, SchedulableTarget | loader, live | Y train current 1→2 |
| 195 | SetTrainStopped | bool stopped, SchedulableTarget | loader, live | Y platform paused=false, then traveled. Train manual_mode false/true |
| 189 | ChangeTrainStation | SchedulableTarget, ScheduleRecordPosition, string | loader, live | Y record 2 Scandinator→CopperOre |
| 196 | SetScheduleRecordAllowUnloading | SchedulableTarget, ScheduleRecordPosition, bool | loader, live | Y allows_unloading=false |
| 184 | ChangeTrainWaitCondition | u8 op (0 add, 1 remove, 2 toggle and/or), u8 WaitCondition type, ScheduleRecordPosition, u32 cond index, SchedulableTarget | loader + handler, live | Y add time/inactivity, toggle, remove |
| 185 | ChangeTrainWaitConditionData | ScheduleRecordPosition, u32 cond index, WaitCondition, SchedulableTarget | loader, live | Y time 600 ticks; item_count iron-ore ≥ 1000 |
| 109 | ChangeTrainStopStation | string, bool | loader, live | Y stop renamed IronOre |
| 315 | SetTrainsLimit | u32 | loader, live | Y trains_limit 3 |
| 200 | ChangeTrainName | string, bool (opened locomotive) | loader, live | Y sets `LuaTrain.group` |
| 347 | LandAtPlanet | u16 space-location | loader, live | Y. In Vulcanus orbit the character drops by cargo pod to vulcanus (controller character). Also Nauvis |
| 358 | TravelToSpacePlatform | u32 platform index | loader, handler, live | Y. Player in Delta's hub (Nauvis orbit) moved by cargo pod to Eps's hub at the same location |
| 260 | RemoteViewSurface | u16 space-location (or 0), u32v surface0, MapPosition, bool, f64 zoom (0 = none), 4 bools | loader, live | Y. (nauvis id, 0) gives controller remote on nauvis; (0, platform surf0) gives the platform view |
| 261 | RemoteViewEntity | u64 unit_number, bool, f64 zoom, bool, bool | loader, live | Y hub unit number: remote view on the platform surface |
| 262 | CloseRemoteView | 2 bools | loader, live | Y back to the character |
| 149 | SpawnItem | u16 item | loader, live | Y. Shortcut items in cursor: red-wire, green-wire, copy-paste-tool, spidertron-remote |
| 87 | WireDragging | MapPosition | loader + handler, live | Y. **Uses the selected entity**: hover A + WireDragging, then hover B + WireDragging connects A–B (red and green). The drag continues from B. ClearCursor once cancels the drag; a second ClearCursor empties the hand. While dragging, OpenGui fails (`canOpenEntityGui` → isDraggingWire) |
| 155 | RemoveCables | MapPosition | loader, live | Y. **Needs hover** (90) on the pole first: copper cables of the hovered small pole removed (1→0); circuit wires untouched. Without hover: no effect |
| 98 | SetCircuitCondition | u8 which (**1 circuit, 2 logistic**), CircuitCondition | loader, live | Y inserter: all 6 comparators, constant / signal second, quality and fluid signals |
| 104 | SetCircuitModeOfOperation | u8 mode, bool | loader, live | Y inserter: 0 enable/disable, 1 set filters, 2 read hand, 3 set stack size |
| 99 | SetSignal | SignalID, u8 index | loader, live | Y lamp: 1 red, 2 green, 3 blue, 4 rgb |
| 272 | SwitchConstantCombinatorState | bool | loader, live | Y enabled false/true |
| 102 | SetLogisticFilterItem | LogisticFilter, u8 section (0-based), u16 slot (0-based) | loader, live | Y. Constant-combinator signals (min = value), requester chest, character personal requests (applies to the character when no entity GUI is open), platform-hub requests with import_from (hub manual sections start at index **1**). Quality uncommon verified |
| 52 / 323 | AddLogisticSection / RemoveLogisticSection | — / u8 section | loader, live | Y sections 1→2→1 |
| 331 | SetLogisticSectionActive | bool active, u8 section | loader, live | Y |
| 302 | SetRequestFromBuffers | u8 index, bool | loader, live | Y requester request_from_buffers |
| 286 | TrashNotRequestedItems | bool | loader, live | Y |
| 201 | ChangeLogisticPointGroup | string group, **f32 multiplier**, u8 section (0-based), bool all_members | loader, live | Y rename name5 ×5, multiplier 2, clear name (the old 'u32 section' was the f32 multiplier). Storage-chest filter = SetLogisticFilterItem on the opened storage chest, section 0 slot 0 (min 0); clear with the empty filter |
| 43 / 45 | TogglePersonalRoboport / TogglePersonalLogisticRequests | — | live | Y allow_dispatching_robots / requester enabled toggled |
| 46 | ToggleEntityLogisticRequests | — | live | Y spidertron requests on/off (no effect on a requester chest). 33 ToggleEnableVehicleLogisticsWhileMoving: no payload, Y spidertron |
| 163 | ChangeArithmeticCombinatorParameters | [bool sig, SignalID or i32] first, bool red, bool green, u8 op, [..] second, bool red, bool green, SignalID out | loader, live | Y all 11 ops (`* / + - % ^ << >> AND OR XOR` = 0..10), constants, each, networks |
| 165 / 166 / 167 | Add / Modify / Remove DeciderCombinatorCondition | u32 index + Condition (SignalID, bool red, bool green, u8 cmp, [bool sig, SignalID or i32], bool red, bool green, u8 compare_type) / u32 | loader, live | Y |
| 169 / 170 / 171 | Add / Modify / Remove DeciderCombinatorOutput | u32 index + Output (SignalID, **bool red, bool green, bool copy_count_from_input**, i32 constant) / u32 | loader, live | Y |
| 176 | ChangeSelectorCombinatorParameters | u8 operation (0 select,1 count,2 random,3 quality-transfer,4 stack-size,5 rocket-capacity,6 quality-filter,7 time,8 quality-select), bool select_max, SignalOrConstant index (bool is_signal + SignalID or i32), u8 index_comparator, u32 random_update_interval, SignalID count_signal, bool select_quality_from_signal, u8 quality_source_static, SignalIDBase quality_source_signal, SignalID quality_destination_signal, QualityCondition (u8 quality [+u8 cmp]), SignalID game_tick/day_tick/day_length, bool select_highest_quality | Linux `SelectorCombinatorParameters::save(Serialiser&)`, emu, live | Y every op + every field read back by RCON (`actions_adv.change_selector_combinator(**kw)`) |
| 177 | ChangeProgrammableSpeakerParameters | f32 volume, u8 playback_mode (0 local,1 surface,2 global), bool allow_polyphony, bool volume_controlled_by_signal, SignalID volume_signal | Linux save, emu, live | Y (RCON `entity.parameters`) |
| 178 | ChangeProgrammableSpeakerAlertParameters | bool show_alert, bool show_on_map, SignalID icon, string message | Linux save, emu, live | Y (RCON `alert_parameters`) |
| 179 | ChangeProgrammableSpeakerCircuitParameters | bool signal_value_is_pitch, bool stop_playing_sounds, u32 instrument, u32 note | Linux save, emu, live | Y (RCON control behavior `circuit_parameters`) |
| 74 | OpenItem | ClientItemStackLocation (core item_signature + item_loc) | live | Y armor slot → equipment grid GUI |
| 123 | PlaceEquipment | i32 x, i32 y, bool ghost | loader, live | Y solar panel at (0,0); ghost with flag |
| 124 | TakeEquipment | i32 x, i32 y, u8 (0 to cursor, 1 to inventory) | loader, live | Y both modes |
| 54 | OpenOpenedEntityGrid | — | loader, live | Y. Spidertron GUI open (hover via 270 unit number + OpenGui) → opened_gui_type 24 (opened_entity_grid) |
| 78 | OpenEquipment | i32 x, i32 y | loader, handler | N/A in vanilla: needs an opened grid and equipment whose `guiForMeExists` is true (only Roboport/Generator equipment with a burner fuel inventory; none in vanilla/Space Age). Tested on personal-roboport (0,0): no GUI, as the handler predicts |
| 126 | SendSpidertron | fixed x, fixed y, u8 flags (bit0 append, bit1 follow selected) | loader, live | Y destination, append waypoint, follow |
| 208 | SelectArea (209–211 start/change/cancel) | u8 (selection mode, never 0), BoundingBox, u8 entity-selection-mode, bool, IDWithQuality tool item | loader, live | Y spidertron-remote selection (spidertron_remote_selection = 1) |
| 134 | Copy (135 alt, 136/137 blueprint select, 162 cancel upgrade) | BoundingBox, u8, bool | loader, live | Y copy-paste-tool → blueprint with 4 entities, pasted with Build (ghosts) |
| 222 | ImportBlueprintString | string, u8, u8, u8 (0,0,0) | loader, live | Y blueprint in cursor; Build(69) placed 2 iron-chest ghosts |
| 133 | Upgrade | area (4 fixed + 2×u16 orientation), u8 EntitySelectionMode, bool skip fog, **u8 UpgradeMode** (raw, no enum check in the loader; `applyInArea` maps 0 → select = mark, ≠0 → alt = cancel) | loader + handler, live | Y. Planner (configured, in cursor) marked 3 transport belts → fast-transport-belt; mode 1 over part of the area cancelled 2 of them. **Mode 0 is correct and safe here** (unlike Deconstruct) |
| 241 | SelectMapperSlotFrom | IDWithQualityFilter<UpgradeIDBase> (u8 type 0 entity / 1 module item, u16 id, u8 quality 0=any, [u8 cmp if q≠0]), IDWithQualityFilter<Entity> (module mapping restriction; 0,0), u16 slot | loader, live | Y on the **opened** upgrade planner (OpenItem 74 with no-signature `item 0 + item_number 0xFF..FF`; a plain id signature does not open it): get_mapper(1,'from') = transport-belt |
| 242 | SelectMapperSlotTo | UpgradeDestination (u8 type, u16 id, [u8 quality if id≠0], u16 0, u32v count + IDWithQuality<Item> modules), u16 slot | loader, live | Y → fast-transport-belt. **UpgradeIDBase type ≥ 2 aborts the loader (logEnumAndAbortOrThrow) – never send** |
| 132 / 161 | Deconstruct / CancelDeconstruct | see `ACTIONS_core.md` | core agent | Y (core) |
| 205 | BuildRail | u8 mode, bool ghost, PackedRailPlanFinderResult (MapPosition start = rail END, u8 dir 0..15, u8 layer, u16 planner item, ExtendedBitBuffer, u32v piece count) | loader + unpack() RE + runtime table dump (gdb), live | **Y**, see "Rail planner" below: straight, curves, half-diagonals, 22-piece closed loop in ONE action (train drove it at 1.2 tiles/tick for 30 s), elevated ramp+6 elevated straights+ramp with 3 supports, ghosts |
| 136 | SelectBlueprintEntities | SelectAreaData (area, u8, bool) | loader, live | Y. Empty blueprint in cursor (SpawnItem 149 `blueprint`) → selection opens the blueprint-setup GUI (opened_gui_type 5, `player.blueprint_to_setup` valid) |
| 138 | SetupBlueprint | SetupBlueprintData: labelData {string label, 4×f32 color, bool allowManualLabelChange}, string description, optional snapToGrid (bool + 2 i32), blueprintShift (2 i32), [if snap: optional positionRelativeToGrid], 7 bools include{Modules,Fuel,Entities,Tiles,StationNames,Trains,Vehicles}, u32v+IDWithQuality excludedItems, u32v+SignalID previewIcons, compacted excludedEntities, compacted excludedTiles (empty = `00`) | loader + VariableToCode field names, live | Y. After 136: cursor blueprint is_blueprint_setup, 3 straight rails, label `RailBit`, icon rail; **used**: Build(69) at (215,10) placed 3 straight-rail ghosts |
| 140 / 141 | CopyOpenedBlueprint / CopyLargeOpenedBlueprint | SetupBlueprintData | loader, live | Y (same context as 138): setup GUI → blueprint with 3 entities + label in cursor |
| 142 | ReassignBlueprint | SetupBlueprintData | Linux (BlueprintSettingsGui::makeReassignSlot sends 0x8e), live | Y: 'Select new contents' of an OPENED blueprint item (OpenItem 74 on its inventory slot). Settings applied at once; cursor gets the reassign tool; then 136 over an area replaces the SAME item's contents (3→8→3 entities). Sending it from the new-blueprint setup GUI leaves an empty blueprint (earlier failure) |
| 139 | SetupSingleBlueprintRecord | SetupBlueprintData | Linux (BlueprintSetupGui::confirm sends 0x8b in setup mode 2) | N, not needed: blueprint-LIBRARY record setup only (handler needs top GuiTarget type 9 = library record opened with 143, then updates the library shelf). Inventory blueprints use 138/140/142 |

## Space Age human flow, verified end to end with player actions only
Setup RCON provided only rocket parts, the starter pack, hub contents, thruster fuel and indestructibility.
The test platform had no asteroid defense, and the first test platform was destroyed in transit.

Log `client/adv_platform_flow.log`, flow script `client/adv_platform_flow.py`:
```
platform index 2 / hub exists: True / player on platform: True / foundation built: True / thruster built: True
schedule: {records = {{station = "vulcanus", ...}}} paused=false
arrived vulcanus orbit: True
landed on vulcanus: True  vulcanus {x = 79.6, y = -206.1} ctrl=1
```
1. Research rocket silo / space platform (the test map had it via setup). Build the silo and make a rocket.
2. **CreateSpacePlatform(256)**: name, `P.by_type['planet']['nauvis']`, `P.item['space-platform-starter-pack']`.
3. Get the platform index (Lua `force.platforms`) and put the starter pack into the rocket. Hover the silo
   (90), open its GUI (5), then **LaunchRocket(202)** with `send_rocket_to_platform(idx)`. The hub appears.
4. Stock the hub with foundation, thruster, fuel/oxidizer production, asteroid collectors and turrets. Do this
   with more cargo rockets (type 2), or with hub requests: SetLogisticFilterItem with
   `import_from=nauvis`, section ≥ 1, hub GUI opened via remote view. Automatic silo mode 352 sends the
   requested items.
5. Ride up. Empty the main inventory (only guns and armor are allowed) and have a rocket ready. Hover and open
   the silo, then send `ride_rocket_to_platform(idx, platform_surface_index - 1)`
   (LaunchRocket type 1, transport_player). The player then sits in the hub with controller = remote.
6. Build on the platform from the hub. **SetGhostCursor(150)**, then BuildTerrain (181, b1=True) for
   foundation and Build (69) for entities. The hub constructs them from its inventory.
7. Schedule. **AddTrainStation(188)** with `SCHED_PLATFORM, idx, 'vulcanus'`. Wait conditions use 184/185.
   Then **SetTrainStopped(195) False** (automatic). The platform needs fueled thrusters.
8. Arrive in Vulcanus orbit (`platform.space_location == vulcanus`), then send **LandAtPlanet(347)** with
   `P.by_type['planet']['vulcanus']`. The character drops in a cargo pod and lands with controller character.
9. Extras:
   - To go back up, ride a rocket from the new planet's silo.
   - Platform-to-platform at the same location: **TravelToSpacePlatform(358)**.
   - Look anywhere with RemoteViewSurface (260) / RemoteViewEntity (261) and CloseRemoteView (262).

## Rail planner (BuildRail 205) - VERIFIED
- Encoder: `A.build_rail(start, direction, steps, layer=0, item_id=P.item['rail'], supports=(), mode=0, ghost=False)`;
  `A.rail_plan(...)` returns the pieces (entity id, x, y, direction, layer) and the end state;
  `A.rail_piece_ends(entity_id, x, y, direction)` gives both ends of an existing rail (start points to continue).
  `steps`: `('straight', n)`, `'left'`/`'right'` (one 22.5° curve piece), `'left90'`/`'right90'` (4 pieces), `'ramp'`.
- Needs the planner item (`rail` 34 or `rail-ramp` 35) in the cursor, the items in the inventory, and (mode 0) the
  LAST piece in reach. The whole plan is checked first: one blocked piece (tree/rock) means nothing is built.
- Wire format (PackedRailPlanFinderResult ctor 0x286d410 / `unpack()` 0x286e0a0 / pack 0x286d710):
  `u8 mode, bool ghost, MapPosition start, u8 dir, u8 layer, u16 item, ExtendedBitBuffer, u32v count`.
  - mode 0 = normal build (reach check on the last piece), mode 1 = no reach check and everything becomes ghosts;
    ghost = 1 also places ghosts. Both were tested live.
  - Each piece is an index into `RailPlannerPrototype+0x520 [dir*0xC0 + layer*0x60 + ypar*0x30 + xpar*0x18]`.
    This is a `vector<CandidateExtension>` with 40-byte entries: +0 rail proto, +8 piece dir, +0xC dx, +0x10 dy,
    +0x18 ox, +0x1C oy, +0x20 next dir, +0x21 next layer.
    - Piece position = end − (dx, dy). The next end = piece + (ox, oy).
    - The parity of (floor x, floor y) must match the table. N/S ends have odd x and even y; E/W ends have even x
      and odd y.
  - Index coding: truncated binary, MSB first. A bit is written only if `prefix|bit < n` (n = 3 or 4 candidates).
  - Elevated pieces get one extra support bit (1 = rail-support at the piece's start end). The bit is written only
    if the previous piece was also elevated (or this is the first piece): `isElevatedRail()` holds for
    elevated-straight/half-diagonal/curved-a/b only. The ramp itself does not count.
  - ExtendedBitBuffer = `u32v nbits`, then nbits>>5 full u32 words (first bit = bit 31), then a last u32 with the
    remaining bits LSB-aligned.
- The table was dumped from the running server with gdb (`re/rail/dump.py`, raw `re/rail/table.txt`, parsed
  `re/rail/parse.py`) and stored in `client/rail_table.json`. It is a pure prototype property, so it is the same on
  every vanilla+SA 2.1.26 game and identical for `rail` and `rail-ramp`. Entity ids (`RAIL_NAMES`) are those of
  the 2.1.26+SA id mapping; check with protoids if the mod set changes.
- Live evidence on hp-test-adv:
  - 3 straight rails north of (201,40).
  - Loop: `build_rail((201,34), 0, ['left90','left90',('straight',3),'left90','left90'])` placed 19 pieces that
    closed with the 3 straights into a loop. A locomotive driven by the player (ToggleDriving + ChangeRidingState
    accelerate) circled it for 30 s at full speed.
  - S-curve with half-diagonals: 11/11 pieces exactly as predicted.
  - Ramp, 6 elevated straights, ramp with supports {2,4,6}: rail-ramp ×2, elevated-straight-rail ×6 and
    rail-support at y 52/48/44, as predicted.

## BeginMiningTerrain (71) - FIXED
The layout (MapPosition) was right. `ManualMiner::performMining` only mines terrain when the **cursor holds a tile
item** (the item proto's place-as-tile result is checked). This is the 2.0 "hold a tile item and right-click" rule.
With stone-brick in the cursor (CursorTransfer) and the tile in reach, `begin_mining_terrain(226.5, 30.5)` turned
stone-path into dirt and returned 1 stone-brick. Send StopMining afterwards.

## Unresolved / notes
- SetupBlueprint: excludedEntities/excludedTiles are encoded only as empty lists (compacted varint format not
  derived). Leave the lists empty (= include everything selected) and pick the area to taste.
- 138 SetupBlueprint (and 140/141/142) need a NON-EMPTY previewIcons list: with no icons the server silently ignores 138.
- 139 SetupSingleBlueprintRecord is library-only (not verified, not needed); 142 verified (see table).
- OpenEquipment 78 has no target in vanilla (no equipment has its own GUI).
- ToggleEntityLogisticRequests 46: no effect on a requester chest (likely vehicles).
- The LogisticFilter last u8 (request_from?) was only ever 0. A section rejects a duplicate item.
- ToggleDriving into a locomotive needs the character within about 2–3 tiles. From 4.5 tiles nothing happened.

## Blueprints / clipboard / undo (2026-12-12, live on the test server through the skills)
| type | name | data | verified |
|---|---|---|---|
| 40 | ActivatePaste (Ctrl+V) | none | Y: last Copy/Cut back into the cursor as a blueprint item |
| 41 / 42 | Undo / Redo (Ctrl+Z / Ctrl+Y) | none | Y: undo removed all 977 ghosts of one paste; reverts marks and cuts |
| 69 | Build with a blueprint in the cursor | flags bit 0x04 = flip horizontal (F), 0x08 = flip vertical (G) (BuildParameters::save), Direction = rotation (R); mode 1 = shift (force) | Y |
| 282 | FlipEntity | bool | does NOT change the cursor blueprint (flip is sent with Build) |
| 134 with cut-paste-tool | Cut (Ctrl+X) | same SelectAreaData as Copy | Y: blueprint in cursor + originals marked for deconstruction |

- **Segmentable actions** (InputAction::isSegmentable, 2.1.26): 107 WriteToConsole, 138 SetupBlueprint, 151, 152, 212,
  222 ImportBlueprintString, 224, 255, 353. In multiplayer the real client always sends these as InputActionSegments
  (100-byte pieces, one per tick); `fnet.queue_action` now does the same (verified: 15 KB import = 153 segments).
- Shortcut tools (SpawnItem 149) can be put into an inventory slot (then they are kept); Q on a fresh one deletes it.
- The upgrade planner is configured only when opened from an inventory slot (OpenItem 74, no-signature form). The server
  accepts any mapping (e.g. belt -> inserter); the GUI only offers same type + size, the skill enforces that.
- `LuaItemStack.is_blueprint_setup()` = "has contents", not "setup window open" (use `player.blueprint_to_setup`).


## Blueprint editing, deconstruction filters, parameters (2026-12-12, live on the test server)
| type | name | data | verified |
|---|---|---|---|
| 34 / 35 | ToggleDeconstructionItemEntityFilterMode / TileFilterMode | none (opened decon planner) | Y whitelist <-> blacklist |
| 295 | SetDeconstructionItemTreesAndRocksOnly | bool | Y |
| 296 | SetDeconstructionItemTileSelectionMode | u8: 0 normal, 1 always, 2 never, 3 only | Y |
| 235 | SelectEntityFilterSlot (decon planner) | u16 entity + u8 quality (0 = any) + [u8 comparator if quality] + u16 slot (0-based); entity 0 clears | Y |
| 236 | SwapEntityFilterSlots | u8 a, u8 b | Y |
| 239 / 240 | SelectTileSlot / SwapTileSlots | u16 tile + u16 slot / u8 a, u8 b | Y |
| 198 | ChangeItemLabel | string | Y on an opened planner/book |
| 154 | EditBlueprintToolPreview | string label, string description, u32v n + SignalID icons | Y applied to the OPENED blueprint at once (no confirm) |
| 17 | DestroyOpenedItem | none | Y = trash button of the opened blueprint / book / planner |
| 60 | ToggleBlueprintSnapping (with a blueprint in the cursor) | none | Y snapping off; 344 did nothing |
| 142 then 136 | Reassign | settings, then SelectBlueprintEntities over the area | Y contents replaced in place, NO setup window / confirm; empty area = cursor tool consumed, contents unchanged. 142 then Q (clear cursor) = only the settings (label / description / icons / snap grid / absolute / offset) applied |
| 69 flag 0x80 | Build with a parametrised blueprint | after BuildData: u32v n + parameter items (the "fill in parameters" window) | Y recipe parameter -> copper-cable, number 7 -> 42 |
| 350 | ParametriseBlueprint | u32v n + parameter items = the whole new list of the OPENED blueprint | Y |
| 69 with drag | drag build | BuildData with drag_from = previous position, one Build per copy | Y (4 copies; a blocked copy is skipped like in the game) |

Parameter items (same layout in 69/0x80 and 350):
- ID: u8 0, string id (what the blueprint uses now, e.g. iron-gear-wheel or parameter-0), string name, optional string
  value (bool + string; in 350 = the parameter it becomes, at Build = the chosen value), QualityCondition (u8 quality,
  [u8 comparator]), u8, u8, u8 relation (0 none, 1 ingredient-of, 2 product-of, 3 item-ingredient-of,
  4 fluid-ingredient-of), u16 recipe.
- Number: u8 1, **i64** number (not f64), string name, optional i64 (bool + i64; replaces the number / chosen value),
  bool parametrised [string variable ('' = none), bool has_formula [string formula]]. parametrised=false gives
  `"not-parametrised": true` (fixed number).

- Upgrade planner rows: quality (from quality + comparator, to quality) and module mappings (kind 1 = module item id)
  work; a module mapping creates item-request-proxies that swap the modules (speed-module -> speed-module-2 seen).
- Game rule, not a bug: decon planner with trees_and_rocks_only + blacklist marks everything except trees (same through
  Lua deconstruct_area). Whitelist without filters + trees_and_rocks_only = only trees/rocks.
- New empty blueprint book: SpawnItem 149 with `blueprint-book`.
- Personal blueprint library: client-side in the real game (151 UpdateBlueprintShelf / 152 TransferBlueprint mirror it
  to the server). faiDo keeps it as a local file of export strings (`run/<name>/blueprint_library.json`) and takes
  entries out with ImportBlueprintString 222; the 151/152 shelf protocol is not used.
- Perception: `parameters` come from decoding export_stack (≤2000 entities), re-read every 2 s (parametrising keeps the
  item_number). `size` = tiles covered by the entities (was: extent of the centres + 1).
