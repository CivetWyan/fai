"""skills_ext.py - extra atomic hand actions (vehicles, armor/equipment grid, remote view).

Same rules as skills.py: only real-client input actions (actions_core / actions_adv), effects
confirmed from the visibility-filtered mirror perception.  No positions or targets are chosen here:
the caller names exactly what to act on.  Run:  python hp.py do <skill> '<json>'
"""
import time

import actions_adv as AA
import actions_core as A
import skills as S
from skills import (SkillError, P, clear_hand, cursor, do, gd, inv_slots, me, selfp, send, skill, wait_fresh)


def wait_until(hp, pred, timeout, what, every=0.2, **info):
    end = time.time() + timeout
    while time.time() < end:
        S.check_cancel(hp)
        v = pred()
        if v:
            return v
        time.sleep(every)
    raise SkillError(f"timeout waiting for {what}", **info)


def _where(hp):
    s = selfp(hp)
    return {k: s.get(k) for k in ("surface", "physical_surface", "physical_planet", "physical_platform", "controller",
                                  "physical_controller", "pos", "physical_pos", "remote_view")}


def prepick(hp, item):
    """put `item` into the hand.  Items with entity data (car, armor...) carry an item_number the
    perception does not export: picked with the engine's 'no signature' form, which the real client
    also accepts.  Ordinary items: skills.pick_to_cursor."""
    cur = cursor(hp)
    if cur and cur.get("name") == item:
        return cur
    if (gd()["items"].get(item) or {}).get("type") not in ("item-with-entity-data", "armor", "item-with-inventory",
                                                           "spidertron-remote"):
        return S.pick_to_cursor(hp, item)
    clear_hand(hp)
    sl = inv_slots(hp, item)
    if not sl:
        raise SkillError(f"no {item} in inventory")
    do(hp, A.open_character_gui(), A.cursor_transfer(A.player_slot(sl[0][0]), 0, item_number=A.NO_SIGNATURE),
       A.close_gui(), kinds=("self", "inv"))
    cur = cursor(hp)
    if not cur or cur.get("name") != item:
        raise SkillError(f"could not pick {item}", cursor=cur)
    return cur


# ============================================================================ vehicles
@skill
def enter_vehicle(vehicle, hp=None):
    """Walk up to the named car/tank/spidertron (unit_number / [x,y] / name) and press Enter (ToggleDriving)."""
    if selfp(hp).get("driving"):
        return {"already": True, "vehicle": selfp(hp).get("vehicle")}
    e = S.find_entity(hp, vehicle)
    S.approach(e, reach=3.0, hp=hp)
    do(hp, A.selected_entity_changed(*e["pos"]), A.toggle_driving(), kinds=("self",))
    wait_until(hp, lambda: selfp(hp).get("driving"), 3, "driving", vehicle=e)
    return {"vehicle": selfp(hp).get("vehicle_state")}


@skill
def leave_vehicle(hp=None):
    """Release the pedals and press Enter."""
    if not selfp(hp).get("driving"):
        return {"already": True}
    send(hp, AA.change_riding_state("nothing", "straight"))
    do(hp, A.toggle_driving(), kinds=("self",))
    wait_until(hp, lambda: not selfp(hp).get("driving"), 5, "leaving the vehicle")
    return {"pos": me(hp)}


# ============================================================================ armor / equipment
@skill
def equip_armor(item, hp=None):
    """Wear an armor from the inventory (inventory GUI: pick it, click the armor slot)."""
    prepick(hp, item)
    # An occupied armor slot has its own item number. An empty-slot signature
    # rejects the swap even when the new suit is already in the cursor.
    do(hp, A.open_character_gui(), A.cursor_transfer(
       A.player_slot(0, inventory=A.INV_CHARACTER_ARMOR), 0, item_number=A.NO_SIGNATURE), A.close_gui(),
       kinds=("self", "inv"))
    if cursor(hp):                      # the old armor came back into the hand
        do(hp, A.clear_cursor(), kinds=("self", "inv"))
    arm = ((hp.perc.get("inv") or {}).get("armor") or {}).get("slots") or []
    if not arm or arm[0][1] != item:
        raise SkillError("armor not equipped", armor=arm)
    return {"armor": arm[0][1], "grid": (hp.perc.get("inv") or {}).get("armor_grid")}


@skill
def put_equipment(item, x, y, hp=None):
    """Put equipment (solar panel, battery, shield, exoskeleton...) into the worn armor's grid at
    cell (x, y): open the armor (right click), pick the item, click the cell."""
    g = (hp.perc.get("inv") or {}).get("armor_grid")
    if not g:
        raise SkillError("no armor with an equipment grid worn")
    sl = inv_slots(hp, item)
    if not sl:
        raise SkillError(f"no {item} in inventory")
    before = len(g["equipment"])
    clear_hand(hp)
    do(hp, AA.open_item(A.item_signature(0, item_number=A.NO_SIGNATURE) + A.player_slot(0, inventory=5)),
       A.cursor_transfer(A.player_slot(sl[0][0]), P(hp).item[item]), kinds=("self", "inv"))
    try:
        do(hp, AA.place_equipment(int(x), int(y)), kinds=("inv",))
        wait_fresh(hp, (hp.mirror_tick or 0) + 31, ("inv",), 3)
        g2 = (hp.perc.get("inv") or {}).get("armor_grid") or {}
        if len(g2.get("equipment", [])) > before:
            return {"placed": item, "at": [x, y], "grid": g2}
    finally:
        if cursor(hp):
            do(hp, A.clear_cursor(), kinds=("self", "inv"))
        if selfp(hp).get("opened_gui_type") not in (None, "none"):
            do(hp, A.close_gui(), kinds=("self",))
    raise SkillError("equipment not placed (cell occupied / no room?)", grid=(hp.perc.get("inv") or {}).get("armor_grid"))


# ============================================================================ remote view (map)
def _loc_id(hp, name):
    pid = P(hp)
    for fam in ("planet", "space-location"):
        ids = pid.by_type.get(fam) or {}
        if name in ids:
            return ids[name]
    raise SkillError(f"unknown space location {name}")


@skill
def remote_view(planet=None, platform=None, x=0, y=0, hp=None):
    """Open the remote (map) view on a planet or a space platform (name/index from state world) at (x, y).
    Only what the force has charted / sees there is visible."""
    if platform is not None:
        pls = (hp.perc.get("world") or {}).get("platforms") or []
        pf = next((p for p in pls if p["name"] == platform or str(p.get("index")) == str(platform)), None)
        if not pf:
            raise SkillError(f"no platform {platform!r}", platforms=[p["name"] for p in pls])
        t = send(hp, AA.remote_view_surface(0, pf["surface_index"] - 1, (float(x), float(y))))
        want = pf["surface"]
    elif planet is not None:
        pl = next((q for q in (hp.perc.get("world") or {}).get("planets") or [] if q["name"] == planet), None)
        if pl and pl.get("surface_index"):
            # the planet id form drops back to the current surface when the planet has a surface: use the surface
            t = send(hp, AA.remote_view_surface(0, pl["surface_index"] - 1, (float(x), float(y))))
        else:
            t = send(hp, AA.remote_view_surface(_loc_id(hp, planet), 0, (float(x), float(y))))
        want = planet
    else:
        raise SkillError("give planet or platform")
    wait_fresh(hp, t + 2, ("self",), 4)
    wait_until(hp, lambda: selfp(hp).get("surface") == want, 5, "remote view")
    # the view export is slower (every 60 ticks): wait until it shows the new surface too
    # (same surface, other place: the surface name alone says nothing -> a view exported after the move)
    sf = selfp(hp).get("surface")
    try:
        wait_until(hp, lambda: (hp.perc.get("view") or {}).get("surface") == sf
                   and (hp.perc.get("view") or {}).get("t", -1) >= t + 2, 4, "view of the new place")
    except SkillError:
        pass
    return _where(hp)


@skill
def close_remote_view(hp=None):
    for _ in range(2):              # once seen not to take effect after a remote view on another planet: resend
        t = send(hp, AA.close_remote_view())
        wait_fresh(hp, t + 2, ("self",), 4)
        try:
            wait_until(hp, lambda: not selfp(hp).get("remote_view"), 3, "remote view closed")
            break
        except SkillError:
            pass
    if selfp(hp).get("remote_view"):
        raise SkillError("remote view did not close", **_where(hp))
    return _where(hp)


# ============================================================================ weapons
@skill
def select_gun(slot, hp=None):
    """Make gun slot 1/2/3 the active gun (press Tab = next valid gun until that slot is selected).
    The game skips slots without a gun or without ammo for it."""
    slot = int(slot)
    for _ in range(4):
        cur = selfp(hp).get("gun_index")
        if cur == slot:
            return {"gun_index": cur}
        do(hp, A.select_next_valid_gun(), kinds=("self",))
        wait_fresh(hp, (hp.mirror_tick or 0) + 11, ("self",), 3)
    raise SkillError(f"gun slot {slot} cannot be selected (no gun there, or no ammo for it)",
                     gun_index=selfp(hp).get("gun_index"))


# ============================================================================ entity GUI
@skill
def open_gui(entity, hp=None):
    """Walk up to the named entity (unit_number / [x,y] / name), empty the hand and click it to open its GUI.
    Returns what that GUI shows (inventories, equipment grid, logistic requests, ...); stays open until close_gui."""
    e = S.find_entity(hp, entity)
    return {"opened": S.open_entity(hp, e)}


@skill
def close_gui(hp=None):
    """Close the open GUI (like pressing E / Esc)."""
    was = selfp(hp).get("opened_gui_type")
    S.close_entity(hp)
    return {"closed": was not in (None, "none"), "was": was}


# ============================================================================ own inventory slots
_INVS = {"main": A.INV_CHARACTER_MAIN, "guns": A.INV_CHARACTER_GUNS, "ammo": A.INV_CHARACTER_AMMO,
         "trash": A.INV_CHARACTER_TRASH}


def _slot_ref(v, what):
    """'ammo:2' / ['ammo', 2] / {"inv": "ammo", "slot": 2} -> ('ammo', 2)   (slot 1-based, like state inv)"""
    if isinstance(v, str) and ":" in v:
        v = v.split(":", 1)
    if isinstance(v, dict):
        v = (v.get("inv"), v.get("slot"))
    try:
        name, slot = v[0], int(v[1])
    except Exception:
        raise SkillError(f"{what}: give an inventory slot like \"ammo:2\" or {{\"inv\":\"ammo\",\"slot\":2}}")
    if name not in _INVS:
        raise SkillError(f"{what}: inventory must be one of {list(_INVS)}")
    return name, slot


def _own_slot(hp, name, slot):
    """(item, count, quality) in that slot of your own inventory, or None when empty."""
    inv = (hp.perc.get("inv") or {}).get(name) or {}
    if not 1 <= slot <= (inv.get("size") or 0):
        raise SkillError(f"{name} has slots 1..{inv.get('size')}, not {slot}")
    r = next((r for r in inv.get("slots") or [] if r[0] == slot), None)
    return (r[1], r[2], r[3] if len(r) > 3 else "normal") if r else None


_NUMBERED = ("blueprint", "blueprint-book", "deconstruction-item", "upgrade-item", "item-with-entity-data",
             "armor", "item-with-inventory", "spidertron-remote", "item-with-tags", "selection-tool")


def _sig(hp, st):
    """signature of a slot's content for cursor clicks (0 = empty slot)"""
    if not st:
        return {"item_id": 0}
    if (gd()["items"].get(st[0]) or {}).get("type") in _NUMBERED:
        # items with their own data (blueprint, planner, armor, item-with-inventory...) carry an item number
        # perception does not export: "whatever is in that slot" form, as prepick does
        return {"item_id": 0, "item_number": A.NO_SIGNATURE}
    kw = S.sigkw(hp, st[0])
    if kw.get("item_id") and st[2] != "normal":
        kw["quality"] = P(hp).quality[st[2]]
    return kw


def _main_rows(hp, item, quality):
    m = (hp.perc.get("inv") or {}).get("main") or {}
    return [r for r in m.get("slots") or [] if r[1] == item and (r[3] if len(r) > 3 else "normal") == quality]


def _main_total(hp, item, quality):
    return sum(r[2] for r in _main_rows(hp, item, quality))


def _first_empty_main(hp):
    m = (hp.perc.get("inv") or {}).get("main") or {}
    used = {r[0] for r in m.get("slots") or []}
    return next((i for i in range(1, (m.get("size") or 0) + 1) if i not in used), None)


def _stack(item):
    return (gd()["items"].get(item) or {}).get("stack_size") or 1


@skill
def move_items(src, dst, count=None, hp=None):
    """Move items between slots of your OWN inventories (main / guns / ammo / trash) with the inventory
    open, like a player: left click the source slot (stack into the hand), then
    - no count (or >= the stack): left click the target slot (put / merge / swap); what is left in the
      hand (swapped-out stack, merge overflow) is clicked back into the source slot;
    - count n: right click the target slot n times (one item per click; target must be empty or hold
      the same item), then left click the source slot to put the rest back.
    Slots are 1-based as in `state inv`: src/dst like "ammo:2" or {"inv":"main","slot":40}."""
    sn, si = _slot_ref(src, "src")
    dn, di = _slot_ref(dst, "dst")
    if (sn, si) == (dn, di):
        raise SkillError("src and dst are the same slot")
    st, dt = _own_slot(hp, sn, si), _own_slot(hp, dn, di)
    if not st:
        raise SkillError(f"{sn}:{si} is empty", **{sn: ((hp.perc.get("inv") or {}).get(sn) or {}).get("slots")})
    item, have = st[0], st[1]
    n = have if count is None else int(count)
    if n <= 0:
        raise SkillError("count must be >= 1")
    split = n < have
    if split and dn == "main" and dt and (dt[0], dt[2]) != (item, st[2]):
        # the main inventory auto-sorts, so its slot numbers shift: use a partial stack of the item or an empty slot
        di = next((r[0] for r in _main_rows(hp, item, st[2]) if r[2] < _stack(item)), None) or _first_empty_main(hp)
        if di is None:
            raise SkillError("main inventory is full")
        dt = _own_slot(hp, dn, di)
    if split and dt and (dt[0], dt[2]) != (item, st[2]):
        raise SkillError(f"{dn}:{di} holds {dt[0]}: moving part of a stack needs an empty slot or one with the same "
                         f"item (move the whole stack to swap)", dst=dt)
    sloc, dloc = A.player_slot(si - 1, _INVS[sn]), A.player_slot(di - 1, _INVS[dn])
    clear_hand(hp)
    before_dst = dt[1] if dt and dt[0] == item else 0
    before_main = _main_total(hp, item, st[2])
    try:
        do(hp, A.open_character_gui(), A.cursor_transfer(sloc, **_sig(hp, st)), kinds=("self", "inv"))
        wait_until(hp, lambda: (cursor(hp) or {}).get("name") == item, 4, f"{item} in the hand", cursor=cursor(hp))
        if not split:
            do(hp, A.cursor_transfer(dloc, **_sig(hp, dt)), kinds=("self", "inv"))
        else:
            sig, left = _sig(hp, dt), n
            while left > 0:            # right click with a stack in hand: puts ONE item into the slot
                k = min(left, 10)
                do(hp, *[A.cursor_split(dloc, **(sig if j == 0 else _sig(hp, st))) for j in range(k)], kinds=("self", "inv"))
                sig = _sig(hp, st)
                if dn == "main" and sn != "main":   # the main inventory auto-sorts: the stack moved, click where it is now
                    left = n - (_main_total(hp, item, st[2]) - before_main)
                    di = next((r[0] for r in _main_rows(hp, item, st[2]) if r[2] < _stack(item)), None)
                    if di is None:     # no partial stack left: start a new one in an empty slot
                        di, sig = _first_empty_main(hp), {"item_id": 0}
                    if di is None:
                        break
                    dloc = A.player_slot(di - 1, _INVS[dn])
                else:
                    left -= k
        wait_fresh(hp, (hp.mirror_tick or 0) + 11, ("self", "inv"), 3)
        if cursor(hp):                 # rest / swapped stack back into the (now empty) source slot
            do(hp, A.cursor_transfer(sloc, item_id=0), kinds=("self", "inv"))
            wait_fresh(hp, (hp.mirror_tick or 0) + 11, ("self", "inv"), 3)
    finally:
        clear_hand(hp)                 # the source slot refused it: Q returns it to the main inventory
        do(hp, A.close_gui(), kinds=("self", "inv"))
    now_d, now_s = _own_slot(hp, dn, di), _own_slot(hp, sn, si)
    if dn == "main":                   # auto-sorted: count what arrived in the whole main inventory
        got = _main_total(hp, item, st[2]) - before_main if sn != "main" else n   # main -> main: total unchanged
        now_d = _main_rows(hp, item, st[2])
    elif dn == "trash" and sn != "trash":
        # logistic robots may empty the trash slot at once: count what left the source instead
        left = (_main_total(hp, item, st[2]) if sn == "main" else (now_s[1] if now_s and now_s[0] == item else 0))
        got = (before_main if sn == "main" else st[1]) - left
    else:
        got = (now_d[1] if now_d and now_d[0] == item else 0) - before_dst
    res = {"moved": got, "item": item, "src": [sn, si, now_s], "dst": [dn, di, now_d]}
    if got <= 0:
        raise SkillError(f"{item} did not go into {dn}:{di} (that slot may not accept it, e.g. ammo that does not "
                         f"fit the gun in the same column)", **res)
    if got != n and not (dt and dt[0] != item):
        res["note"] = f"asked for {n}, {got} went in (slot full or partly refused)"
    return res


SKILLS = ["move_items", "select_gun", "open_gui", "close_gui", "enter_vehicle", "leave_vehicle", "equip_armor", "put_equipment", "remote_view", "close_remote_view"]


# ============================================================================ logistic requests
# Requests of a requester / buffer chest, cargo landing pad, space platform hub (entity GUI) or of your own
# character (logistics tab, no entity GUI open).  section / slot are the numbers perception shows
# (`requests[].index`, `filters[].slot`, both 1-based).  Nothing is chosen here: the caller names the slot.
_SELF = (None, "self", "me", "character")


def _is_self(entity):
    return entity in _SELF


def _same(o, e):
    return bool(o) and (o.get("unit") == e.get("unit") if o.get("unit") and e.get("unit")
                        else S.dist(o.get("pos", [1e9, 1e9]), e["pos"]) <= 0.1)


def _req_open(hp, entity):
    o = _req_open1(hp, entity)
    try:        # an export without the opened GUI happens now and then: wait for one that has it
        wait_until(hp, lambda: _req_state(hp, entity)[0] is not None, 2, "requests in perception")
    except SkillError:
        raise _req_fail(hp, entity, "cannot read the requests" + ("" if _is_self(entity) else " of the opened GUI"))
    return o


def _gui_edit(hp):
    """this skill edits the open GUI: keep it open if it fails; and if a GUI close was sent recently, wait
    until perception has caught up with it (never decide 'GUI is open' from a stale export)."""
    hp._keep_gui_on_error = True
    t = getattr(hp, "_gui_close_tick", None)
    if t:
        S.wait_fresh(hp, t + 2, ("self", "inv"), 4)


def _req_open1(hp, entity):
    """make the request GUI current: own logistics (close any entity GUI) or the entity's GUI (open it if
    it is not the one already open; 'opened' = whatever is open now, e.g. a hub opened in remote view)."""
    _gui_edit(hp)
    if _is_self(entity):
        S.close_entity(hp)
        return None
    o = S._opened(hp)
    if entity == "opened":
        if not o:
            raise SkillError("no entity GUI is open")
        return o
    e = S.find_entity(hp, entity)
    if _same(o, e) and selfp(hp).get("opened_gui_type") not in (None, "none"):
        return o
    o = S.open_entity(hp, e)
    if "requests" not in o:
        raise SkillError(f"{o.get('name')} has no logistic requests", opened=o.get("name"))
    return o


def _req_state(hp, entity):
    """(requests, holder dict) as perception shows them now"""
    if _is_self(entity):
        s = selfp(hp)
        return s.get("requests"), s
    o = S._opened(hp) or {}
    return o.get("requests"), o


def _req_send(hp, entity, *acts):
    t = getattr(hp, "_gui_close_tick", None)
    if t and not S.wait_fresh(hp, t + 2, ("self", "inv"), 4):
        raise SkillError("perception did not catch up after a GUI close; nothing was sent")
    # with no entity GUI open the game applies request actions to YOUR OWN logistics: never let an entity
    # edit fall through to the character because the GUI got closed in between
    if not _is_self(entity):
        if selfp(hp).get("opened_gui_type") in (None, "none") or not S._opened(hp):
            raise SkillError("the entity GUI closed before the change was sent; nothing was sent")
    elif selfp(hp).get("opened_gui_type") not in (None, "none"):
        raise SkillError("a GUI is open: the change would go to it, not to your own requests; nothing was sent")
    t = send(hp, *acts)
    wait_fresh(hp, t + 2, ("self", "inv"), 6)
    wait_fresh(hp, (hp.mirror_tick or 0) + 2, ("self", "inv"), 3)
    return t


def _sec_now(hp, entity, section):
    """the section as perception shows it now, or None (GUI not exported this instant / section gone)"""
    reqs = _req_state(hp, entity)[0]
    return next((s for s in reqs or [] if s.get("index") == section), None)


def _req_fail(hp, entity, msg, section=None):
    if not _is_self(entity) and selfp(hp).get("opened_gui_type") in (None, "none"):
        msg += " (the GUI is closed now)"
    return SkillError(msg, **_req_result(hp, entity, section))


def _section(reqs, section):
    sec = next((s for s in reqs or [] if s.get("index") == section), None)
    if not sec:
        raise SkillError(f"no section {section}", sections=[s.get("index") for s in reqs or []])
    return sec


def _req_result(hp, entity, section=None):
    reqs, h = _req_state(hp, entity)
    r = {"requests": reqs}
    for k in ("trash_not_requested", "request_from_buffers", "requests_enabled", "logistic_mode"):
        if k in h:
            r[k] = h[k]
    if not _is_self(entity):
        r["entity"] = {"name": h.get("name"), "pos": h.get("pos"), "unit": h.get("unit")}
    if section is not None:
        r["section"] = next((s for s in reqs or [] if s.get("index") == section), None)
    return r


@skill
def set_request(entity, section, slot, item, count, quality="normal", max=None, min_delivery=0,
                import_from=None, hp=None):
    """Set request slot `slot` of section `section` to `count` x `item` of exactly that quality
    ('normal'/'uncommon'/'rare'/'epic'/'legendary'; requests take one exact quality: 'any' or a comparator is
    rejected by the server, which also closes the GUI); max = upper limit, min_delivery = minimum delivery
    count, import_from = planet name (platform hub requests).  entity = chest/pad/hub ([x,y], unit, {name,pos}),
    'opened' (the GUI open now, e.g. a hub in remote view) or 'self' (your own logistics tab)."""
    _req_open(hp, entity)
    reqs, _ = _req_state(hp, entity)
    sec = _section(reqs, int(section))
    if not sec.get("manual", True):
        raise SkillError(f"section {section} is not editable (automatic section)")
    dup = next((f for f in sec["filters"] if f["name"] == item and f.get("quality", "normal") == quality
                and f["slot"] != int(slot)), None)
    if dup:
        raise SkillError(f"section {section} already requests {item} ({quality}) in slot {dup['slot']}; "
                         "the game rejects the same item twice in one section")
    pid = P(hp)
    if item not in pid.item:
        raise SkillError(f"unknown item {item}")
    if quality not in pid.quality or quality in ("any", "quality-unknown"):
        raise SkillError(f"unknown quality {quality!r}: a request needs one exact quality",
                         known=sorted(q for q in pid.quality if q != "quality-unknown"))
    q = pid.quality[quality]
    imp = _loc_id(hp, import_from) if import_from else 0
    filt = AA.logistic_filter(AA.signal_base("item", pid.item[item]), quality=q, min_=int(count),
                              max_=AA.NO_MAX if max is None else int(max), min_delivery=int(min_delivery),
                              import_from=imp)
    _req_send(hp, entity, AA.set_logistic_filter_item(filt, int(section) - 1, int(slot) - 1))
    want = lambda: next((f for f in (_sec_now(hp, entity, int(section)) or {}).get("filters", [])
                         if f["slot"] == int(slot) and f["name"] == item and f["min"] == int(count)
                         and f.get("quality", "normal") == quality and f.get("max") == (None if max is None else int(max))
                         and f.get("min_delivery", 0) == int(min_delivery)), None)
    try:
        wait_until(hp, want, 3, "request to show up")
    except SkillError:
        raise _req_fail(hp, entity, f"request not applied (section {section} slot {slot})", int(section))
    return _req_result(hp, entity, int(section))


@skill
def clear_request(entity, section, slot, hp=None):
    """Empty request slot `slot` of section `section` (entity as in set_request)."""
    _req_open(hp, entity)
    sec = _section(_req_state(hp, entity)[0], int(section))
    if not any(f["slot"] == int(slot) for f in sec["filters"]):
        raise SkillError(f"section {section} slot {slot} is already empty", section=sec)
    _req_send(hp, entity, AA.set_logistic_filter_item(AA.logistic_filter_empty(), int(section) - 1,
                                                      int(slot) - 1))
    try:
        wait_until(hp, lambda: (lambda sc: sc is not None and not any(f["slot"] == int(slot) for f in sc["filters"]))(
            _sec_now(hp, entity, int(section))), 3, "slot cleared")
    except SkillError:
        raise _req_fail(hp, entity, "slot not cleared", int(section))
    return _req_result(hp, entity, int(section))


@skill
def add_request_section(entity, hp=None):
    """Add an empty request section ('+ Add section' button). Returns the requests; the new one is last."""
    _req_open(hp, entity)
    n0 = len(_req_state(hp, entity)[0] or [])
    _req_send(hp, entity, AA.add_logistic_section())
    try:
        wait_until(hp, lambda: len(_req_state(hp, entity)[0] or []) > n0, 3, "new section")
    except SkillError:
        raise _req_fail(hp, entity, "section not added")
    return _req_result(hp, entity)


@skill
def remove_request_section(entity, section, hp=None):
    """Delete request section `section` (its trash-can button)."""
    _req_open(hp, entity)
    reqs = _req_state(hp, entity)[0]
    _section(reqs, int(section))
    n0 = len(reqs)
    _req_send(hp, entity, AA.remove_logistic_section(int(section) - 1))
    try:
        wait_until(hp, lambda: (lambda r: r is not None and len(r) < n0)(_req_state(hp, entity)[0]), 3, "section removed")
    except SkillError:
        raise _req_fail(hp, entity, "section not removed")
    return _req_result(hp, entity)


@skill
def set_request_section_active(entity, section, active, hp=None):
    """Tick / untick the checkbox of request section `section` (an unticked section requests nothing)."""
    _req_open(hp, entity)
    _section(_req_state(hp, entity)[0], int(section))
    active = bool(active) and str(active).lower() not in ("0", "false", "off")
    _req_send(hp, entity, AA.set_logistic_section_active(active, int(section) - 1))
    try:
        wait_until(hp, lambda: (_sec_now(hp, entity, int(section)) or {}).get("active") == active, 3, "section toggled")
    except SkillError:
        raise _req_fail(hp, entity, "section active state did not change", int(section))
    return _req_result(hp, entity, int(section))


def _flag(v):
    return bool(v) and str(v).lower() not in ("0", "false", "off")


@skill
def set_trash_unrequested(entity, on, hp=None):
    """'Trash unrequested' checkbox (buffer/requester chest, landing pad, or your own logistics tab)."""
    _req_open(hp, entity)
    on = _flag(on)
    _req_send(hp, entity, AA.trash_not_requested_items(on))
    try:
        wait_until(hp, lambda: _req_state(hp, entity)[1].get("trash_not_requested") == on, 3, "checkbox")
    except SkillError:
        raise _req_fail(hp, entity, "trash-unrequested did not change")
    return _req_result(hp, entity)


@skill
def set_request_from_buffers(entity, on, hp=None):
    """Requester chest: 'Request from buffer chests' checkbox."""
    if _is_self(entity):
        raise SkillError("only requester chests have this checkbox")
    o = _req_open(hp, entity)
    if o.get("logistic_mode") != "requester":
        raise SkillError(f"{o.get('name')} is not a requester chest", logistic_mode=o.get("logistic_mode"))
    on = _flag(on)
    _req_send(hp, entity, AA.set_request_from_buffers(0, on))
    try:
        wait_until(hp, lambda: _req_state(hp, entity)[1].get("request_from_buffers") == on, 3, "checkbox")
    except SkillError:
        raise _req_fail(hp, entity, "request-from-buffers did not change")
    return _req_result(hp, entity)


@skill
def set_request_section_group(entity, section, group=None, multiplier=None, hp=None):
    """The section's rename dialog: group name (\"\" = no group) and/or request multiplier; what is not
    given stays as it is."""
    _req_open(hp, entity)
    sec = _section(_req_state(hp, entity)[0], int(section))
    g = (sec.get("group") or "") if group is None else str(group)
    m = float(sec.get("multiplier", 1) if multiplier is None else multiplier)
    if m <= 0:
        raise SkillError("multiplier must be > 0")
    _req_send(hp, entity, AA.change_logistic_point_group(g, int(section) - 1, m))
    ok = lambda: (lambda sc: sc is not None and (sc.get("group") or "") == g
                  and abs(float(sc.get("multiplier", 1)) - m) < 1e-6)(_sec_now(hp, entity, int(section)))
    try:
        wait_until(hp, ok, 3, "group / multiplier")
    except SkillError:
        raise _req_fail(hp, entity, "group / multiplier did not change", int(section))
    return _req_result(hp, entity, int(section))


@skill
def set_storage_filter(entity, item=None, quality="normal", hp=None):
    """Yellow storage chest: its filter slot (only this item is stored there). item=None clears it."""
    _gui_edit(hp)
    if _is_self(entity):
        raise SkillError("only storage chests have a storage filter")
    e = S.find_entity(hp, entity)
    o = S._opened(hp)
    if not (_same(o, e) and selfp(hp).get("opened_gui_type") not in (None, "none")):
        o = S.open_entity(hp, e)
    if o.get("logistic_mode") != "storage":
        raise SkillError(f"{o.get('name')} is not a storage chest", logistic_mode=o.get("logistic_mode"))
    pid = P(hp)
    if item is None:
        filt, want = AA.logistic_filter_empty(), False
    else:
        if item not in pid.item:
            raise SkillError(f"unknown item {item}")
        if quality not in pid.quality or quality in ("any", "quality-unknown"):
            raise SkillError(f"unknown quality {quality!r}", known=sorted(q for q in pid.quality if q != "quality-unknown"))
        filt = AA.logistic_filter(AA.signal_base("item", pid.item[item]), quality=pid.quality[quality], min_=0)
        want = [item] if quality == "normal" else [item, quality]
    _req_send(hp, "opened", AA.set_logistic_filter_item(filt, 0, 0))
    try:
        wait_until(hp, lambda: (S._opened(hp) or {}).get("storage_filter", None) == want, 3, "storage filter")
    except SkillError:
        raise _req_fail(hp, "opened", "storage filter did not change")
    return {"storage_filter": (S._opened(hp) or {}).get("storage_filter"), "entity": {"name": o.get("name"), "pos": o.get("pos")}}


@skill
def put_into_slot(entity, item, count, inventory_index, slot, quality="normal", hp=None):
    """Put `count` x `item` from your inventory into one slot of an entity's inventory (as shown by
    open_gui: inventories[].index, slots from 1), e.g. a logistic chest's trash slots. Human way: open the
    GUI, take the stack in hand, right-click the slot once per item (left-click when the whole hand goes),
    put the rest of the hand back."""
    count, inventory_index, slot = int(count), int(inventory_index), int(slot)
    if count <= 0:
        raise SkillError("count must be > 0")
    e = S.find_entity(hp, entity)
    if S.inv_count(hp, item) < count:
        raise SkillError(f"only {S.inv_count(hp, item)} {item} in inventory")
    clear_hand(hp)
    o = S.open_entity(hp, e)
    inv = next((i for i in o.get("inventories", []) if i["index"] == inventory_index), None)
    if not inv:
        raise SkillError(f"{o.get('name')} has no inventory {inventory_index}",
                         inventories=[(i["index"], i.get("name")) for i in o.get("inventories", [])])
    if not 1 <= slot <= inv["size"]:
        raise SkillError(f"inventory {inventory_index} has slots 1..{inv['size']}")
    have = next((r for r in inv["slots"] if r[0] == slot), None)
    if have and (have[1] != item or (have[3] if len(have) > 3 else "normal") != quality):
        raise SkillError(f"slot {slot} holds {have[1]}", slot=have)
    before = have[2] if have else 0
    loc = A.entity_slot(slot - 1, inventory_index)
    # ammo / tool stacks carry ammo count / durability: a plain item-id signature is refused, use the
    # engine's "whatever is in that slot" form (same as take)
    if (gd()["items"].get(item) or {}).get("type") in ("ammo", "tool"):
        sig = dict(item_id=0, item_number=A.NO_SIGNATURE)
    else:
        sig = dict(item_id=P(hp).item[item], quality=P(hp).quality[quality])
    done = 0
    try:
        while done < count:
            cur = cursor(hp)
            if not cur or cur.get("name") != item:
                cur = S.pick_to_cursor_open(hp, item)
            h, rem = cur["count"], count - done
            filled = before + done
            if rem >= h:
                do(hp, A.cursor_transfer(loc, **(sig if filled else {"item_id": 0})), kinds=("self", "inv"))
                done += h
            else:
                rc = [A.cursor_split(loc, **(sig if filled or j else {"item_id": 0})) for j in range(rem)]
                for i in range(0, len(rc), 10):
                    do(hp, *rc[i:i + 10], kinds=("self", "inv"))
                done += rem
        clear_hand(hp)
    finally:
        S.close_entity(hp)
    o2 = S.open_entity(hp, e)
    inv2 = next((i for i in o2.get("inventories", []) if i["index"] == inventory_index), {})
    now = next((r[2] for r in inv2.get("slots", []) if r[0] == slot), 0)
    S.close_entity(hp)
    if now != before + count:
        raise SkillError(f"slot {slot} has {now}, expected {before + count}", slot_now=now)
    return {"slot": slot, "inventory_index": inventory_index, "item": item, "count_now": now}


@skill
def set_silo_auto_send(entity, on, hp=None):
    """Rocket silo GUI: 'Send to orbit automatically' checkbox (with it on, the silo launches rockets with
    what space platforms in orbit request from this planet). entity = the silo ([x,y], unit, {name,pos})."""
    _gui_edit(hp)
    e = S.find_entity(hp, entity)
    if e.get("type") != "rocket-silo":
        raise SkillError(f"{e.get('name')} is not a rocket silo")
    on = _flag(on)
    o = S._opened(hp)
    if not (_same(o, e) and selfp(hp).get("opened_gui_type") not in (None, "none")):
        o = S.open_entity(hp, e)
    if "auto" not in (o.get("silo") or {}):
        raise SkillError("cannot read the silo's automatic mode", silo=o.get("silo"))
    _req_send(hp, "opened", AA.set_rocket_silo_send_to_orbit_automated(on))
    try:
        wait_until(hp, lambda: ((S._opened(hp) or {}).get("silo") or {}).get("auto") == on, 3, "silo auto mode")
    except SkillError:
        raise _req_fail(hp, "opened", "send-to-orbit-automatically did not change")
    return {"silo": (S._opened(hp) or {}).get("silo")}



@skill
def set_requests_enabled(entity, on, hp=None):
    """The 'Logistic requests' on/off switch: your own (entity 'self', personal logistics) or a spidertron's
    (its logistics tab). Each press flips it, so it is only pressed when the state differs."""
    _req_open(hp, entity)
    on = _flag(on)
    holder = lambda: selfp(hp) if _is_self(entity) else (S._opened(hp) or {})
    if holder().get("requests_enabled") is None:
        raise SkillError("this GUI has no logistic requests switch")
    if holder().get("requests_enabled") != on:
        _req_send(hp, entity, AA.toggle_personal_logistic_requests() if _is_self(entity)
                  else AA.toggle_entity_logistic_requests())
        try:
            wait_until(hp, lambda: holder().get("requests_enabled") == on, 3, "requests switch")
        except SkillError:
            raise _req_fail(hp, entity, "logistic requests switch did not change")
    return _req_result(hp, entity)


@skill
def set_logistics_while_moving(entity, on, hp=None):
    """Spidertron logistics tab: 'Logistics while moving' checkbox (only pressed when it differs)."""
    if _is_self(entity):
        raise SkillError("only spidertrons have this checkbox")
    o = _req_open(hp, entity)
    if o.get("type") != "spider-vehicle":
        raise SkillError(f"{o.get('name')} is not a spidertron")
    on = _flag(on)
    if (S._opened(hp) or {}).get("logistics_while_moving") != on:
        _req_send(hp, entity, AA.toggle_vehicle_logistics_while_moving())
        try:
            wait_until(hp, lambda: (S._opened(hp) or {}).get("logistics_while_moving") == on, 3, "checkbox")
        except SkillError:
            raise _req_fail(hp, entity, "logistics-while-moving did not change")
    r = _req_result(hp, entity)
    r["logistics_while_moving"] = (S._opened(hp) or {}).get("logistics_while_moving")
    return r


# ============================================================================ blueprints, planners, clipboard
# What a player does with the shortcut bar / keyboard: take a tool (blueprint, deconstruction / upgrade
# planner, Ctrl+C copy, Ctrl+X cut), drag it over an area, confirm a new blueprint, Ctrl+V, place the
# blueprint in hand (R rotate, F / G flip, shift = force), Ctrl+Z / Ctrl+Y, import / export strings.
# Everything acts exactly where the caller says; nothing is chosen here.
import base64 as _b64
import json as _json
import zlib as _zlib

TOOLS = {"blueprint": "blueprint", "deconstruction-planner": "deconstruction-planner", "decon": "deconstruction-planner",
         "upgrade-planner": "upgrade-planner", "upgrade": "upgrade-planner",
         "copy": "copy-paste-tool", "copy-paste-tool": "copy-paste-tool",
         "cut": "cut-paste-tool", "cut-paste-tool": "cut-paste-tool",
         "blueprint-book": "blueprint-book", "book": "blueprint-book"}
_BP_MODES = {"normal": 0, "force": 1, "shift": 1, "superforce": 2, "ctrl-shift": 2}


def _bp_hand(hp):
    return (hp.perc.get("inv") or {}).get("cursor_bp")


def _active_bp(bp):
    """the blueprint a click places: a book (also nested books) places its active page."""
    for _ in range(8):
        if not bp or "pages" not in bp:
            return bp
        bp = bp.get("active_bp") or bp.get("active_book")
    return bp


def _undo_counts(hp):
    s = selfp(hp)
    return s.get("undo_steps"), s.get("redo_steps")


def _area(x1, y1, x2, y2):
    xa, xb = sorted((float(x1), float(x2)))
    ya, yb = sorted((float(y1), float(y2)))
    if xb - xa < 0.1 or yb - ya < 0.1:
        raise SkillError("the area is empty (x1==x2 or y1==y2)")
    return xa, ya, xb, yb


def _in(p, a):
    return a[0] <= p[0] <= a[2] and a[1] <= p[1] <= a[3]


def _marks(hp, a, tick):
    """what the (fresh) view shows inside the area: deconstruction / upgrade marks and ghosts."""
    wait_fresh(hp, tick, ("view",), 4)
    v = S.view(hp)
    dec, upg, gh = {}, {}, {}
    for e in v.get("entities", []):
        if not _in(e.get("pos") or [0, 0], a):
            continue
        if e.get("deconstruct"):
            dec[e["name"]] = dec.get(e["name"], 0) + 1
        if e.get("upgrade_to"):
            k = f'{e["name"]}->{e["upgrade_to"]}'
            upg[k] = upg.get(k, 0) + 1
        if e.get("ghost"):
            gh[e["ghost"]] = gh.get(e["ghost"], 0) + 1
    for n, x, y in v.get("marked_for_deconstruction") or []:
        if _in((x, y), a):
            dec[n] = dec.get(n, 0) + 1
    o = v.get("origin") or [0, 0]
    sz = v.get("size") or [0, 0]
    full = o[0] <= a[0] and o[1] <= a[1] and a[2] <= o[0] + sz[0] and a[3] <= o[1] + sz[1]
    return {"marked_deconstruct": dec, "marked_upgrade": upg, "ghosts": gh,
            **({} if full else {"note": "part of the area is outside your view: counts only cover what you see"})}


def _tool_hand(hp, want=None):
    cur = cursor(hp)
    if not cur:
        raise SkillError("your hand is empty: take a tool first (take_tool, hold, paste, import_blueprint)")
    if want and cur.get("name") not in want and cur.get("type") not in want:
        raise SkillError(f"you hold {cur.get('name')}, not {'/'.join(want)}", hand=cur)
    return cur


@skill
def link_poles(source, target, hp=None, redundant=False):
    """Click two poles with copper wire. Opt in explicitly to add a parallel path."""
    if (type(source) is not int or type(target) is not int or source==target or cursor(hp)
            or selfp(hp).get("remote_view") or selfp(hp).get("driving")):
        raise SkillError("need two distinct visible poles and an empty hand")
    a,b=(S._find_entity(hp,unit) for unit in (source,target))
    for e in (a,b):
        if (e.get("name") not in ("small-electric-pole","medium-electric-pole")
                or e.get("ghost") or e.get("force") or not e.get("electric_net")
                or "wires" not in e or len(e["wires"])>=5 or not e.get("wire_reach")
                or S.dist(e["pos"],me(hp))>min(9,selfp(hp).get("reach") or 0)):
            raise SkillError("need both unfettered poles within reach")
    if ((a["electric_net"]==b["electric_net"] and redundant is not True)
            or S.dist(a["pos"],b["pos"])>min(a["wire_reach"],b["wire_reach"])
            or any(c["unit"]==target for c in a["wires"]) or any(c["unit"]==source for c in b["wires"])):
        raise SkillError("copper cable unnecessary or out of range")
    # Hover the actual endpoints as the client does. The first click
    # starts a drag, and the second ends it on the next selected pole.
    try:
        do(hp, AA.spawn_item(P(hp).item["copper-wire"]), kinds=("self","inv"))
        if (cursor(hp) or {}).get("name")!="copper-wire":
            raise SkillError("copper wire shortcut unavailable")
        do(hp,A.selected_entity_changed(*a["pos"]),AA.wire_dragging(*a["pos"]))
        do(hp,A.selected_entity_changed(*b["pos"]),AA.wire_dragging(*b["pos"]),kinds=("self","view"))
    finally:
        if (cursor(hp) or {}).get("name")=="copper-wire":
            do(hp,A.clear_cursor(),kinds=("self","inv"))
    a,b=(S._find_entity(hp,unit) for unit in (source,target))
    if (not a.get("electric_net") or a["electric_net"]!=b.get("electric_net")
            or not any(c.get("unit")==target for c in (a.get("wires") or []))):
        raise SkillError("could not verify the new copper cable")
    return dict(source=source,target=target,grid=a["electric_net"])


@skill
def take_tool(tool, hp=None):
    """Shortcut bar button: put a fresh tool into the hand - blueprint (Alt+B), deconstruction-planner (Alt+D),
    upgrade-planner (Alt+U), blueprint-book (new empty book), copy (Ctrl+C) or cut (Ctrl+X). What was in the hand goes back to the inventory
    (a clipboard copy is just dropped). A fresh tool vanishes when you empty your hand, unless you put it into
    an inventory slot first (move_items is for inventory slots; with a tool in hand use stow_hand)."""
    name = TOOLS.get(str(tool).lower())
    if not name:
        raise SkillError(f"unknown tool {tool!r}: one of blueprint, blueprint-book, deconstruction-planner, "
                         "upgrade-planner, copy, cut")
    do(hp, AA.spawn_item(P(hp).item[name]), kinds=("self", "inv"))
    wait_until(hp, lambda: (cursor(hp) or {}).get("name") == name, 3, f"{name} in hand", hand=cursor(hp))
    return {"hand": cursor(hp)}


@skill
def hold(slot, hp=None):
    """Pick the stack in main-inventory slot `slot` (1-based, as `state inv`) into the hand (E, click the slot,
    E) - e.g. a stored blueprint or planner before place_blueprint / select_area."""
    hp._keep_cursor_on_error = True
    row = next((r for r in ((hp.perc.get("inv") or {}).get("main") or {}).get("slots") or [] if r[0] == int(slot)), None)
    if not row:
        raise SkillError(f"main slot {slot} is empty", inventory=S.inventory(hp), hand=cursor(hp))
    clear_hand(hp)
    st = (row[1], row[2], row[3] if len(row) > 3 else "normal")
    do(hp, A.open_character_gui(), A.cursor_transfer(A.player_slot(int(slot) - 1), **_sig(hp, st)), A.close_gui(),
       kinds=("self", "inv"))
    wait_until(hp, lambda: (cursor(hp) or {}).get("name") == row[1], 3, f"{row[1]} in hand", hand=cursor(hp))
    return {"hand": cursor(hp), "blueprint": _bp_hand(hp)}


@skill
def stow_hand(slot=None, hp=None):
    """Put what is in the hand into the main inventory: slot given = click that (empty) slot with the
    inventory open, which is also how a fresh tool from the shortcut bar is kept; no slot = Q (a real item goes
    back to the inventory, a fresh tool / clipboard copy disappears)."""
    cur = _tool_hand(hp)
    hp._keep_cursor_on_error = True
    if slot is None:
        do(hp, A.clear_cursor(), kinds=("self", "inv"))
    else:
        used = {r[0] for r in ((hp.perc.get("inv") or {}).get("main") or {}).get("slots") or []}
        if int(slot) in used:
            raise SkillError(f"main slot {slot} is not empty; free slot: {_first_empty_main(hp)}")
        do(hp, A.open_character_gui(), A.cursor_transfer(A.player_slot(int(slot) - 1)), A.close_gui(),
           kinds=("self", "inv"))
    wait_until(hp, lambda: not cursor(hp), 3, "empty hand", hand=cursor(hp))
    t = (hp.perc.get("inv") or {}).get("t", 0)
    wait_fresh(hp, t + 1, ("inv",), 2)
    rows = [r for r in ((hp.perc.get("inv") or {}).get("main") or {}).get("slots") or [] if r[1] == cur["name"]]
    return {"was": cur, "now_in_main_slots": [r[0] for r in rows]}


@skill
def select_area(x1, y1, x2, y2, alt=False, hp=None):
    """Drag the tool in your hand over the rectangle (x1,y1)-(x2,y2) (any visible/charted place, like in map
    view). alt = shift-drag. By tool:
      deconstruction-planner: mark for deconstruction (alt: cancel marks) - robots or you remove them;
      upgrade-planner: mark for upgrade with its mappings (alt: cancel);
      copy (Ctrl+C) / cut (Ctrl+X): the area becomes a blueprint in your hand (cut also marks the originals for
        deconstruction); paste it with place_blueprint;
      empty blueprint: opens the blueprint setup window -> confirm_blueprint (or close_gui to cancel).
    Ctrl+Z (undo) reverts marks and cuts."""
    hp._keep_cursor_on_error = True        # a failed try must not drop what is in the hand
    a = _area(x1, y1, x2, y2)
    cur = _tool_hand(hp)
    name, ty = cur.get("name"), cur.get("type")
    hp._keep_cursor_on_error = True
    alt = _flag(alt)
    u0 = _undo_counts(hp)
    if name in ("copy-paste-tool", "cut-paste-tool"):
        t = do(hp, AA.select_area_plain(135 if alt else 134, *a), kinds=("self", "inv"))
        try:
            wait_until(hp, lambda: (_bp_hand(hp) or {}).get("entity_count") or (_bp_hand(hp) or {}).get("tiles"),
                       3, "copied blueprint")
        except SkillError:
            raise SkillError("nothing to copy in that area (no buildings of yours)", hand=cursor(hp))
        r = {"hand": cursor(hp), "blueprint": _bp_hand(hp)}
        if name == "cut-paste-tool":
            r.update(_marks(hp, a, t + 2))
        return r
    if ty == "blueprint" or name == "blueprint":
        bp = _bp_hand(hp) or {}
        if bp.get("entity_count") or bp.get("tiles"):
            raise SkillError("this blueprint already has contents: place it with place_blueprint, or take_tool "
                             "blueprint for a new one", blueprint=bp)
        do(hp, AA.select_area_plain(137 if alt else 136, *a), kinds=("self", "inv"))
        try:
            setup = wait_until(hp, lambda: (hp.perc.get("inv") or {}).get("blueprint_to_setup"), 3, "setup window")
        except SkillError:
            raise SkillError("no blueprint setup window opened: nothing of yours to blueprint in that area")
        return {"setup": setup, "next": "confirm_blueprint (label, icons) or close_gui to cancel"}
    if ty == "deconstruction-item":
        t = do(hp, A.deconstruct(*a, cancel=alt), kinds=("self",))
    elif ty == "upgrade-item":
        t = do(hp, AA.upgrade(*a, cancel=alt), kinds=("self",))
    else:
        raise SkillError(f"{name} is not a selection tool (blueprint, planners, copy, cut)", hand=cur)
    time.sleep(0.2)
    wait_fresh(hp, t + 4, ("self",), 2)
    r = _marks(hp, a, t + 2)
    r["undo_steps"] = _undo_counts(hp)[0]
    r["changed"] = _undo_counts(hp) != u0
    if not r["changed"]:
        r["note"] = ("nothing was " + ("unmarked" if alt else "marked") + " (nothing matching in the area"
                     + (", or the planner has no mappings" if ty == "upgrade-item" else "") + ")")
    return r


def _icons_for(bp):
    items = gd()["items"]
    by_ent = {}
    for n, it in items.items():
        pr = it.get("place_result")
        if pr and pr not in by_ent:
            by_ent[pr] = n
    out = []
    for n, _c in sorted((bp.get("entities") or {}).items(), key=lambda kv: -kv[1]):
        i = by_ent.get(n) or (n if n in items else None)
        if i and i not in out:
            out.append(i)
    if not out:
        for n, _c in sorted((bp.get("tile_counts") or {}).items(), key=lambda kv: -kv[1]):
            i = next((k for k, it in items.items() if it.get("place_as_tile") in (n, {"result": n})), None)
            if i and i not in out:
                out.append(i)
    return out[:4]


@skill
def confirm_blueprint(label="", description="", icons=None, hp=None):
    """The 'Create blueprint' button of the blueprint setup window that select_area opened with an empty
    blueprint. icons = up to 4 item names (default: what the window pre-fills, the most common buildings).
    The finished blueprint is in your hand (stow_hand slot=N keeps it in the inventory)."""
    hp._keep_cursor_on_error = True        # a failed try must not drop what is in the hand
    bts = (hp.perc.get("inv") or {}).get("blueprint_to_setup")
    if not bts:
        raise SkillError("no blueprint setup window is open: select_area with an empty blueprint first")
    hp._keep_cursor_on_error = True
    icons = list(icons) if icons else _icons_for(bts)
    if not icons:
        raise SkillError("give at least one icon (item name)")
    bad = [i for i in icons if i not in P(hp).item]
    if bad:
        raise SkillError(f"unknown icon item(s) {bad}")
    sigs = [AA.signal('item', P(hp).item[i]) for i in icons[:4]]
    do(hp, AA.setup_blueprint(label=label or "", description=description or "", icons=sigs), kinds=("self", "inv"))
    want = label or None

    def done():
        bp = _bp_hand(hp) or {}
        return bp if (bp.get("entity_count") or bp.get("tiles")) and \
            not (hp.perc.get("inv") or {}).get("blueprint_to_setup") and \
            (want is None or bp.get("label") == want) else None
    try:
        bp = wait_until(hp, done, 6, "new blueprint in hand")
    except SkillError:
        raise SkillError("the blueprint was not created", hand=cursor(hp), blueprint=_bp_hand(hp))
    return {"hand": cursor(hp), "blueprint": bp}


@skill
def paste(hp=None):
    """Ctrl+V: the last thing you copied / cut back into the hand as a blueprint (then place_blueprint)."""
    hp._keep_cursor_on_error = True
    do(hp, AA.activate_paste(), kinds=("self", "inv"))
    try:
        wait_until(hp, lambda: (_bp_hand(hp) or {}).get("entity_count") or (_bp_hand(hp) or {}).get("tiles"), 3,
                   "clipboard blueprint")
    except SkillError:
        raise SkillError("nothing to paste: copy or cut something first", hand=cursor(hp))
    return {"hand": cursor(hp), "blueprint": _bp_hand(hp)}


def _param_values(hp, bp, parameters):
    """Build (69) flag 0x80 data: every parameter of the blueprint with the caller's value filled in
    (the 'fill in parameters' window). parameters: {parameter id or name: value}."""
    plist = bp.get("parameters") or []
    if not plist:
        if parameters:
            raise SkillError("this blueprint has no parameters")
        return b""
    given = dict(parameters or {})
    items, missing = [], []
    rel_keys = ("ingredient-of", "product-of", "item-ingredient-of", "fluid-ingredient-of")
    for prm in plist:
        if prm.get("type") == "number":
            num = int(float(prm.get("number", 0)))
            key = next((k for k in (prm.get("variable"), prm.get("name"), str(num)) if k and k in given), None)
            val = given.pop(key) if key else None
            if val is None and not prm.get("not-parametrised") and not prm.get("dependent"):
                missing.append(prm.get("name") or prm.get("variable") or str(num))
            items.append(AA.bp_param_number(num, prm.get("name") or "", None if val is None else int(val),
                                            prm.get("variable"), prm.get("formula"),
                                            parametrised=not prm.get("not-parametrised")))
        else:
            pid = prm.get("id")
            key = next((k for k in (pid, prm.get("name")) if k and k in given), None)
            val = given.pop(key) if key else None
            rel = next((k for k in rel_keys if prm.get(k)), None)
            if val is None and rel is None and not prm.get("not-parametrised") and prm.get("parameter", True):
                missing.append(prm.get("name") or pid)
            qc = prm.get("quality-condition") or {}
            q = _quality_id(hp, qc.get("quality"), any_ok=True) if qc else 0
            items.append(AA.bp_param_id(pid, prm.get("name") or "", val, q, qc.get("comparator") or "=",
                                        relation=rel, recipe_id=P(hp).recipe.get(prm.get(rel), 0) if rel else 0))
    if missing:
        raise SkillError(f"fill in these parameters: {missing}", parameters=plist)
    if given:
        raise SkillError(f"no such parameter(s) {list(given)}", parameters=plist)
    return AA.u32v(len(items)) + b"".join(items)


def _build_args(hp, direction, flip, mode, bp, parameters):
    d = S.parse_dir(direction)
    f = str(flip or "").lower()
    flags = 0x10 | (AA.BUILD_FLIP_H if "h" in f else 0) | (AA.BUILD_FLIP_V if "v" in f else 0)
    m = _BP_MODES.get(str(mode).lower())
    if m is None:
        raise SkillError(f"mode must be one of {list(_BP_MODES)}")
    extra = _param_values(hp, bp, parameters)
    if extra:
        flags |= 0x80
    return d, m, flags, extra


def _bp_build(x, y, d, m, flags, extra, drag_from=None):
    t, data = A.build(x, y, d, drag_from=drag_from, mode=m, flags=flags)
    return t, data + extra


@skill
def place_blueprint(x, y, direction="north", flip=None, mode="normal", parameters=None, hp=None):
    """Click with the blueprint in your hand at (x,y) (= where the preview's centre goes; snapping blueprints
    snap to their grid). direction rotates it (R: north = as stored, east = 90 degrees clockwise...),
    flip = "h" (F), "v" (G) or "hv"; mode: normal / force (shift: also marks trees, rocks and conflicting
    buildings in the way for deconstruction) / superforce (ctrl+shift). A parametrised blueprint (its
    `parameters` in the hand's blueprint) needs parameters = {parameter id or name: value} (item / recipe /
    fluid name, or a number), like the window the game shows. Places ghosts, which construction robots (or you,
    placing the items by hand) build. The blueprint stays in your hand."""
    hp._keep_cursor_on_error = True        # a failed try must not drop what is in the hand
    bp = _active_bp(_bp_hand(hp)) or {}
    if not (bp.get("entity_count") or bp.get("tiles")):
        raise SkillError("no filled blueprint in your hand (hold / paste / import_blueprint / confirm_blueprint; "
                         "a book: its active page must be a blueprint, see book_page)", hand=cursor(hp))
    d, m, flags, extra = _build_args(hp, direction, flip, mode, bp, parameters)
    sz = bp.get("size") or [1, 1]
    rad = max(sz) / 2 + 3
    a = (x - rad, y - rad, x + rad, y + rad)
    r = _place_and_count(hp, bp, [a], [(x, y)], lambda: [_bp_build(x, y, d, m, flags, extra)])
    return r


def _place_and_count(hp, bp, areas, points, mk):
    names = set(bp.get("entities") or {})

    def count():
        wait_fresh(hp, 0, ("view",), 1)
        n = 0
        for e in S.view(hp).get("entities", []):
            if any(_in(e.get("pos") or [0, 0], a) for a in areas) and (e.get("ghost") in names or e["name"] in names):
                n += 1
        return n
    before = count()
    u0 = _undo_counts(hp)
    acts = []
    for (px, py), b_ in zip(points, mk()):
        acts += [A.selected_entity_changed(px, py), b_]
    t = do(hp, *acts, kinds=("self",))
    try:
        wait_until(hp, lambda: _undo_counts(hp) != u0, 3, "placement")
    except SkillError:
        pass
    big = (min(a[0] for a in areas), min(a[1] for a in areas), max(a[2] for a in areas), max(a[3] for a in areas))
    r = _marks(hp, big, t + 2)
    placed = count() - before
    if _undo_counts(hp) == u0 and placed <= 0:
        raise SkillError("nothing was placed: the spot is blocked (buildings, water, trees/rocks - try mode "
                         "'force'), or everything is already built there", area=big)
    r["placed"] = placed      # ghosts + already built by robots, of the blueprint's building types, in the area
    r["undo_steps"] = _undo_counts(hp)[0]
    return r


@skill
def drag_blueprint(points, direction="north", flip=None, mode="normal", parameters=None, hp=None):
    """Hold the mouse button and drag with the blueprint in your hand: one copy at each of `points`
    ([[x,y], ...], in drag order - e.g. a row spaced by the blueprint's size; the game places the copies the
    real drag would). Same direction / flip / mode / parameters as place_blueprint."""
    hp._keep_cursor_on_error = True        # a failed try must not drop what is in the hand
    bp = _active_bp(_bp_hand(hp)) or {}
    if not (bp.get("entity_count") or bp.get("tiles")):
        raise SkillError("no filled blueprint in your hand", hand=cursor(hp))
    pts = [(float(p_[0]), float(p_[1])) for p_ in points or []]
    if len(pts) < 2:
        raise SkillError("give at least 2 points (one point: place_blueprint)")
    d, m, flags, extra = _build_args(hp, direction, flip, mode, bp, parameters)
    sz = bp.get("size") or [1, 1]
    rad = max(sz) / 2 + 3
    areas = [(px - rad, py - rad, px + rad, py + rad) for px, py in pts]
    return _place_and_count(hp, bp, areas, pts, lambda: [_bp_build(px, py, d, m, flags, extra,
                                                                    drag_from=pts[k - 1] if k else None)
                                                         for k, (px, py) in enumerate(pts)])


@skill
def parametrise_blueprint(slot, parameters, hp=None):
    """Blueprint in main slot `slot`: its 'Parametrise' window. parameters = the whole new list, each
    {"id": what the blueprint uses now (item / recipe / fluid / signal name, e.g. iron-gear-wheel),
     "parameter": "parameter-0".."parameter-9" (turns it into that parameter), "name": label, optional
     "quality" + "comparator", optional "ingredient-of"/"product-of": <recipe> (filled automatically from another
     parameter's recipe)}  or a number {"number": 7, "name": ..., "variable": "x", "formula": "x*2",
     "parametrise": false to leave that number fixed (default: it becomes a parameter)}.
    Placing it then asks for the values (place_blueprint parameters=...). Returns the blueprint's parameters."""
    if not isinstance(parameters, list):
        raise SkillError("parameters must be a list")
    items = []
    for prm in parameters:
        if "number" in prm:
            num = int(prm["number"])
            items.append(AA.bp_param_number(num, prm.get("name") or "", None, prm.get("variable"),
                                            prm.get("formula"), parametrised=prm.get("parametrise", True)))
        else:
            if not prm.get("id"):
                raise SkillError(f"each parameter needs 'id' or 'number': {prm}")
            rel = next((k for k in ("ingredient-of", "product-of", "item-ingredient-of", "fluid-ingredient-of")
                        if prm.get(k)), None)
            if rel and prm[rel] not in P(hp).recipe:
                raise SkillError(f"unknown recipe {prm[rel]!r}")
            items.append(AA.bp_param_id(prm["id"], prm.get("name") or "", prm.get("parameter"),
                                        _quality_id(hp, prm.get("quality"), any_ok=True), prm.get("comparator") or "=",
                                        relation=rel, recipe_id=P(hp).recipe[prm[rel]] if rel else 0))
    _open_slot_item(hp, slot, ("blueprint",), "blueprint")
    try:
        t = do(hp, AA.parametrise_blueprint(items), kinds=("inv",))
    finally:
        S.close_entity(hp)
    # the parameter list is read from the item's own data (refreshed every 2 s): reopen to see the new one
    want = [("number" in prm and prm.get("parametrise", True) is False) for prm in parameters]

    def fresh():
        b_ = (S._opened(hp) or {}).get("blueprint")
        got = (b_ or {}).get("parameters") or []
        return b_ if [bool(x.get("not-parametrised")) for x in got] == want else None
    time.sleep(0.3)
    _open_slot_item(hp, slot, ("blueprint",), "blueprint")
    try:
        bp = wait_until(hp, fresh, 5, "the new parameter list")
    finally:
        S.close_entity(hp)
    return {"parameters": bp.get("parameters"), "entities": bp.get("entities"), "list": bp.get("list")}


# ---------------------------------------------------------------- blueprint library
# The game's personal blueprint library lives on the player's own computer (the real client keeps it in a local
# file, not in the save); for the AI that file is run/<name>/blueprint_library.json, filled with the same export
# strings. Taking one out = the client importing it into the hand.
def _lib_path(hp):
    import os
    return os.path.join(hp.rundir, "blueprint_library.json")


def _lib_load(hp):
    import os
    p_ = _lib_path(hp)
    if not os.path.exists(p_):
        return {}
    with open(p_, encoding="utf-8") as f:
        return _json.load(f)


def _lib_store(hp, lib):
    import os
    p_ = _lib_path(hp)
    with open(p_ + ".tmp", "w", encoding="utf-8") as f:
        _json.dump(lib, f, ensure_ascii=False, indent=1)
    os.replace(p_ + ".tmp", p_)


def _bp_summary(st):
    j = _decode_bp_string(st)
    kind = next(iter(j), None)
    b_ = j.get(kind) or {}
    out = {"kind": kind, "label": b_.get("label")}
    if kind == "blueprint":
        out["entity_count"] = len(b_.get("entities") or [])
        if b_.get("parameters"):
            out["parameters"] = len(b_["parameters"])
    elif kind == "blueprint_book":
        out["pages"] = len(b_.get("blueprints") or [])
    return out


@skill
def library_save(slot, name=None, hp=None):
    """Drag the blueprint / book / planner in main slot `slot` into your personal blueprint library (B). name =
    the library entry's name (default: its label). The item stays in the inventory."""
    x = _export(hp, slot)
    summ = _bp_summary(x["string"])
    key = name or summ.get("label") or f"{summ.get('kind')}-{int(time.time())}"
    lib = _lib_load(hp)
    lib[key] = {"string": x["string"], "saved": time.strftime("%Y-%m-%d %H:%M:%S"), **summ}
    _lib_store(hp, lib)
    return {"name": key, **summ, "library_size": len(lib)}


@skill
def library_list(hp=None):
    """The personal blueprint library (B): name, kind, label, size of every entry."""
    lib = _lib_load(hp)
    return {"entries": [{"name": k, **{kk: v for kk, v in e.items() if kk != "string"}} for k, e in lib.items()]}


@skill
def library_take(name, hp=None):
    """Click an entry of the personal blueprint library: a copy of it lands in your hand (the library keeps it)."""
    lib = _lib_load(hp)
    if name not in lib:
        raise SkillError(f"no library entry {name!r}", entries=list(lib))
    r = import_blueprint(lib[name]["string"], hp=hp)
    if not r.get("ok"):
        raise SkillError(r.get("error"))
    return {k: v for k, v in r.items() if k not in ("ok", "secs")}


@skill
def library_delete(name, hp=None):
    """Delete an entry of the personal blueprint library."""
    lib = _lib_load(hp)
    if name not in lib:
        raise SkillError(f"no library entry {name!r}", entries=list(lib))
    del lib[name]
    _lib_store(hp, lib)
    return {"deleted": name, "library_size": len(lib)}


@skill
def undo(hp=None):
    """Ctrl+Z: revert your last undoable change (placed blueprint/ghosts, marks, cut, built/removed buildings)."""
    u0 = _undo_counts(hp)
    if not u0[0]:
        raise SkillError("nothing to undo")
    do(hp, AA.undo(), kinds=("self",))
    wait_until(hp, lambda: _undo_counts(hp) != u0, 3, "undo")
    u = _undo_counts(hp)
    return {"undo_steps": u[0], "redo_steps": u[1]}


@skill
def redo(hp=None):
    """Ctrl+Y: redo what undo reverted."""
    u0 = _undo_counts(hp)
    if not u0[1]:
        raise SkillError("nothing to redo")
    do(hp, AA.redo(), kinds=("self",))
    wait_until(hp, lambda: _undo_counts(hp) != u0, 3, "redo")
    u = _undo_counts(hp)
    return {"undo_steps": u[0], "redo_steps": u[1]}


def _decode_bp_string(s):
    s = "".join(str(s).split())
    if not s.startswith("0"):
        raise SkillError("not a blueprint string (it must start with 0)")
    try:
        return _json.loads(_zlib.decompress(_b64.b64decode(s[1:])))
    except Exception as e:  # noqa: BLE001
        raise SkillError(f"invalid blueprint string ({type(e).__name__})")


@skill
def import_blueprint(string, hp=None):
    """Shortcut 'Import string': paste a blueprint / book / planner string; it lands in your hand."""
    j = _decode_bp_string(string)
    kind = next(iter(j), None)
    s = "".join(str(string).split())
    hp._keep_cursor_on_error = True
    clear_hand(hp)
    do(hp, AA.import_blueprint_string(s), kinds=("self",))
    want = {"blueprint": "blueprint", "blueprint_book": "blueprint-book",
            "deconstruction_planner": "deconstruction-planner", "upgrade_planner": "upgrade-planner"}.get(kind)
    # sent as 100-byte segments, one per tick (like the real client): long strings take a few seconds
    try:
        wait_until(hp, lambda: (cursor(hp) or {}).get("name") == want and
                   (want != "blueprint" or (_bp_hand(hp) or {}).get("entity_count") is not None),
                   5 + len(s) / 100 / 60 * 1.5, "imported item in hand")
    except SkillError:
        raise SkillError("the game did not accept the string", kind=kind, hand=cursor(hp))
    return {"kind": kind, "hand": cursor(hp), "blueprint": _bp_hand(hp)}


@skill
def export_blueprint(slot, hp=None):
    """Open the blueprint / book / planner in main-inventory slot `slot` (1-based) and read its 'Export string'
    (copy to clipboard), then close it. A blueprint in the hand: stow_hand slot=N first."""
    row = next((r for r in ((hp.perc.get("inv") or {}).get("main") or {}).get("slots") or [] if r[0] == int(slot)), None)
    if not row:
        raise SkillError(f"main slot {slot} is empty")
    if (gd()["items"].get(row[1]) or {}).get("type") not in ("blueprint", "blueprint-book", "deconstruction-item",
                                                             "upgrade-item"):
        raise SkillError(f"{row[1]} has no export string")
    x = _export(hp, slot)
    return {"item": x.get("item"), "string": x["string"], "length": len(x["string"])}


def _export(hp, slot):
    S.close_entity(hp)
    loc = A.item_signature(0, item_number=A.NO_SIGNATURE) + A.player_slot(int(slot) - 1)
    t = do(hp, AA.open_item(loc), kinds=("self", "inv"))
    try:
        x = wait_until(hp, lambda: (hp.perc.get("bp_export") or {}).get("t", -1) >= t and hp.perc["bp_export"],
                       30, "export string")
    finally:
        S.close_entity(hp)
    if not x.get("string"):
        raise SkillError(f"export failed: {x.get('error')}")
    return x


def _slot_row(hp, slot):
    return next((r for r in ((hp.perc.get("inv") or {}).get("main") or {}).get("slots") or [] if r[0] == int(slot)), None)


def _open_slot_item(hp, slot, types, what):
    """open the blueprint / planner / book in main slot `slot` (its GUI, like clicking it with the inventory open);
    returns the opened detail."""
    row = _slot_row(hp, slot)
    if not row or (gd()["items"].get(row[1]) or {}).get("type") not in types:
        raise SkillError(f"main slot {slot} holds {row and row[1]}, not a {what}"
                         + (" (a fresh tool from take_tool: stow_hand slot=N first)" if not row else ""))
    S.close_entity(hp)
    do(hp, AA.open_item(A.item_signature(0, item_number=A.NO_SIGNATURE) + A.player_slot(int(slot) - 1)),
       kinds=("self", "inv"))
    return wait_until(hp, lambda: ((S._opened(hp) or {}).get("item") or {}).get("name") == row[1] and S._opened(hp),
                      4, f"{what} window")


def _quality_id(hp, q, any_ok=False):
    if q in (None, "", "any"):
        if any_ok:
            return 0
        q = "normal"
    if q not in P(hp).quality:
        raise SkillError(f"unknown quality {q!r}: {sorted(P(hp).quality)}")
    return P(hp).quality[q]


@skill
def set_upgrade_mapping(slot, row, old=None, new=None, old_quality=None, comparator="=", new_quality=None, hp=None):
    """Upgrade planner in main-inventory slot `slot` (1-based): open it and set mapping row `row` (1-based):
    old -> new. Buildings (entity names, e.g. transport-belt -> fast-transport-belt) or modules (item names,
    e.g. speed-module -> speed-module-2: the modules inside machines are swapped). old_quality (+ comparator
    = < > <= >= !=) restricts which old ones are hit (default any quality); new_quality = quality of the
    replacement (default normal, e.g. assembling-machine-2 normal -> assembling-machine-2 uncommon).
    old/new omitted = clear that side. Closes it again. Returns all mappings."""
    pe, items = P(hp).entity, gd()["items"]
    mod = lambda n: n and (items.get(n) or {}).get("type") == "module"
    is_mod = mod(old) or mod(new)
    for n in (old, new):
        if n and not (n in pe and not is_mod) and not (is_mod and mod(n)):
            raise SkillError(f"unknown building {n!r}" if not is_mod else f"{n!r}: both sides must be modules")
    if old and new and not is_mod:
        # the planner window only offers buildings of the same kind and footprint as the 'from' one
        ge = gd()["entities"]
        eo, en = ge.get(old) or {}, ge.get(new) or {}
        if eo.get("type") != en.get("type") or eo.get("collision_box") != en.get("collision_box"):
            raise SkillError(f"{old} cannot be upgraded to {new}: the planner only offers buildings of the same "
                             f"kind and size ({eo.get('type')} vs {en.get('type')})")
    if comparator not in AA.CMP:
        raise SkillError(f"comparator must be one of {list(AA.CMP)}")
    oq, nq = _quality_id(hp, old_quality, any_ok=True), _quality_id(hp, new_quality)
    _open_slot_item(hp, slot, ("upgrade-item",), "upgrade-planner")
    try:
        wait_until(hp, lambda: (S._opened(hp) or {}).get("mappers") is not None, 4, "upgrade planner window")
        i = int(row) - 1
        if is_mod:
            a = AA.select_mapper_slot_from(i, module_item_id=P(hp).item[old] if old else 0, quality=oq if old else 0,
                                           comparator=comparator)
            b_ = AA.select_mapper_slot_to(i, module_item_id=P(hp).item[new] if new else 0, quality=nq)
        else:
            a = AA.select_mapper_slot_from(i, entity_id=pe[old] if old else 0, quality=oq if old else 0,
                                           comparator=comparator)
            b_ = AA.select_mapper_slot_to(i, entity_id=pe[new] if new else 0, quality=nq)
        do(hp, a, b_, kinds=("inv",))

        def ok():
            m = next((x for x in (S._opened(hp) or {}).get("mappers") or [] if x["index"] == int(row)), {})
            return (m.get("from") == old and m.get("to") == new and
                    (not new or (m.get("to_quality") or "normal") == (new_quality or "normal")) and
                    (not old or m.get("from_quality") == (old_quality if old_quality not in (None, "", "any") else None)))
        try:
            wait_until(hp, ok, 3, "mapping")
        except SkillError:
            raise SkillError("the mapping did not change as asked", mappers=(S._opened(hp) or {}).get("mappers"))
        m = (S._opened(hp) or {}).get("mappers")
    finally:
        S.close_entity(hp)
    return {"mappers": m}


_DECON_MODES = ("whitelist", "blacklist")


@skill
def set_decon_options(slot, entity_mode=None, tile_mode=None, trees_and_rocks_only=None, tile_selection=None,
                      hp=None):
    """Deconstruction planner in main slot `slot`: the switches of its window. entity_mode / tile_mode =
    whitelist (only the listed buildings / tiles) or blacklist (everything except them); trees_and_rocks_only
    (true/false); tile_selection = normal / always / never / only (whether tiles are marked too). Only what you
    give is changed."""
    for v in (entity_mode, tile_mode):
        if v is not None and v not in _DECON_MODES:
            raise SkillError(f"mode must be whitelist or blacklist, not {v!r}")
    if tile_selection is not None and tile_selection not in AA.DECON_TILE_SELECTION:
        raise SkillError(f"tile_selection must be one of {list(AA.DECON_TILE_SELECTION)}")
    _open_slot_item(hp, slot, ("deconstruction-item",), "deconstruction-planner")
    try:
        cur = lambda: (S._opened(hp) or {}).get("decon") or {}
        wait_until(hp, lambda: cur().get("entity_mode"), 4, "planner window")
        acts = []
        if entity_mode and cur().get("entity_mode") != entity_mode:
            acts.append(AA.toggle_decon_entity_filter_mode())
        if tile_mode and cur().get("tile_mode") != tile_mode:
            acts.append(AA.toggle_decon_tile_filter_mode())
        if trees_and_rocks_only is not None and bool(cur().get("trees_and_rocks_only")) != _flag(trees_and_rocks_only):
            acts.append(AA.set_decon_trees_and_rocks_only(_flag(trees_and_rocks_only)))
        if tile_selection and cur().get("tile_selection") != tile_selection:
            acts.append(AA.set_decon_tile_selection_mode(tile_selection))
        if acts:
            do(hp, *acts, kinds=("inv",))

            def ok():
                c = cur()
                return ((not entity_mode or c.get("entity_mode") == entity_mode) and
                        (not tile_mode or c.get("tile_mode") == tile_mode) and
                        (trees_and_rocks_only is None or bool(c.get("trees_and_rocks_only")) == _flag(trees_and_rocks_only)) and
                        (not tile_selection or c.get("tile_selection") == tile_selection))
            wait_until(hp, ok, 3, "planner settings", decon=cur())
        d = cur()
    finally:
        S.close_entity(hp)
    return {"decon": d}


@skill
def set_decon_filter(slot, row, entity=None, tile=None, quality=None, comparator="=", hp=None):
    """Deconstruction planner in main slot `slot`: filter slot `row` (1-based). entity = building / tree / rock
    name for the building filters (quality + comparator optional, default any quality), or tile = tile name for
    the tile filters; neither = clear that building slot (tile=\"\" clears the tile slot). Whitelist/blacklist:
    set_decon_options."""
    pe, pt = P(hp).entity, P(hp).tile
    if entity and entity not in pe:
        raise SkillError(f"unknown entity {entity!r}")
    if tile and tile not in pt:
        raise SkillError(f"unknown tile {tile!r}")
    if comparator not in AA.CMP:
        raise SkillError(f"comparator must be one of {list(AA.CMP)}")
    _open_slot_item(hp, slot, ("deconstruction-item",), "deconstruction-planner")
    try:
        cur = lambda: (S._opened(hp) or {}).get("decon") or {}
        wait_until(hp, lambda: cur().get("entity_mode"), 4, "planner window")
        i = int(row) - 1
        if tile is not None:
            do(hp, AA.select_tile_slot(i, pt[tile] if tile else 0), kinds=("inv",))
            want = lambda: (next((f["name"] for f in cur().get("tile_filters") or [] if f["slot"] == int(row)), None)
                            == (tile or None))
        else:
            q = _quality_id(hp, quality, any_ok=True)
            do(hp, AA.select_entity_filter_slot(i, pe[entity] if entity else 0, q, comparator), kinds=("inv",))
            want = lambda: (next((f["name"] for f in cur().get("entity_filters") or [] if f["slot"] == int(row)), None)
                            == (entity or None))
        wait_until(hp, want, 3, "filter slot", decon=cur())
        d = cur()
    finally:
        S.close_entity(hp)
    return {"decon": d}


def _signal_for(hp, name):
    pr = P(hp)
    if name in pr.item:
        return AA.signal('item', pr.item[name])
    if name in pr.fluid:
        return AA.signal('fluid', pr.fluid[name])
    v = pr.by_type.get("virtual-signal", {})
    if name in v:
        return AA.signal('virtual', v[name])
    raise SkillError(f"unknown icon {name!r} (item, fluid or virtual signal name)")


def _icon_names(bp):
    out = []
    for ic in bp.get("icons") or []:
        out.append(ic[1] if isinstance(ic, (list, tuple)) and len(ic) > 1 else ic)
    return out


@skill
def edit_blueprint(slot, label=None, description=None, icons=None, snap_to_grid=None, absolute=None,
                   grid_offset=None, hp=None):
    """Blueprint in main slot `slot`: change its settings in its window - label, description, icons (1-4 item /
    fluid / virtual-signal names), grid snapping: snap_to_grid [w,h] (false = off), absolute (true = snap to the
    map grid), grid_offset [x,y] (absolute only). Unchanged what you do not give. Contents stay the same."""
    o = _open_slot_item(hp, slot, ("blueprint",), "blueprint")
    try:
        bp = wait_until(hp, lambda: (S._opened(hp) or {}).get("blueprint"), 4, "blueprint window")
        new_label = bp.get("label") or "" if label is None else label
        new_desc = bp.get("description") or "" if description is None else description
        new_icons = list(icons) if icons else _icon_names(bp)
        if not new_icons:
            raise SkillError("a blueprint needs at least one icon")
        sigs = [_signal_for(hp, n) for n in new_icons[:4]]
        res = {}
        if label is not None or description is not None or icons:
            do(hp, AA.edit_blueprint_tool_preview(new_label, new_desc, sigs), kinds=("inv",))
            wait_until(hp, lambda: (((S._opened(hp) or {}).get("blueprint") or {}).get("label") or "") == new_label and
                       (((S._opened(hp) or {}).get("blueprint") or {}).get("description") or "") == new_desc, 3,
                       "new label / description")
        if snap_to_grid is not None or absolute is not None or grid_offset is not None:
            # the 'Snap to grid' block of the window is sent with the whole blueprint setup (ReassignBlueprint,
            # which then puts a 'select new contents' tool in the hand: dropped right away = nothing reselected)
            grid = bp.get("snap_to_grid") if snap_to_grid is None else (snap_to_grid or None)
            if grid is not None:
                grid = (int(grid[0]), int(grid[1]))
            absol = bool(bp.get("absolute_snapping")) if absolute is None else _flag(absolute)
            off = tuple(grid_offset) if grid_offset is not None else tuple(bp.get("grid_offset") or (0, 0))
            hp._keep_cursor_on_error = False
            clear_hand(hp)
            do(hp, AA.reassign_blueprint(label=new_label, description=new_desc, icons=sigs, snap_to_grid=grid,
                                         position_relative_to_grid=(off if absol else None) if grid else None),
               kinds=("self", "inv"))
            wait_until(hp, lambda: cursor(hp), 3, "reassign tool")
            do(hp, A.clear_cursor(), kinds=("self", "inv"))
            res["note"] = "grid set with the window's setup data (reassign + drop the selection tool)"
    finally:
        S.close_entity(hp)
    r = _slot_row(hp, slot)
    o = _open_slot_item(hp, slot, ("blueprint",), "blueprint")
    bp = wait_until(hp, lambda: (S._opened(hp) or {}).get("blueprint"), 4, "blueprint window")
    S.close_entity(hp)
    res["blueprint"] = {k: bp.get(k) for k in ("label", "description", "icons", "snap_to_grid", "absolute_snapping",
                                               "grid_offset", "entity_count")}
    want_grid = None if snap_to_grid is None else (list(map(int, snap_to_grid)) if snap_to_grid else None)
    if snap_to_grid is not None and bp.get("snap_to_grid") != want_grid:
        raise SkillError("the grid did not change", blueprint=res["blueprint"])
    return res


@skill
def reassign_blueprint(slot, x1, y1, x2, y2, hp=None):
    """Blueprint in main slot `slot`: its window's 'Select new contents' button, then drag over (x1,y1)-(x2,y2).
    The same blueprint item gets the buildings of that area (label, icons, description, grid stay)."""
    a = _area(x1, y1, x2, y2)
    _open_slot_item(hp, slot, ("blueprint",), "blueprint")
    try:
        bp = wait_until(hp, lambda: (S._opened(hp) or {}).get("blueprint"), 4, "blueprint window")
        sigs = [_signal_for(hp, n) for n in (_icon_names(bp) or [])[:4]]
        grid = bp.get("snap_to_grid")
        off = tuple(bp.get("grid_offset") or (0, 0))
        hp._keep_cursor_on_error = False
        clear_hand(hp)
        do(hp, AA.reassign_blueprint(label=bp.get("label") or "", description=bp.get("description") or "",
                                     icons=sigs, snap_to_grid=tuple(map(int, grid)) if grid else None,
                                     position_relative_to_grid=(off if bp.get("absolute_snapping") else None)
                                     if grid else None),
           kinds=("self", "inv"))
        wait_until(hp, lambda: cursor(hp), 3, "'select new contents' tool in the hand")
        do(hp, AA.select_blueprint_entities(*a), kinds=("self", "inv"))
        time.sleep(0.5)
        if cursor(hp):
            do(hp, A.clear_cursor(), kinds=("self", "inv"))
    finally:
        S.close_entity(hp)
    _open_slot_item(hp, slot, ("blueprint",), "blueprint")
    try:
        nb = wait_until(hp, lambda: (S._opened(hp) or {}).get("blueprint"), 4, "blueprint window")
    finally:
        S.close_entity(hp)
    if (nb.get("entities"), nb.get("tiles")) == (bp.get("entities"), bp.get("tiles")):
        raise SkillError("the blueprint did not change (nothing of yours in that area, or the same buildings)",
                         blueprint={k: nb.get(k) for k in ("label", "entities", "entity_count")})
    return {"before": {"entities": bp.get("entities"), "entity_count": bp.get("entity_count")},
            "blueprint": {k: nb.get(k) for k in ("label", "entities", "entity_count", "size", "list", "icons")}}


@skill
def delete_item(slot, hp=None):
    """Open the blueprint / book / planner in main slot `slot` and press its trash-can (delete) button."""
    row = _slot_row(hp, slot)
    _open_slot_item(hp, slot, ("blueprint", "blueprint-book", "deconstruction-item", "upgrade-item"),
                    "blueprint / book / planner")
    n0 = sum(1 for r in ((hp.perc.get("inv") or {}).get("main") or {}).get("slots") or [] if r[1] == row[1])
    do(hp, AA.destroy_opened_item(), kinds=("self", "inv"))
    try:
        wait_until(hp, lambda: sum(1 for r in ((hp.perc.get("inv") or {}).get("main") or {}).get("slots") or []
                                   if r[1] == row[1]) < n0, 3, "item gone")
    finally:
        S.close_entity(hp)
    return {"deleted": row[1], "inventory": S.inventory(hp)}


def _inner_book(bp):
    """the innermost active book of the book in hand: the one the mouse wheel scrolls."""
    for _ in range(8):
        if bp and bp.get("active_book") and "pages" in bp["active_book"]:
            bp = bp["active_book"]
        else:
            return bp


@skill
def book_page(page, hp=None):
    """Mouse wheel with a blueprint book in your hand: scroll until page `page` is the active one. The wheel
    scrolls the INNERMOST active book (a book whose active page is a sub-book scrolls inside that sub-book), so
    `page` is a `pages[].slot` of that book - returned as `book`. Another sub-book: book_take it out first.
    place_blueprint then places the active page."""
    hp._keep_cursor_on_error = True
    if (cursor(hp) or {}).get("name") != "blueprint-book" or "pages" not in (_bp_hand(hp) or {}):
        raise SkillError("hold a blueprint book first (hold slot=N / book_take)", hand=cursor(hp))

    def inner():
        return _inner_book(_bp_hand(hp)) or {}
    b0 = inner()
    slots = [p_["slot"] for p_ in b0.get("pages") or []]
    page = int(page)
    if page not in slots:
        raise SkillError(f"the scrolled book ({b0.get('label')}) has no page {page}", pages=b0.get("pages"))
    for _ in range(len(slots) + 1):
        act = inner().get("active")
        if act == page:
            break
        i, j = slots.index(act) if act in slots else 0, slots.index(page)
        fwd = (j - i) % len(slots)
        do(hp, AA.cycle_blueprint_book(fwd > len(slots) - fwd), kinds=("self", "inv"))
        try:
            wait_until(hp, lambda: inner().get("active") != act, 2, "page change")
        except SkillError:
            pass
    b = inner()
    if b.get("active") != page:
        raise SkillError("could not switch the page", active=b.get("active"))
    return {"book": b.get("label"), "active": page,
            "page": next(p_ for p_ in b.get("pages") if p_["slot"] == page),
            "blueprint": b.get("active_bp") or b.get("active_book")}


def _open_book(hp, slot):
    row = next((r for r in ((hp.perc.get("inv") or {}).get("main") or {}).get("slots") or [] if r[0] == int(slot)), None)
    if not row or row[1] != "blueprint-book":
        raise SkillError(f"main slot {slot} holds {row and row[1]}, not a blueprint-book", hand=cursor(hp))
    S.close_entity(hp)
    do(hp, AA.open_item(A.item_signature(0, item_number=A.NO_SIGNATURE) + A.player_slot(int(slot) - 1)),
       kinds=("self", "inv"))
    return wait_until(hp, lambda: ((S._opened(hp) or {}).get("blueprint") or {}).get("pages") is not None and
                      (S._opened(hp) or {}).get("blueprint"), 4, "book window")


@skill
def book_take(slot, page, hp=None):
    """Open the blueprint book in main slot `slot` and left-click page `page` (its `pages[].slot`): that
    blueprint / planner / sub-book is taken OUT of the book into your hand (as in the game). Put it back with
    book_put. Scrolling (book_page) only reaches the innermost active book, so this is how you get at another
    sub-book."""
    hp._keep_cursor_on_error = True
    if cursor(hp):
        raise SkillError("empty your hand first (stow_hand)", hand=cursor(hp))
    b = _open_book(hp, slot)
    try:
        pg = next((x for x in b.get("pages") or [] if x["slot"] == int(page)), None)
        if not pg:
            raise SkillError(f"the book has no page {page}", pages=b.get("pages"))
        do(hp, A.cursor_transfer(A.item_loc(A.SRC_OPENED_ITEM, 1, int(page) - 1), 0, item_number=A.NO_SIGNATURE),
           kinds=("self", "inv"))
        wait_until(hp, lambda: (cursor(hp) or {}).get("name") == pg["name"], 3, "page in hand", hand=cursor(hp))
    finally:
        S.close_entity(hp)
    return {"hand": cursor(hp), "taken": pg, "blueprint": _bp_hand(hp)}


@skill
def book_put(slot, page=None, hp=None):
    """Put the blueprint / planner / book in your hand into the blueprint book in main slot `slot`: open it and
    click the (empty) page `page`; no page = the first empty one."""
    hp._keep_cursor_on_error = True
    cur = _tool_hand(hp)
    b = _open_book(hp, slot)
    try:
        used = {x["slot"] for x in b.get("pages") or []}
        if page is None:
            page = next(i for i in range(1, 1000) if i not in used)
        if int(page) in used:
            raise SkillError(f"page {page} of the book is not empty", pages=b.get("pages"))
        n0 = len(used)
        do(hp, A.cursor_transfer(A.item_loc(A.SRC_OPENED_ITEM, 1, int(page) - 1)), kinds=("self", "inv"))
        wait_until(hp, lambda: not cursor(hp), 3, "empty hand", hand=cursor(hp))
        wait_until(hp, lambda: len(((S._opened(hp) or {}).get("blueprint") or {}).get("pages") or []) > n0, 3,
                   "page in the book")
        pages = ((S._opened(hp) or {}).get("blueprint") or {}).get("pages")
    finally:
        S.close_entity(hp)
    return {"put": cur, "page": int(page), "pages": pages}


SKILLS += ["link_poles", "take_tool", "hold", "stow_hand", "select_area", "confirm_blueprint", "paste", "place_blueprint",
           "undo", "redo", "import_blueprint", "export_blueprint", "set_upgrade_mapping", "book_page", "book_take", "book_put",
           "set_decon_options", "set_decon_filter", "edit_blueprint", "reassign_blueprint", "delete_item", "drag_blueprint",
           "parametrise_blueprint", "library_save", "library_list", "library_take", "library_delete"]
SKILLS += ["set_request", "clear_request", "add_request_section", "remove_request_section", "set_request_section_active",
           "set_trash_unrequested", "set_request_from_buffers", "set_request_section_group", "set_storage_filter",
           "put_into_slot", "set_silo_auto_send", "set_requests_enabled", "set_logistics_while_moving"]
