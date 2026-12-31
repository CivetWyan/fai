"""A rate-controlled takeoff for the agricultural science loop, in ordinary game circuits.

Each tick earns rate * 1000 units. Each pack taken costs 3600 * 1000.
The feedback remainder bounds accumulated credit after a cold start or blocked exit.
The inserter sends pickup pulses on red, and only reads the balance on green.
"""
import math

COST = 3600 * 1000
PACK = "agricultural-science-pack"
CREDIT = {"type": "virtual", "name": "signal-T"}
WIRES = (("arm", 1, "spent", 1), ("spent", 3, "balance", 1),
         ("earn", 3, "balance", 1), ("balance", 3, "balance", 1),
         ("balance", 4, "arm", 2))


def install(b, rate, tech):
    if not tech.entity("arithmetic-combinator"):
        b.notes.append("gleba: 缺少算术运算器，农业瓶仅按库存控制，出口可能超产。")
        return
    port = next(q for q in b.ports if q["kind"] == "output" and q["item"] == PACK)
    x, y = port["belt_tile"]
    arm = b.ents[b.occ[x, y - 2]]
    if arm.get("filters") != [PACK]:
        raise ValueError("missing science takeoff")
    # Packs arrive in groups after a lap. One-pack pickups cannot catch them
    # at high rates. Carry about 12 seconds of credit across gaps on the belt.
    hand = max(1, min(12, math.ceil(rate / 20)))
    credit_cap = max(2, math.ceil(rate / 5))
    arm.update(meter="arm", override_stack_size=hand)
    for role, tx, ty, args in (
        ("spent", x - 1, y - 2, dict(first_signal={"type": "item", "name": PACK},
                                    operation="*", second_constant=-COST)),
        ("earn", x + 1, y - 2, dict(first_constant=max(1, round(rate * 1000)),
                                   operation="+", second_constant=0)),
        ("balance", x - 2, y - 1, dict(first_signal=CREDIT, operation="%", second_constant=COST * credit_cap)),
    ):
        b.add("arithmetic-combinator", tx, ty, meter=role, arithmetic=dict(args, output_signal=CREDIT))


def blueprint(src, entities, wires):
    ids = {}
    for i, e in enumerate(src):
        if not e.get("meter"):
            continue
        ids[e["meter"]] = i + 1
        if e["meter"] == "arm":
            control = dict(circuit_enabled=True, circuit_read_hand_contents=True, circuit_hand_read_mode=0,
                           circuit_condition=dict(first_signal=CREDIT, comparator=">", constant=0))
        else:
            control = {"arithmetic_conditions": e["arithmetic"]}
        entities[i]["control_behavior"] = control
    if ids:
        wires.extend([ids[a], i, ids[b], j] for a, i, b, j in WIRES)
