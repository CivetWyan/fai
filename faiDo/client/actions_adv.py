"""Advanced + Space Age input actions (see ../ACTIONS_adv.md).  Each function returns
(type_id, data_bytes) for fnet.Client.queue_action(*...)."""
import struct

# ---------------------------------------------------------------- primitives
def u8(v): return struct.pack('<B', v)
def u16(v): return struct.pack('<H', v)
def u32(v): return struct.pack('<I', v)
def u64(v): return struct.pack('<Q', v)
def i32(v): return struct.pack('<i', v)
def f64(v): return struct.pack('<d', v)
def b(v): return b'\x01' if v else b'\x00'
def u16v(v): return bytes([v]) if v < 0xFF else b'\xff' + struct.pack('<H', v)
def u32v(v): return bytes([v]) if v < 0xFF else b'\xff' + struct.pack('<I', v)
def string(s):
    if isinstance(s, str): s = s.encode('utf-8')
    return u32v(len(s)) + s
def fixed(v): return i32(int(round(v * 256)))            # FixedPointNumber<int,8> (1/256 tile)
def mappos(x, y): return fixed(x) + fixed(y)               # MapPosition
def id_q(i, quality=1):                                    # IDWithQuality<ID<..,u16>>: quality only if id != 0
    return u16(i) + (u8(quality) if i else b'')

# ---------------------------------------------------------------- vehicles
ACCEL = {'nothing': 0, 'accelerating': 1, 'braking': 2, 'reversing': 3}
TURN = {'left': 0, 'straight': 1, 'right': 2}
def toggle_driving():
    """Enter/exit the nearest vehicle (also: enter rocket silo / cargo pod ride)."""
    return 4, b''
def change_riding_state(accel='nothing', direction='straight'):
    """RidingState: u8 direction (defines.riding.direction), u8 acceleration (defines.riding.acceleration).
    (struct offset 0 = direction, 4 = acceleration: LuaControl::luaReadRidingState). State persists until changed."""
    return 72, u8(TURN.get(direction, direction)) + u8(ACCEL.get(accel, accel))

# ---------------------------------------------------------------- space platforms
def create_space_platform(name, space_location_id, starter_pack_item_id, quality=1):
    """CreateSpacePlatformData: string name, ID<SpaceLocation,u16>, IDWithQuality<Item> (starter pack).
    Same as Remote view > platforms list > 'create new platform' (orbiting that location)."""
    return 256, string(name) + u16(space_location_id) + id_q(starter_pack_item_id, quality)
def delete_space_platform(platform_index): return 257, u32(platform_index)
def cancel_delete_space_platform(platform_index): return 258, u32(platform_index)

# ---------------------------------------------------------------- rockets / cargo
# internal CargoDestination enum (NOT the Lua defines.cargo_destination numbering):
# CargoDestination::getSpacePlatform: 2 -> {force u8, platform index u32}; 1/3 -> surface index.
# Surface indices on the wire are 0-based (= LuaSurface.index - 1).
# VERIFIED: riding a rocket to a platform = type 1 ('orbit') with surface_index = platform surface (0-based),
#   station(u32@4) = platform index (must be != 0xFFFFFFFF), force = force index.
#   type 2 is only accepted when the rocket carries cargo (RocketSilo::getRocketLaunchConditions()==2).
CARGO = {'invalid': 0, 'orbit': 1, 'space_platform': 2, 'surface': 3, 'station': 4}
def cargo_destination(kind='space_platform', platform_index=0, force_index=1, surface_index=0, station=0,
                      position=(0, 0), land_at_exact_position=False, last=False):
    """CargoDestination(Deserialiser&): u8 type; then
       1 orbit / 4 station: u32 station(?)  (@4), u8 force (@8), u32v surface_index (@0x10)
       2 space_platform:    u8 force_index (@8), u32 platform_index (@0xc)
       3 surface:           u32v surface_index, MapPosition, bool land_at_exact_position
       always:              bool (@0x1d)"""
    k = CARGO.get(kind, kind); out = u8(k)
    if k in (1, 4): out += u32(station) + u8(force_index) + u32v(surface_index)
    elif k == 2: out += u8(force_index) + u32(platform_index)
    elif k == 3: out += u32v(surface_index) + mappos(*position) + b(land_at_exact_position)
    return out + b(last)
def launch_rocket(dest=None, flag=False):
    """LaunchRocketData: CargoDestination + bool transport_player (ride the rocket yourself; main inventory must
    be empty, only guns/armor). Rocket silo GUI 'Launch' button: needs the silo GUI opened and rocket ready."""
    return 202, (dest or cargo_destination()) + b(flag)
def set_rocket_silo_send_to_orbit_automated(on=True):
    """Opened rocket silo: 'Send to orbit automatically' checkbox."""
    return 352, b(on)

# ---------------------------------------------------------------- selection / gui helpers (also in core)
def selected_entity_changed(x, y):
    """Mouse hover over the entity at (x, y) (MapPosition) - needed before OpenGui / ToggleDriving etc."""
    return 90, mappos(x, y)
def open_gui():
    """Open the GUI of the currently selected entity (no payload)."""
    return 5, b''
def close_gui(a=False, b_=False):
    return 61, b(a) + b(b_)

def ride_rocket_to_platform(platform_index, platform_surface_index0, force_index=1):
    """Silo GUI open + rocket ready + empty main inventory: launch yourself to the platform (VERIFIED)."""
    return launch_rocket(cargo_destination('orbit', station=platform_index, force_index=force_index,
                                           surface_index=platform_surface_index0), flag=True)
def send_rocket_to_platform(platform_index, force_index=1):
    """Silo GUI open + rocket with cargo: send the cargo to the platform."""
    return launch_rocket(cargo_destination('space_platform', platform_index=platform_index, force_index=force_index))

# ---------------------------------------------------------------- schedules (trains AND space platforms)
SCHED_TRAIN, SCHED_PLATFORM = 0, 1     # SchedulableTargetData kind (InputActionHandler::getSchedulable)
def sched_target(kind, ident):
    """SchedulableTargetData: u8 kind (0 train -> id = train id, 1 space platform -> id = platform index), u32 id."""
    return u8(kind) + u32(ident)
def add_train_station(kind, ident, station='', rail_position=None, temporary=False, index=0xFFFFFFFF):
    """AddTrainStationData: string station name; if empty -> MapPosition (rail target); bool temporary;
    u32 insert index; SchedulableTargetData. For platforms station = space-location name, e.g. 'vulcanus'."""
    out = string(station)
    if not station:
        out += mappos(*(rail_position or (0, 0)))
    return 188, out + b(temporary) + u32(index) + sched_target(kind, ident)
def set_schedule_stopped(kind, ident, stopped):
    """SetSchedulableStoppedData: bool stopped (False = automatic), SchedulableTargetData. ('Manual/Automatic')"""
    return 195, b(stopped) + sched_target(kind, ident)
def go_to_station(kind, ident, record, interrupt=0xFFFFFFFF):
    """GoToTrainStationData: u32 record index, u32 (interrupt index?), SchedulableTargetData."""
    return 194, u32(record) + u32(interrupt) + sched_target(kind, ident)
def remove_train_station(kind, ident, record, interrupt=0xFFFFFFFF):
    """RemoveTrainStationData: u32 record, u32 (interrupt?), SchedulableTargetData."""
    return 186, u32(record) + u32(interrupt) + sched_target(kind, ident)

# ---------------------------------------------------------------- remote-view building (platforms, ghosts)
def set_ghost_cursor(item_id, quality=1):
    """SetGhostCursor: IDWithQuality<Item>. Puts a ghost of the item in the cursor (remote view / no item in
    inventory: what Q / picking from the item list does). Then Build / BuildTerrain place ghosts."""
    return 150, id_q(item_id, quality)

# ---------------------------------------------------------------- planet travel (character inside a platform hub)
def land_at_planet(space_location_id):
    """LandAtPlanet: ID<SpaceLocation,u16>. Hub GUI 'Drop to planet' while the platform orbits that planet:
    SpacePlatformHub::setPassengerTargetPlanet -> character leaves in a cargo pod. 0 = cancel."""
    return 347, u16(space_location_id)
def travel_to_space_platform(platform_index):
    """TravelToSpacePlatform: u32 platform index. Character in a hub moves to another platform at the same
    location (handler requires character->hub)."""
    return 358, u32(platform_index)
def rename_space_platform(platform_index, name):
    """RenameSpacePlatformData: u32v platform index, string name."""
    return 259, u32v(platform_index) + string(name)

# ---------------------------------------------------------------- remote view / map
def remote_view_surface(space_location_id=0, surface_index0=0, position=(0, 0), b0=False, zoom=0.0,
                        b1=False, b2=False, b3=False, b4=False):
    """RemoteViewSurfaceData: ID<SpaceLocation,u16> (planet; 0 if surface given), u32v surface index (0-based),
    MapPosition, bool, optional zoom (double, 0 = none), 4 bools.  Opens remote view on a planet/platform."""
    return 260, (u16(space_location_id) + u32v(surface_index0) + mappos(*position) + b(b0) + f64(zoom)
                 + b(b1) + b(b2) + b(b3) + b(b4))
def remote_view_entity(unit_number, b0=False, zoom=0.0, b1=False, b2=False):
    """RemoteViewEntityData: u64 unit number, bool, optional zoom (double), bool, bool (e.g. hub/silo/vehicle)."""
    return 261, u64(unit_number) + b(b0) + f64(zoom) + b(b1) + b(b2)
def close_remote_view(b0=False, b1=False):
    """CloseRemoteView: CloseGuiData (2 bools)."""
    return 262, b(b0) + b(b1)

# ================================================================ shortcuts / cursor
def spawn_item(item_id):
    """SpawnItem: ID<Item,u16>. Shortcut-bar buttons that give a tool item: red-wire, green-wire, copper-wire,
    blueprint, deconstruction-planner, upgrade-planner, spidertron-remote ... (the item appears in the cursor)."""
    return 149, u16(item_id)
def clear_cursor():
    return 10, b''

# ================================================================ circuit network
# SignalIDBase type byte (jump table of SignalIDBase(Deserialiser&)):
SIG = {'item': 0, 'fluid': 1, 'virtual': 2, 'recipe': 3, 'entity': 4, 'space-location': 5, 'quality': 6,
       'asteroid-chunk': 7}
# CircuitCondition comparator byte (Lua comparator strings)
CMP = {'>': 0, '<': 1, '=': 2, '>=': 3, '<=': 4, '!=': 5}
ARITH = {'*': 0, '/': 1, '+': 2, '-': 3, '%': 4, '^': 5, '<<': 6, '>>': 7, 'AND': 8, 'OR': 9, 'XOR': 10}
def signal(kind=None, ident=0, quality=1):
    """SignalID = SignalIDBase (u8 type, ID: u16, or u8 for 'quality') + u8 quality if id != 0.
    signal() / signal(None) = empty signal (item, 0)."""
    if kind is None: return u8(0) + u16(0)
    k = SIG.get(kind, kind)
    body = u8(k) + (u8(ident) if k == 6 else u16(ident))
    return body + (u8(quality) if ident else b'')
def circuit_condition(first=None, comparator='<', second=None, constant=0):
    """CircuitCondition: SignalID first, u8 comparator, bool second_is_signal, SignalID second | i32 constant."""
    out = (first or signal()) + u8(CMP.get(comparator, comparator))
    if second is not None: return out + b(True) + second
    return out + b(False) + i32(constant)
def wire_dragging(x, y):
    """WireDragging: MapPosition. With red/green/copper wire in the cursor, click entity A, then entity B
    (two actions) to connect; the 2nd click connects to the 1st."""
    return 87, mappos(x, y)
def remove_cables(x, y):
    """RemoveCables: MapPosition (shift-click with wire / remove all copper cables of a pole)."""
    return 155, mappos(x, y)
def set_circuit_condition(cond, which=1):
    """SetCircuitCondition: u8 which (1 = circuit condition, 2 = logistic-network condition; VERIFIED), CircuitCondition.
    Needs the entity GUI opened (inserter, belt, lamp, pump, power switch, train stop, ...)."""
    return 98, u8(which) + cond
def set_circuit_mode_of_operation(mode, enabled):
    """BehaviorModeOfOperationParameters: u8 mode (index of the GUI option), bool (checkbox state).
    VERIFIED inserter: 0 enable/disable, 1 set filters, 2 read hand contents, 3 set stack size."""
    return 104, u8(mode) + b(enabled)
def set_signal(sig, index=0):
    """SignalData: SignalID + u8 slot index. VERIFIED lamp: 1 red, 2 green, 3 blue, 4 rgb signal."""
    return 99, sig + u8(index)
def switch_constant_combinator_state(on):
    return 272, b(on)
def arithmetic_parameters(first=None, op='*', second=None, output=None, first_const=0, second_const=0,
                          first_nets=(True, True), second_nets=(True, True)):
    """ArithmeticCombinatorParameters: [bool is_signal, SignalID | i32] first, bool red, bool green, u8 op,
    [bool is_signal, SignalID | i32] second, bool red, bool green, SignalID output."""
    out = (b(True) + first) if first is not None else (b(False) + i32(first_const))
    out += b(first_nets[0]) + b(first_nets[1]) + u8(ARITH.get(op, op))
    out += (b(True) + second) if second is not None else (b(False) + i32(second_const))
    out += b(second_nets[0]) + b(second_nets[1]) + (output or signal())
    return out
def change_arithmetic_combinator(params):
    return 163, params
def decider_condition(first=None, comparator='<', second=None, constant=0, first_nets=(True, True),
                      second_nets=(True, True), compare_or=False):
    """DeciderCombinatorParameters::Condition: SignalID first, bool red, bool green, u8 comparator,
    bool second_is_signal, SignalID | i32, bool red, bool green, u8 compare_type (0 = OR, 1 = AND; VERIFIED)."""
    out = (first or signal()) + b(first_nets[0]) + b(first_nets[1]) + u8(CMP.get(comparator, comparator))
    out += (b(True) + second) if second is not None else (b(False) + i32(constant))
    return out + b(second_nets[0]) + b(second_nets[1]) + u8(0 if compare_or else 1)
def decider_output(sig=None, copy_count_from_input=True, nets=(True, True), constant=1):
    """DeciderCombinatorParameters::Output: SignalID, bool red, bool green, bool copy_count_from_input, i32 constant.
    (VERIFIED order, live)"""
    return (sig or signal()) + b(nets[0]) + b(nets[1]) + b(copy_count_from_input) + i32(constant)
def add_decider_condition(index, cond): return 165, u32(index) + cond
def modify_decider_condition(index, cond): return 166, u32(index) + cond
def remove_decider_condition(index): return 167, u32(index)
def add_decider_output(index, outp): return 169, u32(index) + outp
def modify_decider_output(index, outp): return 170, u32(index) + outp
def remove_decider_output(index): return 171, u32(index)

# ================================================================ logistics (requests, constant combinator, sections)
def signal_base(kind, ident):
    """SignalIDBase only (no quality byte)."""
    k = SIG.get(kind, kind)
    return u8(k) + (u8(ident) if k == 6 else u16(ident))
NO_MAX = 0xFFFFFFFF   # 'no maximum' (u32). 0x7FFFFFFF is NOT none: the game keeps it as a real max of 2.1G
def logistic_filter(sig=None, quality=1, comparator=None, min_=0, max_=NO_MAX, min_delivery=0, import_from=0, last=0):
    """LogisticFilter: SignalIDBase (signal_base(), no quality byte), u8 quality (0 = any), [u8 comparator if
    quality != 0; CMP, default '='], i32 min (= constant-combinator value / request amount), u32 max
    (NO_MAX = 0xFFFFFFFF = none), i32 minimum_delivery_count, u16 import_from space location (hub requests), u8 (0).
    VERIFIED live (constant combinator, requester chest, character, platform hub).
    sig=None -> the EMPTY slot (logistic_filter_empty(); the other arguments are ignored).
    quality 0 ('any') or a comparator other than '=' is only accepted by the game with min 0 (a pure
    upper limit); with min > 0 the server rejects the action (nothing changes, the stream stays fine)."""
    if sig is None: return logistic_filter_empty()
    s = sig
    out = s + u8(quality)
    if quality: out += u8(comparator if comparator is not None else 2)
    return out + i32(min_) + struct.pack('<I', max_ & 0xFFFFFFFF) + i32(min_delivery) + u16(import_from) + u8(last)
def logistic_filter_empty():
    """The empty LogisticFilter = the engine's default-constructed one (clears a request slot).
    LogisticFilter(Deserialiser&) only accepts "no signal + quality 0" when the rest is exactly the default:
    i32 1, u32 0xFFFFFFFF, i32 0, u16 import 0, u8 1.  Anything else with an empty signal is wrong:
    - quality 0 with other values -> the loader THROWS: the server cannot parse the rest of our stream,
      later actions are lost and the server drops us (seen live: kicked ~25 s later);
    - quality normal (1, '=') -> stored as a non-empty "nothing, normal quality" value; a second such slot in
      the same section is then rejected as a duplicate.
    VERIFIED live (test server, Lua get_slot -> {} for three slots in a row) + emulator round trip."""
    return u8(0) + u16(0) + u8(0) + i32(1) + struct.pack('<I', 0xFFFFFFFF) + i32(0) + u16(0) + u8(1)
def set_logistic_filter_item(filt, section, slot):
    """LogisticFilterItemData: LogisticFilter, u8 section index (0-based), u16 slot index (0-based).
    Applies to the opened entity (constant combinator, requester/buffer chest, platform hub - hub manual
    sections start at index 1), or to the character's personal requests when no entity GUI is open.
    A section rejects the same item twice."""
    return 102, filt + u8(section) + u16(slot)
def add_logistic_section(): return 52, b''
def remove_logistic_section(section): return 323, u8(section)
def set_logistic_section_active(active, section): return 331, b(active) + u8(section)
def set_request_from_buffers(index, value): return 302, u8(index) + b(value)
def toggle_personal_roboport(): return 43, b''
def toggle_personal_logistic_requests(): return 45, b''
def toggle_entity_logistic_requests(): return 46, b''
def toggle_vehicle_logistics_while_moving():
    """Opened spidertron, logistics tab: 'Logistics while moving' checkbox (toggle, no payload; emulator ok)."""
    return 33, b''
def change_logistic_point_group(group, section, multiplier=1.0, all_members=False):
    """ChangeLogisticPointGroupData (the section's rename dialog): string group name ('' = no group),
    f32 multiplier, u8 section (0-based), bool. The handler always writes the multiplier, then
    all_members=False -> setGroup on this section only. (The old notes read the f32 as 'u32 section'.)
    VERIFIED live (test server: rename to name5 x5, multiplier 2, clear name) + emulator round trip."""
    return 201, string(group) + struct.pack('<f', float(multiplier)) + u8(section) + b(all_members)

# ================================================================ equipment grid
def open_equipment(x, y):
    """OpenEquipment: EquipmentPosition (i32 x, i32 y) - open an equipment item's GUI inside the grid."""
    return 78, i32(x) + i32(y)
def open_opened_entity_grid(): return 54, b''
def place_equipment(x, y, flag=False):
    """PlaceEquipmentData: EquipmentPosition (i32 x, i32 y), bool ghost. Places the equipment held in the cursor
    into the opened grid (open armor: OpenItem 74 on the armor slot). flag=True places an equipment ghost. VERIFIED."""
    return 123, i32(x) + i32(y) + b(flag)
def take_equipment(x, y, mode=0):
    """EquipmentData: EquipmentPosition (i32 x, i32 y), u8 (0 = to cursor, 1 = shift: to inventory). VERIFIED."""
    return 124, i32(x) + i32(y) + u8(mode)

# ================================================================ spidertron
def send_spidertron(x, y, append=False, flag2=False):
    """SendSpidertronParameters: fixed x, fixed y, u8 flags: bit0 = append waypoint (shift), bit1 = follow the
    selected entity. Needs the spidertron-remote in the cursor (SpawnItem) with spiders selected
    (select_area_extra(208, box, item=spidertron-remote)). VERIFIED."""
    return 126, mappos(x, y) + u8((1 if append else 0) | (2 if flag2 else 0))

# ================================================================ selection tools (blueprint / decon / upgrade / copy)
def area(x1, y1, x2, y2):
    """BoundingBox as sent: left_top, right_bottom (4 fixed) + u32 orientation (0)."""
    return mappos(x1, y1) + mappos(x2, y2) + u32(0)
# Deconstruct (132) / CancelDeconstruct (161): use actions_core.deconstruct (verified by the core agent).
# SelectionMode byte: 1 = select, 2 = alt-select ... ; 0 is INVALID and crashes the server - never send 0.
def upgrade(x1, y1, x2, y2, entity_selection_mode=0, skip_fog=False, cancel=False):
    """Upgrade (133) with the (configured) upgrade planner in the cursor. SelectUpgradeData: area
    (4 fixed + 2 u16 orientation), u8 EntitySelectionMode, bool skip fog, u8 UpgradeMode (raw, no enum check
    in the loader; UpgradeData::applyInArea maps 0 -> SelectionMode::select = mark for upgrade,
    nonzero -> alt-select = cancel upgrade). VERIFIED live: 0 marks belts, 1 cancels."""
    return 133, area(x1, y1, x2, y2) + u8(entity_selection_mode) + b(skip_fog) + u8(1 if cancel else 0)
def select_area_plain(atype, x1, y1, x2, y2, mode=0, flag=False):
    """SelectAreaData (Copy 134, AlternativeCopy 135, SelectBlueprintEntities 136, Alt 137, CancelUpgrade 162):
    area, u8 EntitySelectionMode, bool skip fog."""
    return atype, area(x1, y1, x2, y2) + u8(mode) + b(flag)
def copy_area(x1, y1, x2, y2): return select_area_plain(134, x1, y1, x2, y2)
def select_blueprint_entities(x1, y1, x2, y2): return select_area_plain(136, x1, y1, x2, y2)
def select_area_extra(atype, x1, y1, x2, y2, item_id=0, quality=1, first=1, mode=0, flag=False):
    """SelectAreaExtraData (208 SelectArea, 209 Start, 210 Change, 211 Cancel): u8 (SelectionMode?, never 0),
    area, u8 EntitySelectionMode, bool skip fog, IDWithQuality<Item> (the selection tool)."""
    return atype, u8(first) + area(x1, y1, x2, y2) + u8(mode) + b(flag) + id_q(item_id, quality)
def activate_paste():
    """ActivatePaste (40, no data) = Ctrl+V: the last copy / cut (Copy 134 with copy-/cut-paste-tool) back into
    the cursor as a blueprint. VERIFIED live."""
    return 40, b''
def undo():
    """Undo (41, no data) = Ctrl+Z: reverts the player's last undoable change (blueprint/ghost placement,
    deconstruction / upgrade marks, cut ...). VERIFIED live: removes the 5 ghosts of the last paste."""
    return 41, b''
def redo():
    """Redo (42, no data) = Ctrl+Y. VERIFIED live."""
    return 42, b''
# Build (69) flags with a blueprint in the cursor (BuildParameters::save bit layout, VERIFIED live):
# 0x10 = the ordinary click the client always sets; 0x04 = flipped horizontally (F), 0x08 = vertically (G);
# the Direction byte rotates the blueprint (R). FlipEntity (282) does NOT touch the cursor blueprint.
BUILD_FLIP_H, BUILD_FLIP_V = 0x04, 0x08
def cycle_blueprint_book(backwards=False):
    """CycleBlueprintBookForwards (26) / Backwards (27), no data: mouse wheel with a blueprint book in the
    cursor - changes the book's active blueprint."""
    return (27 if backwards else 26), b''
# ---------------------------------------------------------------- planner / blueprint item settings (opened item GUI)
# All VERIFIED live on the test server 2026-12-13 (layouts from the engine loader in the emulator).
def toggle_decon_entity_filter_mode():
    """ToggleDeconstructionItemEntityFilterMode (34, no data): whitelist <-> blacklist of the OPENED planner."""
    return 34, b''
def toggle_decon_tile_filter_mode():
    """ToggleDeconstructionItemTileFilterMode (35, no data)."""
    return 35, b''
def set_decon_trees_and_rocks_only(on):
    """SetDeconstructionItemTreesAndRocksOnly (295): bool."""
    return 295, b(on)
DECON_TILE_SELECTION = {'normal': 0, 'always': 1, 'never': 2, 'only': 3}
def set_decon_tile_selection_mode(mode):
    """SetDeconstructionItemTileSelectionMode (296): u8 (defines.deconstruction_item.tile_selection_mode)."""
    return 296, u8(DECON_TILE_SELECTION.get(mode, mode))
def select_entity_filter_slot(slot, entity_id=0, quality=0, comparator='='):
    """SelectEntityFilterSlot (235): IDWithQualityFilter<Entity> (u16 id, u8 quality 0=any, [u8 cmp]), u16 slot
    (0-based). id 0 = clear the slot."""
    return 235, u16(entity_id) + _qfilter(quality if entity_id else 0, comparator) + u16(slot)
def swap_entity_filter_slots(a, b_):
    """SwapEntityFilterSlots (236): u8, u8 (0-based)."""
    return 236, u8(a) + u8(b_)
def select_tile_slot(slot, tile_id=0):
    """SelectTileSlot (239): u16 tile (0 = clear), u16 slot (0-based)."""
    return 239, u16(tile_id) + u16(slot)
def change_item_label(text):
    """ChangeItemLabel (198): string - label of the opened blueprint / planner / book."""
    return 198, string(text)
def edit_blueprint_tool_preview(label, description, icons):
    """EditBlueprintToolPreview (154): string label, string description, u32v + SignalID icons. The label /
    description / icon fields of the OPENED blueprint (applied at once)."""
    return 154, string(label) + string(description) + u32v(len(icons)) + b''.join(icons)
def destroy_opened_item():
    """DestroyOpenedItem (17, no data): the trash-can button of an opened blueprint / planner / book."""
    return 17, b''
def toggle_blueprint_snap_to_grid():
    """ToggleBlueprintSnapToGrid (60, no data): with a blueprint in the cursor it switches its grid snapping OFF
    (seen live); to set a grid use reassign_blueprint(snap_to_grid=...) + clear_cursor."""
    return 60, b''
# Blueprint parameters (BlueprintParameters::saveValues / BlueprintParametersIDItem/NumberItem::saveValue):
#  ID item:     u8 0, string id, string name, optional<string> value (bool + string), QualityCondition (u8 quality
#               0=none, [u8 cmp]), u8, u8, u8 relation (0 none, 1 ingredient-of, 2 product-of, 3 item-ingredient-of,
#               4 fluid-ingredient-of, 5, 6), u16 recipe
#  Number item: u8 1, i64 number, string name, optional<i64> value, bool has_variable [string variable,
#               bool has_formula [string formula]]
# Build (69) flag 0x80 + u32v count + items = place a parametrised blueprint with the values filled in
# (value = item/recipe/fluid name for an ID item, i64 for a number). ParametriseBlueprint (350) sends the same list
# for the OPENED blueprint: an ID item with id = what is in the blueprint now and value = the parameter it becomes
# (parameter-0...) turns it into a parameter. VERIFIED live: recipe iron-gear-wheel -> parameter-0 and back.
PARAM_RELATION = {None: 0, 'ingredient-of': 1, 'product-of': 2, 'item-ingredient-of': 3, 'fluid-ingredient-of': 4}
def bp_param_id(id_, name='', value=None, quality=0, comparator='=', b1=0, b2=0, relation=None, recipe_id=0):
    out = u8(0) + string(id_) + string(name or '')
    out += (b(True) + string(value)) if value is not None else b(False)
    out += _qfilter(quality, comparator) + u8(b1) + u8(b2) + u8(PARAM_RELATION.get(relation, relation)) + u16(recipe_id)
    return out
def bp_param_number(number, name='', value=None, variable=None, formula=None, parametrised=True):
    """Number parameter: i64 number (the value the blueprint has now), string name, optional i64 = new number,
    bool parametrised [string variable ('' = none), bool has_formula [string formula]].
    parametrised=False -> 'not-parametrised' (the number stays fixed). VERIFIED (number / variable / fixed)."""
    out = u8(1) + struct.pack('<q', int(number)) + string(name or '')
    out += (b(True) + struct.pack('<q', int(value))) if value is not None else b(False)
    if not parametrised:
        return out + b(False)
    out += b(True) + string(variable or '')
    return out + ((b(True) + string(formula)) if formula is not None else b(False))
def parametrise_blueprint(items):
    """ParametriseBlueprint (350): u32v count + parameter items (bp_param_id / bp_param_number) = the whole new
    parameter list of the OPENED blueprint (the 'Parametrise' window's confirm)."""
    return 350, u32v(len(items)) + b''.join(items)
def import_blueprint_string(s, a=0, b_=0, c=0):
    """ImportBlueprintStringData: string, u8, u8, u8. Shortcut 'Import string' -> paste -> Import: the
    blueprint appears in the cursor; then Build (69) places it as ghosts."""
    return 222, string(s) + u8(a) + u8(b_) + u8(c)

# ================================================================ trains
def change_train_stop_station(name, flag=False):
    """RenameData (string, bool): rename the opened train stop."""
    return 109, string(name) + b(flag)
def change_train_name(name, flag=False):
    """RenameData on an opened locomotive: sets the train GROUP name (LuaTrain.group). VERIFIED."""
    return 200, string(name) + b(flag)
def set_trains_limit(n): return 315, u32(n)
WAIT = {n: i for i, n in enumerate(
    ['time', 'full', 'empty', 'item_count', 'circuit', 'inactivity', 'robots_inactive', 'fluid_count',
     'passenger_present', 'passenger_not_present', 'fuel_item_count_all', 'destination_full_or_no_path',
     'request_satisfied', 'request_not_satisfied', 'all_requests_satisfied', 'any_request_not_satisfied',
     'not_empty', None, 'any_request_zero', 'any_planet_import_zero', 'specific_destination_full',
     'specific_destination_not_full', 'at_station', 'not_at_station', 'fuel_item_count_any', 'fuel_full',
     'damage_taken'])}
def change_train_wait_condition(kind, ident, op, wtype=0, record=0, interrupt=0xFFFFFFFF, cond_index=0):
    """TrainWaitCondition: u8 op (0 add, 1 remove, 2 toggle and/or), u8 WaitCondition::Type,
    ScheduleRecordPosition (u32 record, u32 interrupt), u32 condition index, SchedulableTargetData."""
    return 184, (u8(op) + u8(WAIT.get(wtype, wtype)) + u32(record) + u32(interrupt) + u32(cond_index)
                 + sched_target(kind, ident))
def wait_condition(wtype='time', ticks=0, compare_or=False, cond=None, item=None, space_location=0, station=''):
    """WaitCondition: u8 type, u8 compare_type (0 = OR, 1 = AND; VERIFIED), u32 ticks, CircuitCondition,
    [IDWithQuality item if type 12/13], [u16 space location if 19], [string station if 20..23]."""
    t = WAIT.get(wtype, wtype)
    out = u8(t) + u8(0 if compare_or else 1) + u32(ticks) + (cond or circuit_condition())
    if t in (12, 13): out += item if item is not None else id_q(0)
    if t == 19: out += u16(space_location)
    if 20 <= t <= 23: out += string(station)
    return out
def change_train_wait_condition_data(kind, ident, wc, record=0, interrupt=0xFFFFFFFF, cond_index=0):
    """TrainWaitConditionData: ScheduleRecordPosition (u32 record, u32 interrupt), u32 condition index,
    WaitCondition, SchedulableTargetData."""
    return 185, u32(record) + u32(interrupt) + u32(cond_index) + wc + sched_target(kind, ident)
def change_train_station(kind, ident, record, name, interrupt=0xFFFFFFFF):
    """ChangeTrainStationData: SchedulableTargetData, ScheduleRecordPosition, string."""
    return 189, sched_target(kind, ident) + u32(record) + u32(interrupt) + string(name)
def set_schedule_record_allow_unloading(kind, ident, record, allow, interrupt=0xFFFFFFFF):
    return 196, sched_target(kind, ident) + u32(record) + u32(interrupt) + b(allow)

# ---- record order / interrupts (type ids from defines.input_action; layouts read off the engine's loaders)
NO_INTERRUPT = 0xFFFFFFFF
def drag_train_schedule(kind, ident, record, to, interrupt=NO_INTERRUPT):
    """DragTrainSchedule (228): u32 record, u32 to, u32 interrupt, SchedulableTargetData (0-based; VERIFIED live:
    record 0 -> to 2 moves the first stop to the end). Inside an interrupt's targets with interrupt=i."""
    return 228, u32(record) + u32(to) + u32(interrupt) + sched_target(kind, ident)
def drag_train_schedule_interrupt(kind, ident, frm, to):
    """DragTrainScheduleInterrupt (229): u32 from, u32 to, SchedulableTargetData."""
    return 229, u32(frm) + u32(to) + sched_target(kind, ident)
def drag_train_wait_condition(kind, ident, record, frm, to, interrupt=NO_INTERRUPT):
    """DragTrainWaitCondition (230): u32 from, u32 to, u32 interrupt, SchedulableTargetData, u32 record
    (0-based; VERIFIED live: from 0 to 2 moves the first condition to the end, from 2 to 0 back to the front;
    works in the main schedule (interrupt = NO_INTERRUPT) and inside an interrupt's target stops)."""
    return 230, u32(frm) + u32(to) + u32(interrupt) + sched_target(kind, ident) + u32(record)

def add_train_interrupt(kind, ident, name):
    """AddTrainInterrupt (190): string name, SchedulableTargetData. Adds a (new or existing named) interrupt."""
    return 190, string(name) + sched_target(kind, ident)
def remove_train_interrupt(kind, ident, index):
    """RemoveTrainInterrupt (187): u32 interrupt index, SchedulableTargetData."""
    return 187, u32(index) + sched_target(kind, ident)
def activate_interrupt(kind, ident, index):
    """ActivateInterrupt (191): u32 interrupt index, SchedulableTargetData (trigger it now)."""
    return 191, u32(index) + sched_target(kind, ident)
def rename_interrupt(kind, ident, old, new):
    """RenameInterrupt (193): string old name, string new name, SchedulableTargetData."""
    return 193, string(old) + string(new) + sched_target(kind, ident)
def schedule_record(station, conds=(), temporary=False, flag2=False, allows_unloading=False):
    """ScheduleRecord as stored in an interrupt's targets: string station, u8 count + WaitConditions
    (see wait_condition()), bool temporary, bool (no visible effect; probably created_by_interrupt),
    bool allows_unloading (VERIFIED live: byte order read back through the trains overview)."""
    return string(station) + u8(len(conds)) + b''.join(conds) + b(temporary) + b(flag2) + b(allows_unloading)
def schedule_interrupt(name, conds=(), targets=(), inside_interrupt=False):
    """ScheduleInterrupt: string name, u8 count + WaitConditions, u8 count + ScheduleRecords,
    bool 'allow interrupting other interrupts'."""
    return (string(name) + u8(len(conds)) + b''.join(conds) + u8(len(targets)) + b''.join(targets)
            + b(inside_interrupt))
def edit_interrupt(kind, ident, index, interrupt_bytes):
    """EditInterrupt (192): u32 interrupt index, SchedulableTargetData, ScheduleInterrupt (whole definition,
    what pressing 'confirm' in the edit-interrupt window sends)."""
    return 192, u32(index) + sched_target(kind, ident) + interrupt_bytes

# ---- JSON-friendly forms (hp.py act ... '{json}'); a condition is {"type": "time", "ticks": 600, "or": false,
#      "station": "..."} (station: for at_station / not_at_station / specific_destination_*)
def _wc(c):
    return wait_condition(c.get("type", "time"), ticks=int(c.get("ticks", 0)), compare_or=bool(c.get("or", False)),
                          station=c.get("station", ""))
def train_set_wait_condition(train, record, index, type="time", ticks=0, compare_or=False, station="",
                             interrupt=NO_INTERRUPT):
    """Replace wait condition `index` of stop `record` (0-based) with the given one."""
    return change_train_wait_condition_data(SCHED_TRAIN, train, _wc({"type": type, "ticks": ticks, "or": compare_or,
                                                                    "station": station}),
                                            record=record, interrupt=interrupt, cond_index=index)
def train_set_interrupt(train, index, name, conditions=(), targets=(), inside_interrupt=False):
    """Set interrupt `index` (0-based) to: name, trigger conditions [{type, ticks, or, station}], targets
    [{"station": s, "wait": [conditions], "temporary": false}], allow-inside-other-interrupts."""
    tg = [schedule_record(t["station"], [_wc(c) for c in t.get("wait", [])], bool(t.get("temporary", False)),
                          False, bool(t.get("allows_unloading", True))) for t in targets]
    return edit_interrupt(SCHED_TRAIN, train, index,
                          schedule_interrupt(name, [_wc(c) for c in conditions], tg, inside_interrupt))

# ================================================================ misc
def update_player_settings(heading_riding=False, raw=None):
    """UpdatePlayerSettings (342): PlayerSettings 14 bytes = 8 bools, f32, bool, u8 (client defaults
    01 00 01 01 00 00 00 01, 0.2, 1, 10).  Byte 0xc ('heading riding mode', Player+0xae4) = 1 makes the server
    recompute the riding state from ChangeHeadingRidingState every tick, which overrides ChangeRidingState.
    A keyboard-style driver must send it with 0 (VERIFIED: car then drives and steers with ChangeRidingState)."""
    if raw is not None: return 342, raw
    return 342, bytes([1, 0, 1, 1, 0, 0, 0, 1]) + struct.pack('<f', 0.2) + bytes([1 if heading_riding else 0, 10])
def open_item(loc_bytes):
    """OpenItem (74): ClientItemStackLocation (= actions_core.item_signature(...) + item_loc(...)).
    e.g. open the armor in the armor slot -> its equipment grid (opened_gui_type = equipment). VERIFIED."""
    return 74, loc_bytes
def trash_not_requested_items(on): return 286, b(on)

# ---------------------------------------------------------------- rail planner (BuildRail 205)
# BuildRailData: u8 skip_reach_check(?) (0 = server checks reach to the last piece, as a normal click), bool,
#   PackedRailPlanFinderResult: MapPosition start (rail END position), u8 direction (0..15, heading of the end),
#   u8 RailLayer (0 ground, 1 elevated), u16 planner item id, ExtendedBitBuffer, u32v piece count.
# Each piece = index into RailPlannerPrototype candidate table [direction][layer] (rail_table.json, dumped from
# the running engine, RailPlannerPrototype+0x520; identical for 'rail' and 'rail-ramp'), written MSB-first with
# truncated binary (bit k only written if prefix|k < n).  Elevated pieces (after an elevated piece or first)
# carry one extra bit: 1 = place a rail-support at the piece's start end.
# Piece position = end - (dx,dy); next end = piece position + (ox,oy); next dir/layer from the table.
# ExtendedBitBuffer = u32v nbits, nbits>>5 full u32 words (bit 0 = MSB), then if nbits&31 a u32 holding the
# remaining bits LSB-aligned (first bit highest).
import json as _json, os as _os
_RAIL = None
def rail_table():
    global _RAIL
    if _RAIL is None:
        with open(_os.path.join(_os.path.dirname(_os.path.abspath(__file__)), 'rail_table.json')) as source:
            _RAIL = _json.load(source)
    return _RAIL
RAIL_NAMES = {34: 'straight-rail', 35: 'half-diagonal-rail', 36: 'curved-rail-a', 37: 'curved-rail-b',
              38: 'elevated-straight-rail', 39: 'elevated-half-diagonal-rail', 40: 'elevated-curved-rail-a',
              41: 'elevated-curved-rail-b', 44: 'rail-ramp'}   # entity ids (2.1.26 + Space Age)
RAIL_ELEVATED = {38, 39, 40, 41}

def _bitbuf(bits):
    out = u32v(len(bits)); full = len(bits) // 32
    for w in range(full):
        v = 0
        for bit in bits[w * 32:(w + 1) * 32]: v = v * 2 + bit
        out += u32(v)
    rest = bits[full * 32:]
    if rest:
        v = 0
        for bit in rest: v = v * 2 + bit
        out += u32(v)
    return out

def _tbits(idx, n):
    """Truncated binary used by PackedRailPlanFinderResult (MSB first, skip bits that would exceed n)."""
    bits = []; top = 1
    if n <= 1: return bits
    while top * 2 <= n - 1: top *= 2
    pre = 0
    while top:
        if pre + top < n:
            if idx & top: pre |= top; bits.append(1)
            else: bits.append(0)
        top >>= 1
    return bits

def rail_plan(start, direction, steps, layer=0):
    """Expand a simple path spec into rail pieces.  start = rail END position (x, y) (e.g. the free end of an
    existing rail, or a fresh point: N/S ends need odd x / even y, E/W ends even x / odd y), direction 0..15
    (0 N, 4 E, 8 S, 12 W) = heading.  steps: ('straight', n) | 'straight' | ('left', k) | 'left' | ('right', k) |
    'right' | 'left90' | 'right90' | 'ramp' | ('ramp', k).  left/right = one 22.5deg curve piece (4 per 90deg).
    Returns (indices, pieces, end_state); pieces = (entity_id, x, y, piece_direction, layer)."""
    T = rail_table()
    x, y = int(round(start[0] * 256)), int(round(start[1] * 256))
    d, l = direction % 16, layer
    e = T['%d,%d' % (d, l)]
    if ((x >> 8) & 1, (y >> 8) & 1) != tuple(e['par']):
        raise ValueError('start %s not a valid rail end for direction %d (parity %s)' % (start, d, e['par']))
    seq = []
    for s in steps:
        if isinstance(s, str): s = (s, 1)
        k, n = s
        if k == 'left90': k, n = 'left', 4 * n
        if k == 'right90': k, n = 'right', 4 * n
        seq += [k] * n
    idxs, pieces = [], []
    for k in seq:
        e = T['%d,%d' % (d, l)]
        want = None
        for i, c in enumerate(e['c']):
            rid, pd, dx, dy, ox, oy, nd, nl = c
            if k == 'ramp' and rid == 44: want = i
            elif rid == 44: continue
            elif k == 'straight' and nd == d: want = i
            elif k == 'left' and nd == (d - 1) % 16: want = i
            elif k == 'right' and nd == (d + 1) % 16: want = i
            if want is not None: break
        if want is None: raise ValueError('no %s candidate at dir %d layer %d' % (k, d, l))
        rid, pd, dx, dy, ox, oy, nd, nl = e['c'][want]
        px, py = x - int(dx * 256), y - int(dy * 256)
        pieces.append((rid, px / 256, py / 256, pd, l))
        idxs.append((want, len(e['c'])))
        x, y, d, l = px + int(ox * 256), py + int(oy * 256), nd, nl
    return idxs, pieces, ((x / 256, y / 256), d, l)

def rail_piece_ends(rail_id, x, y, piece_dir, layer=0):
    """Both ends of an existing rail piece (entity id, position, LuaEntity.direction) as (end_pos, heading)
    where heading points AWAY from the piece - i.e. a valid `start, direction` to continue building there."""
    T = rail_table(); out = set()
    for k, e in T.items():
        d, l = map(int, k.split(','))
        if l != layer: continue
        for rid, pd, dx, dy, ox, oy, nd, nl in e['c']:
            if rid == rail_id and pd == piece_dir and rid != 44:
                out.add(((x + dx, y + dy), (d + 8) % 16)); out.add(((x + ox, y + oy), nd))
    return sorted(out)

def build_rail(start, direction, steps, layer=0, item_id=34, supports=(), mode=0, ghost=False):
    """BuildRail (205): drag the rail planner from `start` (rail end) heading `direction` along `steps`
    (see rail_plan).  Needs the rail planner item (rail 34 / rail-ramp 35, protoids item ids) in the cursor and
    the items in inventory.  supports = indices of elevated pieces that get a rail-support at their start end.
    mode 0 = normal (server checks reach to the LAST piece; nothing is built if out of reach or any piece is
    blocked); mode 1 = no reach check, everything becomes ghosts.  ghost=True = place ghosts (shift-drag).
    VERIFIED live 2.1.26: straight, curves, half-diagonals, closed loop driven by a train, ramps+elevated+supports."""
    idxs, pieces, _ = rail_plan(start, direction, steps, layer)
    bits = []; prev_elev = True
    for j, ((i, n), p) in enumerate(zip(idxs, pieces)):
        bits += _tbits(i, n)
        elev = p[0] in RAIL_ELEVATED
        if elev and prev_elev: bits.append(1 if j in supports else 0)
        prev_elev = elev
    data = mappos(*start) + u8(direction % 16) + u8(layer) + u16(item_id) + _bitbuf(bits) + u32v(len(pieces))
    return 205, u8(mode) + b(ghost) + data

# ---------------------------------------------------------------- blueprint setup (138-142)
def _compacted_indices(idx):
    """SetupBlueprintData::saveCompactedSortedIndices - only the empty list (single 0 byte) is derived/verified."""
    if idx: raise NotImplementedError('non-empty compacted index list not implemented (use empty = include all)')
    return b'\x00'
def setup_blueprint_data(label='', color=(1.0, 1.0, 1.0, 1.0), allow_manual_label_change=True, description='',
                         snap_to_grid=None, shift=(0, 0), position_relative_to_grid=None,
                         include_modules=True, include_fuel=True, include_entities=True, include_tiles=True,
                         include_station_names=True, include_trains=True, include_vehicles=True,
                         excluded_items=(), icons=(), excluded_entities=(), excluded_tiles=()):
    """SetupBlueprintData (field names from VariableToCode<SetupBlueprintData>):
    labelData{string label, 4x f32 color, bool allowManualLabelChange}, string description,
    optional<TilePosition> snapToGrid (bool + 2 i32), TilePosition blueprintShift (2 i32),
    [if snapToGrid: optional<TilePosition> positionRelativeToGrid], 7 bools include{Modules,Fuel,Entities,
    Tiles,StationNames,Trains,Vehicles}, set<IDWithQuality<Item>> excludedItems (u32v count),
    vector<SignalID> previewIcons (u32v count), compacted excludedEntities, compacted excludedTiles."""
    out = string(label) + b''.join(struct.pack('<f', c) for c in color) + b(allow_manual_label_change)
    out += string(description)
    if snap_to_grid is None: out += b(False)
    else: out += b(True) + i32(snap_to_grid[0]) + i32(snap_to_grid[1])
    out += i32(shift[0]) + i32(shift[1])
    if snap_to_grid is not None:
        if position_relative_to_grid is None: out += b(False)
        else: out += b(True) + i32(position_relative_to_grid[0]) + i32(position_relative_to_grid[1])
    out += b''.join(b(v) for v in (include_modules, include_fuel, include_entities, include_tiles,
                                   include_station_names, include_trains, include_vehicles))
    out += u32v(len(excluded_items)) + b''.join(id_q(i, q) for i, q in excluded_items)
    out += u32v(len(icons)) + b''.join(icons)
    return out + _compacted_indices(excluded_entities) + _compacted_indices(excluded_tiles)
def setup_blueprint(**kw):
    """SetupBlueprint (138): the 'Create blueprint' confirm button of the blueprint-setup GUI that opens after
    SelectBlueprintEntities (136) with an empty blueprint in the cursor.  icons must be NON-EMPTY (at least one
    preview SignalID, as the GUI auto-fills them) - with icons=() the server silently ignores the action."""
    return 138, setup_blueprint_data(**kw)
def reassign_blueprint(**kw):
    """ReassignBlueprint (142) = 'Select new contents' button of an OPENED blueprint item (OpenItem 74 on the
    blueprint in an inventory slot; opened_gui_type 5). Sends the blueprint's current settings (applied at once,
    e.g. a new label); server clears the cursor and puts a reassign selection tool (empty blueprint) in it.
    Then SelectBlueprintEntities (136) over the new area replaces the blueprint's contents in place (same
    item_number) and re-opens its GUI. VERIFIED live (3 -> 8 -> 3 entities, label changed).
    NOT valid from the setup GUI of a new blueprint (that leaves an empty blueprint)."""
    return 142, setup_blueprint_data(**kw)
def setup_single_blueprint_record(**kw):
    """SetupSingleBlueprintRecord (139): BlueprintSetupGui::confirm sends 139 instead of 138 when the setup was
    started for a BLUEPRINT-LIBRARY record (setup mode 2); the handler requires the top GuiTarget to be a library
    blueprint record (type 9, opened via OpenBlueprintRecord 143) and then updates the library shelf.
    Not used for play (inventory blueprints + 138/140/142 cover it); not live-verified."""
    return 139, setup_blueprint_data(**kw)

# ---------------------------------------------------------------- upgrade planner configuration (241/242)
# UpgradeIDBase: u8 type (0 entity, 1 item = module; >=2 throws / UpgradeDestination aborts -> NEVER send), u16 id.
# Quality filter = u8 quality (0 = any) + u8 comparator only if quality != 0 (CMP numbering).
def _qfilter(quality=0, comparator='='):
    return u8(quality) + (u8(CMP.get(comparator, comparator)) if quality else b'')
def select_mapper_slot_from(slot, entity_id=0, module_item_id=0, quality=0, comparator='=', module_entity_id=0,
                            module_entity_quality=0):
    """SelectMapperSlotFrom (241) on the OPENED upgrade planner: IDWithQualityFilter<UpgradeIDBase> from,
    IDWithQualityFilter<Entity> (module mapping: restrict to entity; 0 = none), u16 mapper slot (0-based)."""
    kind, ident = (1, module_item_id) if module_item_id else (0, entity_id)
    return 241, (u8(kind) + u16(ident) + _qfilter(quality, comparator) + u16(module_entity_id)
                 + _qfilter(module_entity_quality) + u16(slot))
def select_mapper_slot_to(slot, entity_id=0, module_item_id=0, quality=1, u16_=0, modules=()):
    """SelectMapperSlotTo (242): UpgradeDestination {UpgradeIDBase, u8 quality if id != 0, u16 (0),
    vector<IDWithQuality<Item>> modules (u32v count)}, u16 mapper slot."""
    kind, ident = (1, module_item_id) if module_item_id else (0, entity_id)
    out = u8(kind) + u16(ident) + (u8(quality) if ident else b'') + u16(u16_)
    out += u32v(len(modules)) + b''.join(id_q(i, q) for i, q in modules)
    return 242, out + u16(slot)

# ---------------------------------------------------------------- selector combinator / programmable speaker (176-179)
# Layouts from the Linux binary: SelectorCombinatorParameters::save(Serialiser&), ProgrammableSpeaker*::save.
SEL_OP = {'select': 0, 'count': 1, 'random': 2, 'quality-transfer': 3, 'stack-size': 4, 'rocket-capacity': 5,
          'quality-filter': 6, 'time': 7, 'quality-select': 8}   # VERIFIED live (RCON read-back of every op)
def signal_or_constant(sig=None, constant=0):
    """SignalOrConstant: bool is_signal, then SignalID (signal()) or i32 constant."""
    return b(True) + sig if sig is not None else b(False) + i32(constant)
def selector_parameters(operation='select', select_max=True, index_signal=None, index_constant=0,
                        index_comparator='=', random_update_interval=0, count_signal=None,
                        select_quality_from_signal=False, select_highest_quality=True, quality_source_static=0,
                        quality_source_signal=None, quality_destination_signal=None, quality_filter=0,
                        quality_filter_cmp='=', game_tick_signal=None, day_tick_signal=None,
                        day_length_signal=None):
    """SelectorCombinatorParameters (Serialiser order): u8 operation, bool select_max, SignalOrConstant index,
    u8 index_comparator (CMP), u32 random_update_interval, SignalID count_signal, bool select_quality_from_signal,
    u8 quality_source_static (0 = none), SignalIDBase quality_source_signal (no quality byte), SignalID
    quality_destination_signal, QualityCondition quality_filter (u8 quality [+u8 cmp]), SignalID game_tick,
    SignalID day_tick, SignalID day_length, bool select_highest_quality (written LAST, member @0x25).
    Signals are actions_adv.signal(...) bytes (None = empty)."""
    e = signal()
    return (u8(SEL_OP.get(operation, operation)) + b(select_max)
            + signal_or_constant(index_signal, index_constant) + u8(CMP.get(index_comparator, index_comparator))
            + u32(random_update_interval) + (count_signal or e) + b(select_quality_from_signal)
            + u8(quality_source_static) + (quality_source_signal or signal_base(0, 0))
            + (quality_destination_signal or e) + _qfilter(quality_filter, quality_filter_cmp)
            + (game_tick_signal or e) + (day_tick_signal or e) + (day_length_signal or e)
            + b(select_highest_quality))
def change_selector_combinator(**kw):
    """ChangeSelectorCombinatorParameters (176) on the OPENED selector combinator."""
    return 176, selector_parameters(**kw)
SPEAKER_MODE = {'local': 0, 'surface': 1, 'global': 2}
def change_programmable_speaker(volume=1.0, playback_mode='local', allow_polyphony=False,
                                volume_controlled_by_signal=False, volume_signal=None):
    """ChangeProgrammableSpeakerParameters (177): f32 playback_volume, u8 playback_mode, bool allow_polyphony,
    bool volume_controlled_by_signal, SignalID volume_signal_id."""
    return 177, (struct.pack('<f', volume) + u8(SPEAKER_MODE.get(playback_mode, playback_mode))
                 + b(allow_polyphony) + b(volume_controlled_by_signal) + (volume_signal or signal()))
def change_programmable_speaker_alert(show_alert=False, show_on_map=True, icon=None, message=''):
    """ChangeProgrammableSpeakerAlertParameters (178): bool show_alert, bool show_on_map, SignalID icon, string."""
    return 178, b(show_alert) + b(show_on_map) + (icon or signal()) + string(message)
def change_programmable_speaker_circuit(signal_value_is_pitch=False, stop_playing_sounds=False, instrument=0, note=0):
    """ChangeProgrammableSpeakerCircuitParameters (179): bool signal_value_is_pitch, bool stop_playing_sounds,
    u32 instrument_id, u32 note_id (0-based)."""
    return 179, b(signal_value_is_pitch) + b(stop_playing_sounds) + u32(instrument) + u32(note)


def set_use_inserter_filters(on=True):
    """SetUseInserterFilters (275, bool) on the OPENED inserter: the "Use filters" checkbox."""
    return 275, b(on)


def select_item_filter(item_id, slot=0, quality=0, comparator='='):
    """SelectItemFilter (231): SelectSlotParameters<IDWithQualityFilter<Item>> = filter (u16 id, u8 quality,
    [u8 cmp if quality]) + u16 slot (0-based) - e.g. an inserter filter slot of the OPENED entity; id 0 clears."""
    return 231, u16(item_id) + _qfilter(quality, comparator) + u16(slot)
