"""One immutable task, one decision at a time, completion by observation only."""
import asyncio
import json
import time
from copy import deepcopy

from faiBrain import notebook
from faiBrain.flow import cycles, drill_drop, hands_off, record_manual
from faiBrain.intent import IntentRunner, manual_count, manual_violation
from faiBrain.model import BadFormat, FormatRetries, Model, Park, TooLong, compact, tokens
from faiBrain.prompt import CHECK, QUERIES, READ, TOOLS, array, actions, messages, require_conclusion, validate, view
from faiThink.config import prototypes
from faiThink.core.registry import contents
from faiThink.plan.milestones import PLAYBOOK, met, record
from faiThink.skills.base import footprint


def check_spec(checks):
    tables = dict(has_item="items", entity_count="entities", working="entities",
                  working_recipe="recipes", researched="technologies", research_started="technologies",
                  production="entities", supplies="entities", hands_off="entities", max_manual_insert="entities")
    validate(checks, array(CHECK, 8), "checks")
    db = prototypes()
    for c in checks:
        kind, name = c["kind"], c["name"]
        if kind not in tables or name not in db[tables[kind]]:
            raise BadFormat(f"未知条件或游戏名称 {kind}/{name}")
        fields = {"kind", "name"}
        if kind in ("has_item", "entity_count", "production", "max_manual_insert"):
            fields.add("count")
            if kind != "max_manual_insert" and c.get("count") == 0:
                raise BadFormat(f"{kind} 数量必须为正整数")
        if kind in ("production", "supplies", "hands_off"):
            fields.update({"unit", "bind"} & c.keys())
        if kind == "hands_off":
            fields.update(("per_min", "minutes"))
            if c.get("per_min", 0) <= 0 or c.get("minutes", 0) <= 0:
                raise BadFormat("hands_off 需要正数 per_min 与 minutes")
        if kind in ("production", "supplies", "hands_off", "max_manual_insert"):
            fields.add("item")
            if c.get("item") not in db["items"]:
                raise BadFormat("需要有效物品名 item")
        if kind == "production" and "working" in c:
            fields.add("working")
        if kind == "supplies":
            fields.add("target")
            if (c.get("target") not in db["entities"]
                    or not db["entities"][name].get("vector_to_place_result")):
                raise BadFormat("supplies 需要有效的采矿机与接收建筑名 target")
        if fields != set(c):
            raise BadFormat(f"{kind} 只需字段 {sorted(fields)}")


def load_task(path):
    data = json.loads(path.read_text(encoding="utf-8"))
    if (not isinstance(data, dict) or set(data) != {"task", "checks"}
            or not isinstance(data["task"], str) or not data["task"].strip()):
        raise BadFormat("任务文件需包含非空 task 原文和 checks 数组")
    check_spec(data["checks"])
    return data


def baseline(wm, state):
    known = {e["unit"]: e for e in wm.registry.local(wm.surface) if e.get("unit")}
    known.update((e["unit"], e) for e in wm.view.get("entities", ()) if e.get("unit") in known)
    units = known.values()
    state["counters"] = {str(e["unit"]): [e.get("recipe"), e["products_finished"]]
                         for e in units if e.get("products_finished") is not None}
    state["initial"] = {str(e["unit"]): dict(contents(e, "output")) for e in units if e.get("output")}
    state["inputs"] = {str(e["unit"]): dict(contents(e, "input") or contents(e)) for e in units}


def transfers(state, result):
    """Only verified player transfers affect the production and input baselines."""
    for event in result.get("manual_events", ()):
        record_manual(state, event)
    for fact in result.get("facts", ()):
        if not result.get("manual_events") and fact.get("name") in ("fuel", "insert", "craft"):
            record_manual(state, dict(fact, tick=fact.get("tick", result.get("tick", 0))))
        if fact.get("name") == "mine" and fact.get("present") is False:
            for key, pair in list(state.get("links", {}).items()):
                if fact["unit"] in (pair["source"], pair["receiver"]):
                    del state["links"][key]
    for move in result.get("transfers", ()):
        if (move.get("name") in ("insert", "fuel") and not result.get("manual_events")
                and not any(f.get("name") == move["name"] and f.get("unit") == move["unit"]
                            and f.get("item") == move["item"] for f in result.get("facts", ()))):
            record_manual(state, dict(move, tick=move.get("tick", result.get("tick", 0))))
        field = "taken" if move["name"] == "take" else "inserted"
        stock = state.setdefault(field, {}).setdefault(str(move["unit"]), {})
        item = move["item"]
        amount = move.get("output_count", move["count"]) if move["name"] == "take" else move["count"]
        stock[item] = stock.get(item, 0) + amount
        if move["name"] == "insert" and move.get("machine"):
            manual = state.setdefault("manual", {}).setdefault(move["machine"], {})
            manual[item] = manual.get(item, 0) + move["count"]


def delivery(state, source, receivers, item):
    """Sample each source/receiver independently. A completion is evidence, not an item count."""
    db = prototypes()
    drop = drill_drop(source)
    for row in receivers:
        tiles = footprint(dict(item=row["name"], x=row["pos"][0], y=row["pos"][1], direction=row.get("dir")))
        if row is source or drop not in tiles:
            continue
        unit = str(row["unit"])
        key = f"{source['unit']}/{unit}/{item}"
        pair = state.setdefault("links", {}).setdefault(key, dict(
            source=source["unit"], receiver=row["unit"], origin=list(source["pos"]), dest=list(row["pos"]),
            name=source["name"], target=row["name"], item=item, delivered=0))
        pair["worked"] = pair.get("worked", False) or source.get("status") == "working"
        manual = state.get("inserted", {}).get(unit, {}).get(item, 0)
        added = manual - pair.get("manual", 0)
        container = db["entities"][row["name"]].get("type") in ("container", "logistic-container")
        now = (contents(row) if container else contents(row, "input"))[item]
        initial = state.get("inputs", {}).get(unit, {}).get(item, 0)
        increase = now - pair.get("input", initial) - added
        finished = row.get("products_finished")
        before = pair.get("finished")
        recipe = row.get("recipe") or pair.get("recipe")
        uses_item = any(i["name"] == item for i in db["recipes"].get(recipe, {}).get("ingredients", ()))
        if pair["worked"]:
            if increase > 0:
                pair["delivered"] += increase
                pair["proof"] = dict(drop=drop, input_increase=increase)
            elif (not added and finished is not None and before is not None and finished > before
                  and uses_item and pair.get("recipe") in (None, recipe)):
                pair["proof"] = dict(drop=drop, recipe=recipe, finished=[before, finished], manual_added=0)
        pair.update(input=now, manual=manual, finished=finished, recipe=recipe)
        return pair["delivered"]
    return 0


def prune_links(wm, state):
    """Keep off-screen registered pairs, discard observations after removal or relocation."""
    known = {e.get("unit"): e for e in wm.registry.local(wm.surface)}
    known.update((e["unit"], e) for e in wm.view.get("entities", ()) if e.get("unit") and e["unit"] in known)
    for key, pair in list(state["links"].items()):
        if any(known.get(pair[role], {}).get("pos") != pair[pos]
               for role, pos in (("source", "origin"), ("receiver", "dest"))):
            # A relocated pair must not reclaim an old stack as a new delivery.
            receiver = known.get(pair["receiver"])
            if receiver:
                unit, item = str(receiver["unit"]), pair["item"]
                inserted = state.get("inserted", {}).get(unit, {}).get(item, 0)
                state.setdefault("inputs", {}).setdefault(unit, {})[item] = contents(receiver)[item] - inserted
            del state["links"][key]


def progress(wm, state, *, details=False):
    evidence, groups = [], {}
    checks = state.get("checks", ())

    def binding(c):
        if "bind" in c:
            return ("bind", c["bind"])
        machine = c.get("target", c["name"])
        if any(o["kind"] == "supplies" and o["target"] == machine and "bind" not in o for o in checks):
            return ("receiver", machine)
        return ("machine", machine, c["item"])

    for i, c in enumerate(checks):
        if c["kind"] in ("production", "supplies", "hands_off"):
            groups.setdefault(binding(c), {})[i] = {}
    if state.get("links"):
        prune_links(wm, state)
    units = [e for e in wm.view.get("entities", ()) if wm.registry.owns(wm.surface, e)]
    for i, c in enumerate(checks):
        proof = {}
        kind, name = c["kind"], c["name"]
        target = c.get("count", 1)
        if kind == "max_manual_insert":
            current = manual_count(state, c)
            evidence.append(dict(**c, actual=current, excess=max(0, current-target), met=current <= target))
            continue
        if kind in ("production", "supplies", "hands_off"):
            group = groups[binding(c)]
            candidates = group[i]
        if kind == "hands_off":
            samples, error = hands_off(wm, state, c, units, individual=len(group) > 1)
            current, cause, proof = max(samples, key=lambda x: (not x[1], x[0]), default=(0, error, {}))
            for rate, reason, sample in samples:
                if not reason:
                    candidates[sample["units"][0]] = (rate, sample)
            fact = dict(**c, actual=current, missing=max(0, c["per_min"] - current), met=not cause)
            if cause:
                fact["cause"] = cause
            if details and proof:
                fact["evidence"] = proof
            evidence.append(fact)
            continue
        if kind in ("production", "supplies"):
            sources = [e for e in units if e["name"] == name]
            current = 0
            item = c["item"]
            drill = prototypes()["entities"][name].get("vector_to_place_result")
            if drill:
                receivers = [e for e in units if not c.get("target") or e["name"] == c["target"]]
            eligible = 0
            for machine in sources:
                if kind == "production" and machine["unit"] != c.get("unit", machine["unit"]):
                    continue
                if drill:
                    amount = delivery(state, machine, receivers, item)
                    if kind == "supplies":
                        continue
                else:
                    unit = str(machine["unit"])
                    start = state["initial"].get(unit, {}).get(item, 0)
                    taken = state.get("taken", {}).get(unit, {}).get(item, 0)
                    amount = contents(machine, "output")[item] + taken - start
                    # A belt can empty the output slot between two samples.
                    count = machine.get("products_finished")
                    first = None
                    if count is not None:
                        counters = state.setdefault("counters", {})
                        recipe = machine.get("recipe")
                        first = counters.setdefault(unit, [recipe, count])
                        if first[0] != recipe or count < first[1]:
                            first = counters[unit] = [recipe, count]
                        amount = max(amount, (count - first[1]) * cycles(machine, item))
                    if machine.get("status") == "working":
                        state.setdefault("last_working", {})[unit] = dict(
                            tick=wm.tick, recipe=machine.get("recipe"), finished=machine.get("products_finished"))
                current = max(current, amount)
                if c.get("working") and machine.get("status") != "working":
                    continue
                sample = {k: machine[k] for k in ("unit", "pos", "status", "recipe", "products_finished", "output")
                          if k in machine}
                if not drill:
                    sample.update(initial=start, taken=taken, first_counter=first,
                                  last_working=state.get("last_working", {}).get(unit))
                if amount >= target:
                    candidates[machine["unit"]] = (amount, sample)
                if amount > eligible:
                    eligible, proof = amount, sample
            if kind == "supplies":
                for pair in state.get("links", {}).values():
                    if ("proof" in pair and pair["name"] == name and pair["target"] == c["target"]
                            and pair["item"] == item and pair["receiver"] == c.get("unit", pair["receiver"])):
                        current, proof = 1, pair.copy()
                        candidates[pair["receiver"]] = (1, proof)
            ok = (eligible if c.get("working") else current) >= target
        elif kind == "research_started":
            r = wm.research
            proof = dict(current=r.get("current"), progress=r.get("progress"), completed=name in wm.done,
                         tick=r.get("t"))
            ok = proof["completed"] or (proof["current"] == name and (proof["progress"] or 0) > 0)
            current = int(ok)
        elif kind == "has_item":
            # A furnace's output is not a chest inventory. Read the current
            # observation, not a pre-withdrawal value retained out of view.
            current = wm.stock[name] + sum(max(contents(e)[name], contents(e, "output")[name])
                                           for e in units)
            ok = current >= target
        elif kind == "entity_count":
            current = len(wm.registry.local(wm.surface, name))
            ok = met(wm, {kind: dict(name=name, count=target)})
        else:
            ok = met(wm, {kind: name})
            current = int(ok)
        fact = dict(**c, actual=current, missing=max(0, target-current), met=ok)
        if c.get("working"):
            fact["working_actual"] = eligible
        if details and proof:
            fact["evidence"] = proof
        evidence.append(fact)
    for group in groups.values():
        if len(group) < 2:
            continue
        common = set.intersection(*(set(matches) for matches in group.values()))
        if not common:
            if all(evidence[i]["met"] for i in group):
                for i in group:
                    evidence[i].update(met=False, cause="关联条件未在同一台设备上成立")
            continue
        unit = min(common)
        for i, matches in group.items():
            actual, proof = matches[unit]
            evidence[i].update(actual=actual, missing=0, met=True)
            if "working_actual" in evidence[i]:
                evidence[i]["working_actual"] = actual
            if details:
                evidence[i]["evidence"] = proof
    return evidence


def shorten(history):
    """Compact only between decisions. Never leave half of a tool/result pair."""
    if len(history) <= 6 or tokens(history) <= 24000:
        return
    last = history[-7]
    failed = [f"#{r['step']} {r['tool']} {r['result'].get('cause', '')}" for r in history[:-6]
              if r["result"]["status"] != "done"]
    del history[:-6]
    return (f"进度 #{last['step']} {last['why'][:60]}；事实 {compact(last['progress'])[:115]}；"
            f"无效办法 {' '.join(failed[-3:])[:120]}；下一步 {last['next'][:60]}")[:400]


def plan_steps(steps, previous):
    result = []
    for raw in steps:
        step = dict(goal=raw) if isinstance(raw, str) else raw.copy()
        step.setdefault("status", "待办")
        if "checks" in step:
            check_spec(step["checks"])
        for old in previous:
            if ("done_tick" in old and step["goal"] == old["goal"]
                    and step.get("checks") == old.get("checks")):
                step.update(status="已完成", done_tick=old["done_tick"])
                break
        if "done_tick" not in step and step["status"] not in ("待办", "受阻", "进行中"):
            raise BadFormat("计划状态限待办、进行中、受阻。完成由游戏核验")
        result.append(step)
    return result


def observe(wm, state):
    notebook.observe(wm, state)
    # Sampling a plan must never change task evidence (notably supplies links).
    tracking = state.setdefault("plan_tracking", {})
    for step in state.get("plan", ()):
        if not step.get("checks") or "done_tick" in step:
            continue
        if "inputs" not in tracking:
            tracking["inputs"] = {k: v.copy() for k, v in state["inputs"].items()}
        sample = {k: state[k] for k in ("initial", "manual", "taken", "inserted", "last_feed", "last_crafts") if k in state}
        sample.update(tracking, checks=step["checks"])
        facts = progress(wm, sample)
        tracking["links"] = sample.get("links", {})
        tracking["windows"] = sample.get("windows", {})
        tracking["counters"] = sample.get("counters", {})
        if all(f["met"] for f in facts):
            step.update(status="已完成", done_tick=wm.tick)


def wait_seconds(tool, args):
    if tool == "query":
        if any(q["tool"] not in ("look", "know") for q in args["requests"]):
            raise BadFormat("只能合并 look、know 查询")
        return max(wait_seconds(q["tool"], q) for q in args["requests"])
    if args.get("wait_s", 0) > 45 or ("wait_s" in args and tool != "look"):
        raise BadFormat("仅 look 可等待，不超过 45 秒")
    return args.get("wait_s", 0)


def describe(scene):
    me = scene["self"]
    resources = " ".join(f"{k}@{v['pos']}" for k, v in scene["resources"].items())
    machines = []
    for row in scene["buildings"]:
        detail = " ".join(f"{k}={row[k]}" for k in ("registered", "take_allowed", "status", "dir", "fuel", "input", "output", "items")
                          if row.get(k) is not None)
        machines.append(f"{row['name']}#{row.get('unit')}@{row['pos']} {detail}")
    inventory = " ".join(f"{k}×{v}" for k, v in scene["inventory"].items())
    return f"位置 {me['pos']} · 背包 {inventory} · 机器 {' / '.join(machines) or '无'} · 资源 {resources}"


class Brain:
    def __init__(self, wm, store, args, executor=None):
        self.wm, self.store, self.args = wm, store, args
        self.task = getattr(args, "task", None)
        self.stopped = False
        self.request = None
        self.wake_at = 0
        if not self.task:
            return
        self.runner = IntentRunner(executor)
        self.model = Model(wm.cfg["llm"], wm.mem, executor.log)
        state = wm.mem.get("brain_task", {})
        fixed = getattr(args, "checks", None)
        if (state.get("task") != self.task or state.get("done")
                or bool(fixed) != state.get("fixed", False) or (fixed and state.get("checks") != fixed)):
            state = dict(task=self.task, step=0, queries=0, history=[], reason="task_started")
            if fixed:
                state.update(checks=fixed, fixed=True)
            wm.mem["brain_task"] = state
        self.state = state
        if state.get("plan") and isinstance(state["plan"][0], str):
            state["plan"] = plan_steps(state["plan"], [])
        if state.get("note"):
            notebook.note(state, dict(text=state.pop("note")), state.get("start_tick", wm.tick))
        wm.mem["goal_complete"] = False
        if state.get("failed"):
            self.stopped = True
            wm.mem["blocker"] = state["failed"]

    async def decide(self, scene):
        state, error = self.state, ""
        proposing = not state.get("checks")
        opening = not proposing and not state.get("plan") and not state["step"]
        conclude = state.get("queries", 0) >= 3 and not (proposing or opening)
        if conclude:
            offered = [require_conclusion(t) for t in TOOLS
                       if t["function"]["name"] not in QUERIES | {"note", "plan", "set_goal"}]
        else:
            offered = [t for t in TOOLS if t["function"]["name"] == "plan" or
                       (not opening and (t["function"]["name"] == "set_goal") == proposing)]
        retries = FormatRetries(self.model)
        short_reply, brief = False, False
        draft = None
        for attempt in range(19):
            try:
                thinking = (opening or proposing or draft is not None or
                            (not short_reply and (attempt >= 2 or state["reason"] == "intent_failed")))
                context = dict(scene, 待复核的修订草案=draft) if draft else scene
                name, args = await self.model.request(
                    messages(state, context, error, brief=brief), tools=offered, thinking=thinking)
                if conclude and not any(t["function"]["name"] == name for t in offered):
                    raise BadFormat("请先填 conclusion 再行动或 wait")
                schema = next((t["function"]["parameters"] for t in (offered if conclude else TOOLS)
                               if t["function"]["name"] == name), None)
                if not schema:
                    raise BadFormat(f"未知工具 {name[:40]}，只能用已列出的工具")
                after = args.pop("after", None) if name not in QUERIES | {"plan", "set_goal", "note"} else None
                validate(args, schema)
                why, following = args.pop("why"), args.pop("next", "")
                conclusion = args.pop("conclusion", None)
                if proposing and name not in ("set_goal", "plan"):
                    raise BadFormat("请先 set_goal")
                if opening and name not in ("set_goal", "plan"):
                    raise BadFormat("开局先用 plan 列计划")
                params = args.copy()
                if name == "plan":
                    params["steps"] = plan_steps(args["steps"], state.get("plan", []))
                    if not thinking:
                        # Only adopt a plan produced in thinking mode on Flash.
                        draft = dict(why=why, steps=args["steps"])
                        error = "草案尚未生效。复核后可用 plan 提交完整修订，或保留原计划继续。"
                        continue
                elif name == "wait":
                    check_spec(args["until"])
                elif name == "note":
                    notebook.check_note(state, args)
                elif name == "set_goal":
                    if not proposing:
                        raise BadFormat("标准已锁定，只能调整办法")
                    check_spec(args["checks"])
                    if tokens(args) > 900:
                        raise BadFormat("目标与计划过长")
                    if "plan" in args:
                        params["plan"] = plan_steps(args["plan"], state.get("plan", []))
                    elif not state.get("plan"):
                        raise BadFormat("请同时提供计划 plan")
                elif name == "actions":
                    try:
                        params["steps"] = actions(self.wm, args["steps"])
                    except KeyError as exc:
                        raise BadFormat(f"动作缺少字段 {exc.args[0]}") from None
                elif name in ("look", "query"):
                    wait_seconds(name, args)
                call = dict(tool=name, args=args, why=why, next=following, seen=scene)
                if conclusion:
                    call["conclusion"] = conclusion
                if after is not None:
                    validate(after, array(READ, 4))
                    wait_seconds("query", dict(requests=after))
                    call["after"] = after
                return call, params
            except BadFormat as exc:
                error = str(exc)[:240]
                await retries.fail(exc)
                brief = short_reply or retries.errors >= 6
                short_reply |= isinstance(exc, TooLong)

    def trace(self, row, scene):
        def line(value, limit):
            return " ".join(str(value).split())[:limit]
        with (self.store.folder / "trace.md").open("a", encoding="utf-8") as out:
            print(f"**#{row['step']} t{scene['tick']} · {line(self.task, 140)}**  ", file=out)
            print(f"看到 {line(describe(scene), 1250)}  ", file=out)
            if row.get("conclusion"):
                print(f"结论 {line(row['conclusion'], 300)}  ", file=out)
            print(f"意图与理由 {line(row['why'], 300)}  ", file=out)
            print(f"调用 {row['tool']} {line(compact(row['args']), 950)} → {line(compact(row['result']), 600)}  ", file=out)
            counts = "、".join(f"{c['kind']} {c['name']} {c['actual']}/{c.get('per_min', c.get('count', 1))}"
                              for c in row["progress"])
            print(f"回读 {counts} · {row['reason']} · 下一步 {line(row['next'], 300)}  ", file=out)

    async def finish(self, call, result):
        state = self.state
        if call.get("after") and "action_result" not in call and not result.get("death"):
            # Persist the action before dispatching the read-only follow-up.
            call["action_result"] = result
            seconds = wait_seconds("query", dict(requests=call["after"]))
            if seconds:
                self.wake_at = time.monotonic() + seconds
                return
            result = await self.read_batch(call["after"])
        if "action_result" in call:
            follow = result
            result = dict(call.pop("action_result"), after=follow)
            if follow.get("death"):
                result.update(status="died", death=follow["death"])
        call.pop("tracking", None)
        call.pop("deadline", None)
        scene = call.pop("seen")
        transfers(state, dict(result, tick=self.wm.tick))
        observe(self.wm, state)
        if result.get("death"):
            state["death_tick"] = result["death"]["tick"]
            state["death"] = result["death"]
        facts = progress(self.wm, state, details=True)
        evidence = [{k: v for k, v in c.items() if k != "evidence"} for c in facts]
        cached = result.get("cached") and result["status"] == "done"
        if not cached:
            state["step"] += 1
        candidate = bool(evidence) and all(c["met"] for c in evidence)
        state["done"] = False
        reason = "intent_done" if result["status"] == "done" else "intent_failed"
        violation = manual_violation(state)
        if violation:
            reason = "goal_failed"
            state["failed"] = violation
            self.wm.mem["blocker"] = violation
            result["violation"] = violation
            call["next"] = violation
            self.stopped = True
        elif candidate:
            if self.request:
                self.request.cancel()
                await asyncio.gather(self.request, return_exceptions=True)
                self.request = None
            reason = "goal_checked"
            state["done"] = self.wm.mem["goal_complete"] = True
            result["evidence"] = facts
        state["reason"] = reason
        row = dict(call, step=state["step"], result=result, progress=evidence, reason=reason)
        self.trace(row, scene)
        state["history"].append(row)
        if summary := shorten(state["history"]):
            state["summary"] = summary
        state.pop("pending", None)
        self.runner.executor.log("brain_cache" if cached else "brain_decision", row)
        if violation:
            await self.model.notify(self.task, violation, evidence)

    async def read_batch(self, requests):
        return await self.runner.call("query", requests=[
            {k: v for k, v in q.items() if k != "wait_s"} for q in requests])

    async def check_wait(self, call):
        state, wm = self.state, self.wm
        until = call["args"]["until"]
        task = progress(wm, state)
        facts = task
        if until != state["checks"]:
            # Keep task-relative production baselines without allowing a wait
            # to prune links or reset any of the task's measurement windows.
            if "tracking" not in call:
                call["tracking"] = deepcopy({k: state.get(k, {}) for k in
                                             ("inputs", "counters", "links", "windows", "last_working")})
            facts = progress(wm, dict(state, **call["tracking"], checks=until))
        if all(c["met"] for c in facts):
            result = dict(status="done")
        elif all(c["met"] for c in task):
            result = dict(status="interrupted", cause="任务已达标，等待条件尚未满足")
        elif time.time() >= call["deadline"]:
            result = dict(status="timeout", cause="等待超时，条件尚未满足")
        else:
            return
        await self.finish(call, dict(result, checks=facts))

    async def task_step(self):
        wm, state = self.wm, self.state
        if self.stopped or state.get("done") or wm.mem.get("paused") or not wm.fresh("self", "inv", "view"):
            return
        if "initial" not in state:
            baseline(wm, state)
            state["start_tick"] = wm.tick
        wm.mem["waiting"] = "等待模型决策" if self.request else "任务观察与核验"
        if wm.mem.get("brain_intent"):
            result = await self.runner.resume()
            if state.get("pending"):
                await self.finish(state["pending"], result)
            return
        death = wm.mem.get("last_death")
        if death and death["tick"] > state.get("death_tick", -1):
            if self.request:
                self.request.cancel()
                await asyncio.gather(self.request, return_exceptions=True)
                self.request = None
            call = state.get("pending") or dict(tool="look", args={}, seen=view(wm),
                                                why="角色死亡，原决策已过期", next="复活后重新观察")
            await self.finish(call, dict(status="died", death=death, cause="角色死亡"))
            return
        if wm.me.get("ticks_to_respawn"):
            return
        if state.get("pending"):
            call = state["pending"]
            if call["tool"] == "wait" and "action_result" not in call:
                return await self.check_wait(call)
            if time.monotonic() < self.wake_at and not all(c["met"] for c in progress(wm, state)):
                return
            if "action_result" in call:
                result = await self.read_batch(call["after"])
            elif call["tool"] == "query":
                result = await self.read_batch(call["args"]["requests"])
            elif call["tool"] == "look":
                params = {k: v for k, v in call["args"].items() if k != "wait_s"}
                result = await self.runner.call("look", **params)
                if result["status"] == "done" and not params:
                    result["changed"] = {k: v for k, v in view(wm).items()
                                         if k in ("tick", "buildings", "inventory") and call["seen"].get(k) != v}
                    if tokens(result) > 600:
                        result["changed"] = dict(tick=wm.tick, detail="详见最新现状")
            else:
                result = next(iter(self.store.recent("brain_result", 1)), None)
                if not result or result["tool"] != call["tool"]:
                    result = dict(status="interrupted", cause="重启后请核对现场")
            await self.finish(call, result)
            return
        evidence = progress(wm, state)
        complete = evidence and all(c["met"] for c in evidence)
        if not complete and self.request and not self.request.done():
            return
        scene = view(wm, evidence)
        if complete:
            await self.finish(dict(tool="look", args={}, seen=scene, why="最新观测已达标", next=""), dict(status="done"))
            return
        if self.request is None:
            observe(wm, state)
            self.request = asyncio.create_task(self.decide(scene))
            return
        request, self.request = self.request, None
        try:
            call, params = request.result()
        except Park as exc:
            self.stopped = True
            wm.mem["blocker"] = str(exc)
            self.runner.executor.log("brain_park", dict(reason=str(exc)))
            self.trace(dict(step=state["step"]+1, why=str(exc), tool="—", args={}, result=dict(status="stopped"),
                            progress=evidence, reason="park", next="保存退出"), scene)
            return
        tool = call["tool"]
        state["queries"] = state.get("queries", 0) + 1 if tool in QUERIES else 0
        result = dict(status="done")
        if tool == "set_goal":
            state.update(params)
        elif tool == "plan":
            state.update(plan=params["steps"], plan_reason=call["why"])
        elif tool == "note":
            result["changed"] = notebook.note(state, params, wm.tick)
        else:
            state["pending"] = call
            if tool == "wait":
                call["deadline"] = time.time() + params["max_s"]
                return await self.check_wait(call)
            if tool in ("look", "query"):
                seconds = wait_seconds(tool, params)
                self.wake_at = time.monotonic() + seconds
                self.runner.executor.log("brain_wait", dict(seconds=seconds))
                return
            result = await self.runner.call(tool, **params)
        await self.finish(call, result)

    async def next_step(self):
        wm = self.wm
        if wm.frames.get("inv") and not self.request:
            for milestone in PLAYBOOK:
                if milestone not in wm.mem["finished"]:
                    record(wm, self.store, milestone)
        if self.task:
            return await self.task_step()
        wm.mem["waiting"] = "原地观察"
        return None

    async def background(self):
        if self.task:
            try:
                await asyncio.Future()
            finally:
                if self.request:
                    self.request.cancel()
                    await asyncio.gather(self.request, return_exceptions=True)

    def chat(self, event):
        """任务模式不接收聊天指令。"""
