# Core Nauvis input actions — encoders, layouts, evidence (Factorio 2.1.26 + Space Age)

> 历史协议参考。文中提及的调试输出、程序文件和早期测试记录不随仓库分发。实际接口以当前 client 源码为准。

Code: `client/actions_core.py` (pure functions → `(type_id, data)` for `fnet.Client.queue_action(*a)`),
prototype ids: `client/protoids.py`, live harness: `client/acttest.py`, tests: `client/tests_core/t*.py`
(`tests_core/run_all.sh`, last results in `tests_core/last_run.txt`).

## How each layout was derived / verified
1. **Engine loader**: `InputAction::loadConstructActionData` (Linux `re/factorio_linux` 0x2613b10; Windows
   0x140b8d250). `re/ltypes.py` resolves its jump table → per-type loader for all 359 types (`re/ltypes.txt`);
   `re/ldis.py` / `re/lflow.py` disassemble any Linux function by name (symbols from `re/linux_syms.txt`).
2. **Emulator**: every encoder output is parsed + re-serialised by factorio.exe's own loader
   (`actions_core.emu_check`, `client/_emucheck.py`): all 45 encoders consume exactly their bytes and round-trip.
3. **Real-client ground truth** (`captures/human3.ticks.pkl`, user playing): our encoders reproduce the captured
   bytes exactly for Build (incl. drag form), CursorTransfer, StackTransfer, Craft, CloseGui, OpenCharacterGui,
   ChangeShootingState, SelectedEntityChanged, DropItem (layout).
4. **Live**: private server `hp-test-core` (`server_core/start.sh`, UDP 34198, RCON 27101, pw file
   `server_core/data/config/rconpw`), action logging on. For each test the server log shows
   `Action performed [tick 0 <Type>]`, the client stays connected, and an RCON read shows the effect.
   RCON was used **only** for test setup/verification: clearing/granting inventory items (`p.insert`),
   teleporting next to targets, spawning a tree/car target, marking two gating techs researched
   (automation-science-pack, electronics), setting a quickbar slot, reading state.

Timing note: our closures are scheduled ~latency (≈32) ticks ahead of the server; an effect is visible
only after the server reaches that tick (`acttest.act()` waits for it).

## Prototype-id rule (no RCON needed)
Ids in actions are the server's runtime prototype ids (`ID<XPrototype,u16>` read as raw u16; quality u8).
The downloaded map's `level-init.dat` (or `level.dat0`) contains the server's id mapping
(`PrototypeMigrationList::saveOriginalMappingOfUsedIDs`): a sequence of families, each
`[count][ (str type) [count] (str name, id)* ]*` with count/id width = the family's id width (u8/u16/u32),
strings `[u8 len]`. Family order is fixed, but every group carries its prototype *type*, so
`protoids.ProtoIDs(map_zip)` classifies families by type names (`item`, `recipe`, `technology`, `tile`,
`fluid`, `quality`, entity types…). Mapping is complete (342 items, 662 recipes, 1029 entities, 277 techs,
153 tiles = the server's `prototypes.*` counts) and identical across three different maps (human1, human3,
core test map) — it is determined by the mod set. Quality ids: normal 1, uncommon 2, rare 3, epic 4, legendary 5.
Verified through effects: recipe wooden-chest=1, tech automation=18, items stone-furnace=98, iron-plate=141, …

## Common sub-structures
- `MapPosition` = 2× FixedPoint `<i` (value·256).  `Direction` u8 0..15 (N 0, E 4, S 8, W 12; ≥16 rejected).
- `IDWithQuality<Item|Recipe>` = u16 id, then u8 quality **only if id ≠ 0**.
- `RelativeItemStackLocation` (ItemLoc) = `u8 flag(0) | u8 inventory | u16 slot | u8 source` (flag≠0 → no
  inventory/slot bytes). `source`: 0 Empty, 1 player inventories (inventory = defines.inventory.character_*:
  main 1, guns 3, ammo 4, armor 5, vehicle 7, trash 8), 2 PlayerExternal, 4 **opened entity** (fuel 1, chest 1,
  crafter_input 2, crafter_output 3, crafter_modules 4, lab_input 2, turret_ammo 1, car_trunk 2…),
  5 Vehicle, 6 OpenedItem, 7 OpenedEquipment, 8 OtherPlayer, 11 QuickBar, 12 EditorCharacter.
  Slot is 0-based.
- Item signature (cursor/stack actions) = IDWithQuality + `u64 item_number` (0 for plain items; the stack's
  `item_number` for items with data — car verified: id-only signature fails, item_number 8 works).
  `item_id 0 + item_number 0xFFFF…FF` = "no signature" (engine `sanitizeClientItemStackLocation` returns
  the location unchanged) — verified to pick the car too.

## Action table
| id | name | payload | derived | live result |
|---|---|---|---|---|
| 70 | StartWalking | `<dd` direction | earlier | Y (earlier) |
| 1 | StopWalking | — | earlier | Y |
| 90 | SelectedEntityChanged | MapPosition | loader + capture `56160000c6200000` | Y – needed before BeginMining/OpenGui/DropItem/shoot |
| 270 | SelectedEntityChangedBasedOnUnitNumber | u64 unit_number | loader + capture | Y for a car (moving entity); a chest was NOT selected by unit number |
| 9 | SelectedEntityCleared | — | loader | Y |
| 2 / 3 | BeginMining / StopMining | — (mines the *selected* entity) | loader, capture | Y: iron-ore, tree→wood, big-sand-rock→stone, own belt picked up |
| 71 | BeginMiningTerrain | MapPosition | loader (sets mining target type 3) + ManualMiner RE | Y (adv agent): **only with a tile item (e.g. stone-brick) in the cursor**; stone-path → dirt, +1 brick. See ACTIONS_adv.md |
| 86 | Craft | u16 recipe, u32 count | loader + capture `010001000000` | Y wooden-chest ×4 queued and crafted |
| 94 | CancelCraft | u16 queue index (**0-based**), u32 count | loader | Y (index 1 had no effect; index 0 count 2 → 2 left, wood refunded) |
| 62 | OpenCharacterGui | bool (client sends 1) | loader + capture | Y opened_gui_type=controller |
| 61 | CloseGui | bool, bool (client sends `00 01`) | loader + capture | Y |
| 5 | OpenGui | — (opens selected entity) | loader + capture | Y furnace, assembler, chest, lab, car |
| 79 | CursorTransfer | signature + ItemLoc | loader + capture (byte-identical) | Y pick stack into hand; put hand into empty entity slot (coal → furnace fuel) |
| 80 | CursorSplit | signature + ItemLoc | loader | Y takes half (29 → 15) |
| 10 | ClearCursor | — | loader | Y |
| 81 | StackTransfer | signature + ItemLoc + u8 target | loader + capture (byte-identical) | Y player→furnace, player→lab, entity→player (target 0) |
| 84 | InventoryTransfer | same | loader | Y all plates → assembler |
| 92 | StackSplit | same | loader | Y half stack → assembler |
| 93 | InventorySplit | same | loader | Y chest→player half (40 → 20) |
| 280 | FastEntityTransfer | bool | loader + handler | Y hand coal → furnace / car fuel; empty hand → takes plates |
| 283 | FastEntitySplit | bool | loader | Y half of hand (80 → 40) into chest; fuel drill/furnace |
| 68 | DropItem | MapPosition | loader + capture | Y **only after SelectedEntityChanged at that position** (without hover nothing drops) |
| 69 | Build | MapPosition, Direction, `u8 has_drag [u8, MapPosition]`, u8 build_mode, u8 flags (client: 0x10; bit7 ⇒ blueprint params follow) | loader + 2 captures (byte-identical) | Y furnace, belt (east), assemblers, chests, car, burner drill (east), inserter, pole, lab |
| 281 | RotateEntity | bool reverse | loader | Y belt E→S (false) S→E (true); inserter |
| 89 | SetupAssemblingMachine | IDWithQuality<Recipe> (0 = reset) | loader | Y iron-gear-wheel |
| 15 / 16 | Copy/PasteEntitySettings | — (selected entity) | loader + capture | Y recipe copied to 2nd assembler |
| 95 | SetFilter | ItemLoc + u16 item + u8 quality (+u8 comparator if quality≠0) | loader | Y main-inventory slot filter iron-gear-wheel |
| 127 | SetInventoryBar | ItemLoc (slot = number of usable slots) | loader | Y chest bar 5 (get_bar 6) |
| 100 | StartResearch | u16 technology | loader | Y automation current; logistics queued 2nd |
| 206 | CancelResearch | u16 technology + u32 (0) | loader | Y removed from queue |
| 88 | ChangeShootingState | u8 state (0 none, 1 enemies, 2 selected), MapPosition | loader + capture | Y pistol/SMG at a hovered tree (ammo 50→43); empty ground does not fire |
| 36 | SelectNextValidGun | — | loader | Y gun index 1↔2 (needs ammo for the gun) |
| 4 | ToggleDriving | — | loader | Y enter / leave car |
| 72 | ChangeRidingState | u8 direction (0 L,1 S,2 R), u8 acceleration (0 none,1 acc,2 brake,3 reverse) | loader, handler | acceleration Y (forward, reverse, brake); **direction had no steering effect** |
| 73 | ChangeHeadingRidingState | Vector `<dd` desired heading (0,0 = release) | loader | Y car turned to east (orientation 0.25) / south |
| 246 | QuickBarPickSlot | u8 page, u8 slot, bool pick_ghost, bool cursor_split | loader + VariableToCode strings | Y page 0 slot 0 → stone-brick in hand |
| 181 | BuildTerrain | MapPosition, Direction, u8 size, bool, u8, bool | loader | Y stone-brick → stone-path, size 1 and size 3 (9 tiles) |
| 132 / 161 | Deconstruct / CancelDeconstruct | BoundingBox (4 fixed + u32 orientation), u8 EntitySelectionMode, bool skip_fog, u8 SelectionMode | loader + handler | Y mark 2 chests (mode 1); cancel with CancelDeconstruct mode 2 (mode 1 did nothing). **SelectionMode 0 crashed the server** |
| 289 | SetInserterMaxStackSize | u8 | loader | emu only (needs research) |
| 245 | QuickBarSetSlot | u8 page, u8 slot, bool clear, u8 swap_page, u8 swap_slot (0xff,0xff = set from cursor) | Linux save + QuickBarSlotLogic::quickBarSetSlot, emu, live | Y set from cursor / swap / clear (RCON get_quick_bar_slot). `quick_bar_set_slot` |
| 207 | MoveResearch | TechnologyWithCount (u16 tech, u32 level, 0 for normal techs), u32 new queue index (0-based) | Linux save, emu, live | Y queue reorder (RCON research_queue). `move_research` |

## Lessons / warnings
- A malformed payload can **crash the server** (Deconstruct with SelectionMode 0 → `Unknown enum value: 0`,
  SIGABRT). Never send an unverified layout to a real server; validate with `emu_check` and the test server first.
- Hover first: the server uses the player's last cursor position (SelectedEntityChanged) for DropItem and
  (as the real client does) mining/opening/shooting. Building did not need it.
- `p.selected` / `p.riding_state` read via RCON did not reflect our hover / riding input on the server;
  verify with effects instead.
- Real client selection uses compressed forms (`…VeryClose` 1 byte, `…VeryClosePrecise` 2, `…Relative` 4 —
  relative to the previous selection position); we use the absolute form (90), which the real client also sends.

## Last full run (`tests_core/run_all.sh` → `tests_core/last_run.txt`)
65 checks PASS, 2 FAIL in the full sequential run: BeginMiningTerrain (open, see above), and one shooting check.
That shooting check failed because state left over from earlier tests blocked the spawned target tree;
rerun on its own, t06 passes 9/9. t10 also passes on its own (5/5); in the full run it hit an error caused by
leftover entities at the reused spot. The tests share one map and leave entities behind; when a check
fails after a sequential run, rerun that test by itself before assuming the encoder is wrong.
