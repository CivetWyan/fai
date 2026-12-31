"""Use events before free-form skill errors, especially across a respawn."""
def classify(error, *, died=False, interrupted=False, blind=False):
    text = (error or "").lower()
    if died or "died" in text or "respawning" in text:
        return "died"
    if interrupted or "cancel" in text or "unsafe_crossing" in text:
        return "interrupted"
    if "disconnected" in text or "connection" in text:
        return "disconnected"
    if blind or "mirror stalled" in text or "perception did not update" in text:
        return "mirror_lag"
    groups = {
        "full": ("nothing inserted", "no room for", "inventory is full"),
        "missing_item": ("in inventory", "missing ingredients", "in the inventory", "not enough"),
        "unreachable": ("unreachable", "stuck", "too far", "no path", "no_path", "cannot reach",
                        "no reachable free tile", "could not get within", "walk imprecise"),
        "not_visible": ("nothing to mine", "no longer visible", "not in view", "not found", "in sight"),
        "blocked": ("blocked", "did not appear", "obstacle", "empty spot", "collision"),
        "invalid": ("not unlocked", "no resource", "on fluid", "prerequisite", "trigger technology",
                    "not placeable", "cannot be crafted", "not allowed", "permission"),
        "server_rejected": ("not accepted", "not started", "not set", "no change", "readback"),
        "timeout": ("timeout", "timed out"),
    }
    for name, patterns in groups.items():
        if any(k in text for k in patterns):
            return name
    return "unknown"
