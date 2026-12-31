"""Core Nauvis input-action encoders (Factorio 2.1.26 + Space Age).

Each function returns (InputActionType id, data bytes) for fnet.Client.queue_action(*a).
Layouts come from the engine's own loaders (InputAction::loadConstructActionData and the
per-struct Deserialiser ctors in the Linux binary, see ACTIONS_core.md), checked with
re/emu.py (the Windows engine's loader, emulated) and live on a test server.

Conventions
- Positions are MapPosition = two FixedPointNumber<int32, 8 bits>: round(v*256) as <i.
- Prototype ids (item/recipe/entity/technology/tile/quality) are the server's runtime ids,
  read from the downloaded map's prototype-id mapping: see protoids.ProtoIDs.
- Direction: u8, 16-way (north 0, east 4, south 8, west 12).
- An ItemLoc (RelativeItemStackLocation) names an inventory slot: source + inventory index
  + slot index. Source values (enum RelativeItemStackLocation::Source):
  0 Empty, 1 PlayerInventory (character inventories; inventory = defines.inventory.character_*),
  2 PlayerExternalInventory, 4 EntityInventory (the opened entity; inventory = defines.inventory.*
  of that entity, e.g. fuel 1, chest 1, crafter_input 2 / crafter_output 3 (furnaces and
  assemblers), lab_input 2, turret_ammo 1, car_trunk 2), 5 VehicleInventory, 6 OpenedItemInventory,
  7 OpenedEquipmentInventory, 8 OpenedOtherPlayerInventory, 11 PlayerQuickBar,
  12 OpenedEditorCharacterInventory.
- Item "signature" in cursor/stack actions = IDWithQuality(item u16 [+ quality u8 if item!=0])
  + u64 item_number (0 for plain items; the stack's unique item number for items with
  data, e.g. partly used magazines). The server sanitises: if the signature does not match
  the slot it searches the same inventory for a matching stack.
"""
import struct

# ---------------------------------------------------------------- type ids (re/enum_InputActionType.txt)
STOP_WALKING = 1; BEGIN_MINING = 2; STOP_MINING = 3; TOGGLE_DRIVING = 4; OPEN_GUI = 5
SELECTED_ENTITY_CLEARED = 9; CLEAR_CURSOR = 10; COPY_ENTITY_SETTINGS = 15; PASTE_ENTITY_SETTINGS = 16
SELECT_NEXT_VALID_GUN = 36; CLOSE_GUI = 61; OPEN_CHARACTER_GUI = 62; DROP_ITEM = 68; BUILD = 69
START_WALKING = 70; BEGIN_MINING_TERRAIN = 71; CHANGE_RIDING_STATE = 72; CURSOR_TRANSFER = 79
CURSOR_SPLIT = 80; STACK_TRANSFER = 81; INVENTORY_TRANSFER = 84; CRAFT = 86; CHANGE_SHOOTING_STATE = 88
SETUP_ASSEMBLING_MACHINE = 89; SELECTED_ENTITY_CHANGED = 90; STACK_SPLIT = 92; INVENTORY_SPLIT = 93
CHANGE_HEADING_RIDING_STATE = 73; CANCEL_CRAFT = 94; SET_FILTER = 95; START_RESEARCH = 100; SET_INVENTORY_BAR = 127; BUILD_TERRAIN = 181
CANCEL_RESEARCH = 206; MOVE_RESEARCH = 207; QUICK_BAR_SET_SLOT = 245; QUICK_BAR_PICK_SLOT = 246
SELECTED_ENTITY_CHANGED_BASED_ON_UNIT_NUMBER = 270; FAST_ENTITY_TRANSFER = 280; ROTATE_ENTITY = 281
FAST_ENTITY_SPLIT = 283; SET_INSERTER_MAX_STACK_SIZE = 289

# directions
NORTH, NORTHEAST, EAST, SOUTHEAST, SOUTH, SOUTHWEST, WEST, NORTHWEST = 0, 2, 4, 6, 8, 10, 12, 14

# RelativeItemStackLocation::Source
SRC_EMPTY, SRC_PLAYER, SRC_PLAYER_EXTERNAL, SRC_ENTITY, SRC_VEHICLE = 0, 1, 2, 4, 5
SRC_OPENED_ITEM, SRC_OPENED_EQUIPMENT, SRC_OTHER_PLAYER, SRC_QUICKBAR, SRC_EDITOR_CHARACTER = 6, 7, 8, 11, 12

# defines.inventory (2.x numbering) - the commonly used ones
INV_CHARACTER_MAIN, INV_CHARACTER_GUNS, INV_CHARACTER_AMMO, INV_CHARACTER_ARMOR = 1, 3, 4, 5
INV_CHARACTER_VEHICLE, INV_CHARACTER_TRASH = 7, 8
INV_FUEL, INV_BURNT_RESULT = 1, 6
INV_CHEST = 1
INV_CRAFTER_INPUT, INV_CRAFTER_OUTPUT, INV_CRAFTER_MODULES = 2, 3, 4   # furnaces + assemblers (2.x 'crafter_*')
INV_FURNACE_SOURCE, INV_FURNACE_RESULT, INV_FURNACE_MODULES = 2, 3, 4
INV_ASSEMBLER_INPUT, INV_ASSEMBLER_OUTPUT, INV_ASSEMBLER_MODULES = 2, 3, 4
INV_LAB_INPUT, INV_LAB_MODULES = 2, 3
INV_TURRET_AMMO = 1
INV_CAR_TRUNK, INV_CAR_AMMO = 2, 3

# ShootingState::State
SHOOT_NONE, SHOOT_ENEMIES, SHOOT_SELECTED = 0, 1, 2
# RidingState
RIDE_LEFT, RIDE_STRAIGHT, RIDE_RIGHT = 0, 1, 2
ACC_NOTHING, ACC_ACCELERATING, ACC_BRAKING, ACC_REVERSING = 0, 1, 2, 3

QUALITY_NORMAL = 1   # id of 'normal' quality (ProtoIDs.quality['normal'])


def fp(v):
    """FixedPointNumber<int,8>: 1/256 tile units, signed 32-bit."""
    return struct.pack('<i', int(round(v * 256)))


def pos(x, y):
    return fp(x) + fp(y)


def b(v):
    return b'\x01' if v else b'\x00'


def item_with_quality(item_id, quality=QUALITY_NORMAL):
    """IDWithQuality<ItemPrototype>: u16 id, then u8 quality only when id != 0."""
    return struct.pack('<H', item_id) + (bytes([quality]) if item_id else b'')


def item_loc(source, inventory, slot):
    """RelativeItemStackLocation: [u8 is_empty_location=0][u8 inventory][u16 slot][u8 source].
    (When the first byte is non-zero the engine skips inventory/slot: 0xFF/0xFFFF.)"""
    return b'\x00' + bytes([inventory]) + struct.pack('<H', slot) + bytes([source])


def player_slot(slot, inventory=INV_CHARACTER_MAIN):
    return item_loc(SRC_PLAYER, inventory, slot)


def entity_slot(slot, inventory):
    """A slot of the currently opened entity's inventory."""
    return item_loc(SRC_ENTITY, inventory, slot)


NO_SIGNATURE = 0xFFFFFFFFFFFFFFFF   # item_id 0 + this item_number: engine skips the signature check


def item_signature(item_id=0, quality=QUALITY_NORMAL, item_number=0):
    """item_number: LuaItemStack.item_number of the slot's stack (items with data: vehicles,
    armor, blueprints, magazines in use...), else 0. item_id=0 with item_number=NO_SIGNATURE
    means 'whatever is in that slot' (Controller::sanitizeClientItemStackLocation returns the
    location unchanged)."""
    return item_with_quality(item_id, quality) + struct.pack('<Q', item_number)


# ---------------------------------------------------------------- movement / selection
def start_walking(dx, dy):
    """dx, dy: direction vector, e.g. (1,0) east, (0,-1) north, (0.7071,0.7071) south-east."""
    return START_WALKING, struct.pack('<dd', dx, dy)


def stop_walking():
    return STOP_WALKING, b''


def selected_entity_changed(x, y):
    """Mouse hover over map position (x,y): selects the entity there (absolute form)."""
    return SELECTED_ENTITY_CHANGED, pos(x, y)


def selected_entity_changed_unit(unit_number):
    """Select an entity by unit number. Works for moving entities (car verified; also units,
    characters, spidertrons); for a static chest it did NOT select - use the position form."""
    return SELECTED_ENTITY_CHANGED_BASED_ON_UNIT_NUMBER, struct.pack('<Q', unit_number)


def selected_entity_cleared():
    return SELECTED_ENTITY_CLEARED, b''


# ---------------------------------------------------------------- mining
def begin_mining():
    """Start mining the currently *selected* entity (resource, tree, rock, own building).
    Mining continues while held; send stop_mining() to release."""
    return BEGIN_MINING, b''


def stop_mining():
    return STOP_MINING, b''


def begin_mining_terrain(x, y):
    """Mine the tile at position (MiningTarget type 3, MapPosition; tile = floor). VERIFIED (adv agent):
    works only while the cursor holds a TILE ITEM (e.g. stone-brick / concrete / landfill; engine
    ManualMiner::performMining checks the cursor item's place-as-tile result, as in 2.0 'hold a tile
    item + right click'), tile in reach. Stone-path (226,30) -> dirt, +1 stone-brick. Send stop_mining() after."""
    return BEGIN_MINING_TERRAIN, pos(x, y)


# ---------------------------------------------------------------- crafting
def craft(recipe_id, count=1):
    """CraftData: recipe u16 (ProtoIDs.recipe[name]), count u32. Verified (wooden-chest x4)."""
    return CRAFT, struct.pack('<HI', recipe_id, count)


def cancel_craft(queue_index, count=1):
    """CancelCraftOrder: crafting-queue index u16 (0-based: 0 = first queue entry), count u32.
    Verified: queue [wooden-chest x4], cancel_craft(0, 2) -> 2 left, wood refunded."""
    return CANCEL_CRAFT, struct.pack('<HI', queue_index, count)


# ---------------------------------------------------------------- cursor / inventory
def cursor_transfer(loc, item_id=0, quality=QUALITY_NORMAL, item_number=0):
    """Left click on an inventory slot: pick the stack into the cursor, or put/swap the cursor
    stack into the slot. item_id/quality/item_number = what is in the slot (0 = empty slot)."""
    return CURSOR_TRANSFER, item_signature(item_id, quality, item_number) + loc


def cursor_split(loc, item_id=0, quality=QUALITY_NORMAL, item_number=0):
    """Right click on a slot: pick half the stack (or put one item from the cursor)."""
    return CURSOR_SPLIT, item_signature(item_id, quality, item_number) + loc


def clear_cursor():
    """Q with item in hand: return the cursor stack to the inventory."""
    return CLEAR_CURSOR, b''


def _transfer(t, loc, item_id, quality, item_number, target):
    return t, item_signature(item_id, quality, item_number) + loc + bytes([target])


def stack_transfer(loc, item_id, quality=QUALITY_NORMAL, item_number=0, target=0):
    """Shift+click a slot: move that stack to the other side (opened entity <-> character)."""
    return _transfer(STACK_TRANSFER, loc, item_id, quality, item_number, target)


def inventory_transfer(loc, item_id, quality=QUALITY_NORMAL, item_number=0, target=0):
    """Ctrl+click a slot: move all items of that kind to the other side."""
    return _transfer(INVENTORY_TRANSFER, loc, item_id, quality, item_number, target)


def stack_split(loc, item_id, quality=QUALITY_NORMAL, item_number=0, target=0):
    """Shift+right click: move half the stack."""
    return _transfer(STACK_SPLIT, loc, item_id, quality, item_number, target)


def inventory_split(loc, item_id, quality=QUALITY_NORMAL, item_number=0, target=0):
    """Ctrl+right click: move half of all items of that kind."""
    return _transfer(INVENTORY_SPLIT, loc, item_id, quality, item_number, target)


def fast_entity_transfer(from_player=True):
    """Ctrl+click the selected entity. With an item in hand it inserts the hand stack (fuel /
    ingredients / chest), with an empty hand it takes the entity's output. The bool: the
    handler only consults it on the cursor-item path (upgrade-by-click logic); True = single
    click. Verified: True inserted coal into furnace/car; False with empty hand took plates."""
    return FAST_ENTITY_TRANSFER, b(from_player)


def fast_entity_split(from_player=True):
    """Ctrl+right click the selected entity: insert half the hand stack (verified 80 -> 40)."""
    return FAST_ENTITY_SPLIT, b(from_player)


def drop_item(x, y):
    """Z: drop one item from the cursor stack at (x,y) (onto ground / belt / into entity).
    Live: the server only drops when the cursor hovers there, i.e. send
    selected_entity_changed(x, y) first (as the real client's mouse move does)."""
    return DROP_ITEM, pos(x, y)


def set_filter(loc, item_id, quality=0, comparator=0):
    """Middle-click filter on a slot: IDWithQualityFilter = item u16, quality u8 (0 = any),
    comparator u8 only if quality != 0. item_id 0 clears."""
    d = struct.pack('<H', item_id) + bytes([quality]) + (bytes([comparator]) if quality else b'')
    return SET_FILTER, loc + d


def set_inventory_bar(loc):
    """Limit (bar) of an inventory: loc.slot = number of usable slots."""
    return SET_INVENTORY_BAR, loc


def quick_bar_pick_slot(page, slot, pick_ghost_cursor=False, cursor_split=False):
    """Press a quickbar key: QuickBarSlotLocation(page u8, slot u8), pickGhostCursor, cursorSplit."""
    return QUICK_BAR_PICK_SLOT, bytes([page, slot]) + b(pick_ghost_cursor) + b(cursor_split)


# ---------------------------------------------------------------- building
def build(x, y, direction=NORTH, drag_from=None, mode=0, flags=0x10):
    """Place the cursor item at (x,y) (entity centre in tiles).
    BuildParameters: pos, Direction u8, [bool has_drag][if 1: bool, prev pos], BuildMode u8
    (0 normal, 1 forced (shift ghost), 2 superforced), flags u8 (the real client sends 0x10
    for an ordinary click; bit7 = blueprint parameters follow)."""
    d = pos(x, y) + bytes([direction])
    if drag_from is None:
        d += b'\x00'
    else:
        d += b'\x01\x01' + pos(*drag_from)
    return BUILD, d + bytes([mode, flags])


def rotate_entity(reverse=False):
    """R on the selected entity (Shift+R = reverse)."""
    return ROTATE_ENTITY, b(reverse)


def build_terrain(x, y, size=1, direction=NORTH, b1=False, mode=0, b2=False):
    """Place tile item from cursor (landfill/concrete/stone brick).
    BuildTerrainParameters: pos, Direction u8, size u8 (terrain building size: 1 = 1x1,
    3 = 3x3 verified), bool, u8, bool (meaning of the last three not determined; 0 works).
    Send selected_entity_changed(x, y) first like the real mouse."""
    return BUILD_TERRAIN, pos(x, y) + bytes([direction, size]) + b(b1) + bytes([mode]) + b(b2)


def copy_entity_settings():
    return COPY_ENTITY_SETTINGS, b''


def paste_entity_settings():
    return PASTE_ENTITY_SETTINGS, b''


def set_inserter_max_stack_size(n):
    return SET_INSERTER_MAX_STACK_SIZE, bytes([n])


# ---------------------------------------------------------------- GUIs
def open_gui():
    """Click the selected entity: open its GUI."""
    return OPEN_GUI, b''


def open_character_gui(flag=True):
    """E key. The real client sends 01."""
    return OPEN_CHARACTER_GUI, b(flag)


def close_gui(b0=False, b1=True):
    """Close the opened GUI. The real client sends 00 01."""
    return CLOSE_GUI, b(b0) + b(b1)


def setup_assembling_machine(recipe_id, quality=QUALITY_NORMAL):
    """Choose recipe in the opened assembler GUI. IDWithQuality<Recipe>; recipe 0 = reset."""
    return SETUP_ASSEMBLING_MACHINE, struct.pack('<H', recipe_id) + (bytes([quality]) if recipe_id else b'')


# ---------------------------------------------------------------- research
def quick_bar_set_slot(page, slot, clear=False, swap_from=None):
    """QuickBarSetSlot (245): u8 page, u8 slot (0-based), bool clear, u8 swap page, u8 swap slot (0xff,0xff = none).
    No swap/clear: assigns the CURSOR item (filter) to the slot. swap_from=(page, slot): drag one quickbar slot
    onto another (swaps them; the cursor is cleared as in the GUI). VERIFIED live (RCON get_quick_bar_slot)."""
    sp, ss = swap_from if swap_from is not None else (0xFF, 0xFF)
    return 245, bytes([page, slot, 1 if clear else 0, sp, ss])


def move_research(tech_id, new_index, level=0):
    """MoveResearch (207): TechnologyWithCount (u16 tech, u32 level; 0 for normal techs), u32 new queue index
    (0-based). VERIFIED live (research_queue order)."""
    return 207, struct.pack('<HII', tech_id, level, new_index)


def start_research(tech_id):
    """Add technology to the research queue / start it."""
    return START_RESEARCH, struct.pack('<H', tech_id)


def cancel_research(tech_id, extra=0):
    """Remove a technology from the research queue. tech u16 + u32 (0 works; meaning unknown)."""
    return CANCEL_RESEARCH, struct.pack('<HI', tech_id, extra)


# ---------------------------------------------------------------- combat / vehicles
def change_shooting_state(state, x, y):
    """Space / mouse: ShootingState(state u8, target pos). SHOOT_ENEMIES (Space) auto-targets
    enemies; SHOOT_SELECTED (C / left click) shoots the entity at (x,y) - hover it first with
    selected_entity_changed (verified on a tree; empty ground does not fire). The real client
    re-sends state 2 with the new mouse position every tick the mouse moves; send SHOOT_NONE
    to stop."""
    return CHANGE_SHOOTING_STATE, bytes([state]) + pos(x, y)


def select_next_valid_gun():
    return SELECT_NEXT_VALID_GUN, b''


def toggle_driving():
    """Enter / leave the nearest vehicle."""
    return TOGGLE_DRIVING, b''


def change_riding_state(direction=RIDE_STRAIGHT, acceleration=ACC_NOTHING):
    """WASD in a vehicle. RidingState: u8 direction (0 left, 1 straight, 2 right),
    u8 acceleration (0 nothing, 1 accelerating, 2 braking, 3 reversing).
    Live: acceleration verified; the direction byte had no visible steering effect on a car
    in our tests - steer with change_heading_riding_state()."""
    return CHANGE_RIDING_STATE, bytes([direction, acceleration])


def change_heading_riding_state(dx, dy):
    """Vehicle 'heading' input: Vector(double x, double y) = desired travel direction in map
    coordinates (y down = south); the engine converts it to steering + acceleration
    (Player::updateHeadingRidingState). (0, 0) releases. Verified: car turned east / south."""
    return CHANGE_HEADING_RIDING_STATE, struct.pack('<dd', dx, dy)


# ---------------------------------------------------------------- self check with the engine's loader
def emu_check(action, emu=None):
    """Parse with factorio.exe's own loader (re/emu.py) and re-serialise; returns
    (consumed_all, reserialised == data)."""
    import os, sys
    sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', 're'))
    from emu import Emu
    e = emu or Emu()
    t, data = action
    hdr = (bytes([t]) if t < 255 else b'\xff' + struct.pack('<H', t)) + b'\x01'
    tt, pl, end, out = e.roundtrip(hdr + data + b'\x07' * 16, 0, 0xffff)
    return tt == t and end == len(hdr) + len(data), out == data


DECONSTRUCT = 132; CANCEL_DECONSTRUCT = 161


def deconstruct(x1, y1, x2, y2, selection_mode=None, entity_selection_mode=0, skip_fog_of_war=False,
                orientation=0, cancel=False):
    """Drag the deconstruction planner held in the cursor over an area (cancel=True: shift-drag,
    CancelDeconstruct). SelectDeconstructData = BoundingBox (left_top, right_bottom as 4 fixed
    points + u32 orientation), u8 EntitySelectionMode, bool skip_fog_of_war, u8 SelectionMode.
    WARNING: SelectionMode 0 is invalid and CRASHES the server (SelectionToolPrototype.cpp:485
    'Unknown enum value: 0') - never send it."""
    if selection_mode is None:
        selection_mode = 2 if cancel else 1   # verified: mark = 1 (select), cancel = 2 (alt-select)
    assert selection_mode != 0
    return (CANCEL_DECONSTRUCT if cancel else DECONSTRUCT,
            pos(x1, y1) + pos(x2, y2) + struct.pack('<IBBB', orientation, entity_selection_mode,
                                                    1 if skip_fog_of_war else 0, selection_mode))


# ---------------------------------------------------------------- added by the coverage pass (2026-12-08)
START_REPAIR = 131


def start_repair(x, y):
    """Left click at a damaged entity with a repair pack in the cursor."""
    return START_REPAIR, pos(x, y)


USE_ITEM = 125; EDIT_DISPLAY_PANEL = 324


def use_item(x, y):
    """Use the capsule held in the cursor at map position (x, y): throw a grenade / poison / slowdown
    capsule / cliff explosives / combat-robot capsule, or eat raw fish (left click with it in hand).
    Payload = MapPosition (two FixedPoint<int,8>), loader 0xc1 in re/ltypes.txt."""
    return USE_ITEM, pos(x, y)


def edit_display_panel(text):
    """Set the text of the opened display panel (open its GUI first). Payload = string
    (u32v length + utf-8), InputActionLoadHelpers::loadConstruct<std::string>."""
    t = text.encode('utf-8')
    n = len(t)
    return EDIT_DISPLAY_PANEL, (bytes([n]) if n < 0xFF else b'\xff' + struct.pack('<I', n)) + t


SWITCH_POWER_SWITCH_STATE = 273


def switch_power_switch_state(on):
    """Flip the switch in the opened power switch GUI (bool, same loader as SwitchConstantCombinatorState)."""
    return SWITCH_POWER_SWITCH_STATE, b(on)


CUSTOM_INPUT = 197


def custom_input(input_id, x=0.0, y=0.0):
    """CustomInput (197): a mod/base custom key binding was pressed. Layout (CustomInputData::CustomInputData,
    linux 0x25ba8f0): ID<CustomInputPrototype> u16, cursor map position (fixed 24.8 x,y), cursor display
    position i32 x,y, direction u8 (0x10 = none), bool has_selected_prototype (+data), u32 (unused 0), bool.
    Emulator round-trip OK.  input_id from protoids by_type['custom-input'] (e.g. crash-site-skip-cutscene = TAB)."""
    return CUSTOM_INPUT, (struct.pack('<H', input_id) + pos(x, y) + struct.pack('<ii', 0, 0) + bytes([0x10])
                          + b'\0' + struct.pack('<I', 0) + b'\0')
