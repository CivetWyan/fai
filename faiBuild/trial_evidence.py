"""Match measurements to the exact generated blueprint and laboratory conditions."""
import json
from pathlib import Path

from planet_checks import fingerprint

DATA = Path(__file__).with_name("data") / "planner_trials.json"


def match(design, existing=False):
    plan = design.get("plan")
    if (existing or not plan or not design.get("blueprint") or not design["validation"]["ok"]
            or plan.get("researched") is not None):
        return None
    if not DATA.is_file():
        return None
    catalog = json.loads(DATA.read_text(encoding="utf8"))
    entry = catalog.get(fingerprint(design))
    if entry and plan.get("supply_limits"):
        entry = next((row for row in entry.get("metered", [])
                      if row["limits"] == plan["supply_limits"]), None)
    if entry and (entry.get("planet"), entry.get("item"), entry.get("target")) == (
            plan["planet"], plan["target"], plan["per_min"]):
        return {k: v for k, v in entry.items() if k != "metered"}
    return None
