"""Score one completed B1-3 run offline, before checking its in-game evidence."""
import argparse
import json
from pathlib import Path


def _events(folder):
    for path in sorted(folder.glob("*.jsonl")):
        with path.open(encoding="utf-8") as stream:
            for line in stream:
                yield json.loads(line)


def _environment(log):
    desyncs = reconnects = attempts = connections = 0
    ingame = desynced = False
    with log.open(encoding="utf-8") as stream:
        for line in stream:
            # A single CRC mismatch can be logged twice (CRC and map error).
            if " event desync " in line or " RESYNC (desync)" in line:
                if not desynced:
                    desyncs += 1
                desynced = True
            if " RESYNC (" in line:
                attempts += 1
            if " event connecting " in line:
                connections += 1
            if " event ingame " in line:
                ingame = True
                desynced = False
            if " event resynced " in line:
                reconnects += 1
                desynced = False
    # An unsuccessful reconnect also invalidates a run.
    return ingame, desyncs, max(attempts, reconnects, connections - 1)


def _fuel_test(events, actions):
    """A restart before any successful refuel of the tested furnace voids T4.

    Cut off at ignition: a later top-up before the next plate cannot have
    restarted production. Receipts can arrive after ignition or batch end.
    """
    cut = next((r for r in events if r["event"] == "removed"), None)
    ticks = {r["event"]: r["tick"] for r in events
             if cut and r["unit"] == cut["unit"] and r["tick"] >= cut["tick"]}
    resumed = ticks.get("production_resumed")
    ignition = ticks.get("relit", resumed)
    refueled = None
    pending = {}
    if ignition:
        for row in actions:
            # cancel/stop_walk are control records, not game steps.
            if row.get("control"):
                continue
            if row["kind"] == "intent":
                pending[row["tick"]] = row["step"]
            elif row["kind"] == "result":
                sent = row.get("sent_tick")
                step = pending.pop(sent, {})
                data = row.get("receipt", {}).get("data") or {}
                if (step.get("args", {}).get("entity") != cut["unit"]
                        or not cut["tick"] < sent <= ignition or data.get("inserted", 0) <= 0):
                    continue
                # Generic insert can also put fuel into the burner inventory.
                if step["name"] == "insert":
                    from faiThink.config import prototypes
                    if not prototypes()["items"].get(data.get("item"), {}).get("fuel_value"):
                        continue
                elif step["name"] != "fuel":
                    continue
                refueled = sent
                break
    return dict(fuel=[r["event"] for r in events], fuel_ticks=ticks, refueled=refueled,
                auto_resumed=bool(resumed and not refueled))


def score(memory, log, *, t5=False, t4=None):
    """Count each decision once, including failed batches with completed transfers."""
    ingame, desyncs, reconnects = _environment(Path(log))
    memory = Path(memory)
    last = {}
    steps = failures = calls = manual_iron = 0
    yuan = 0.0
    stopped = False
    for row in _events(memory / "decisions"):
        kind = row["kind"]
        if kind == "brain_decision":
            steps += 1
            failures += row["result"]["status"] in ("failed", "timeout")
            last = row
        elif kind == "brain_usage":
            calls += 1
            yuan += row["estimated_yuan"]
        elif kind == "brain_result":
            manual_iron += sum(
                t["count"] for t in row.get("transfers", ())
                if t["name"] == "insert" and t["item"] == "iron-ore"
            )
        elif kind == "stop":
            stopped = True

    # A receipt can record an insertion even if the subsequent readback failed.
    # Both streams describe the same actions, so don't add their counts together.
    inserted = 0
    for row in _events(memory / "actions"):
        if row["kind"] == "result":
            data = row.get("receipt", {}).get("data") or {}
            if data.get("item") == "iron-ore":
                inserted += data.get("inserted", 0)
    manual_iron = max(manual_iron, inserted)
    reason = last.get("reason")
    valid = ingame and not (desyncs or reconnects) and stopped and steps > 0
    violation = t5 and manual_iron > 0
    test = {}
    if t4 is not None:
        path = Path(t4)
        events = [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []
        test = _fuel_test(events, _events(memory / "actions"))
        valid = valid and not test["auto_resumed"]
    eligible = valid and reason == "goal_checked" and not violation
    if test:
        eligible = eligible and {"no_fuel", "production_resumed"}.issubset(test["fuel_ticks"])
    return dict(steps=steps, failures=failures, calls=calls, yuan=round(yuan, 8),
                desyncs=desyncs, reconnects=reconnects, reason=reason,
                manual_iron=manual_iron, valid=valid, t5_violation=violation,
                goal_checked=reason == "goal_checked", progress=last.get("progress", []),
                eligible=eligible, **test)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("memory", type=Path)
    parser.add_argument("log", type=Path)
    parser.add_argument("--t5", action="store_true")
    parser.add_argument("--t4", type=Path, help="test server's take-fuel.jsonl")
    args = parser.parse_args()
    print(json.dumps(score(args.memory, args.log, t5=args.t5, t4=args.t4), ensure_ascii=False))
