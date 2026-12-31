"""Single named input actions. Resolve IDs using the same session table as skills_ext."""
import actions_adv as AA
from skills import P
from skills_ext import _loc_id


def create_named_platform(hp, name, planet):
    return AA.create_space_platform(name, _loc_id(hp, planet), P(hp).item["space-platform-starter-pack"])


def send_cargo_to_orbit(hp, platform_index, platform_surface_index0):
    """Send cargo to an existing platform by orbital destination, without a passenger."""
    dest = AA.cargo_destination("orbit", station=platform_index, surface_index=platform_surface_index0)
    return AA.launch_rocket(dest, flag=False)


def ghost_cursor_for(hp, item):
    return AA.set_ghost_cursor(P(hp).item[item])


def land_on_planet(hp, planet):
    return AA.land_at_planet(_loc_id(hp, planet))


def lay_straight_track(hp, start, direction, count):
    return AA.build_rail(start, direction, [("straight", count)], item_id=P(hp).item["rail"])


def lay_ground_track(hp, start, direction, steps):
    """Short ground-only drags in normal build mode. Never lay ghosts or ramps."""
    if (type(direction) != int or not 0 <= direction < 16 or not isinstance(steps, list)
            or not 1 <= len(steps) <= 8 or any(s not in ("straight", "left", "right") for s in steps)):
        raise ValueError("expected one to eight ground rail pieces")
    return AA.build_rail(start, direction, steps, item_id=P(hp).item["rail"])


def set_refuel_interrupt(hp, train, index, name, station, threshold):
    """Confirm one fuel interrupt using the current game's signal IDs."""
    if type(threshold) != int or not 1 <= threshold <= 100 or not station or not name:
        raise ValueError("missing station or fuel threshold")
    parameter = P(hp).by_type["virtual-signal"]["signal-fuel-parameter"]
    check = AA.circuit_condition(AA.signal("virtual", parameter), "<", constant=threshold)
    target = AA.schedule_record(station, [AA.wait_condition("fuel_full"),
                                        AA.wait_condition("time", ticks=3600, compare_or=True)])
    definition = AA.schedule_interrupt(name, [AA.wait_condition("fuel_item_count_any", cond=check)], [target])
    return AA.edit_interrupt(0, train, index, definition)
