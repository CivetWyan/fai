"""One durable tool call at a time. Only a fresh observation can finish it."""
import asyncio
import inspect
import json
import math
import re
import time
from uuid import uuid4

from faiBrain import notebook, opening
from faiBrain.inspect_tools import bounded, detail, indexes, know
from faiBrain.model import tokens
from faiBrain.state import look as look  # Preserve the public faiBrain.intent.look entry point.
from faiThink.config import prototypes
from faiThink.core.registry import contents
from faiThink.exec.executor import Step, observed, satisfied
from faiThink.reflex.reflex import emergency
from faiThink.skills.base import footprint
from faiThink.skills.logistics_self import acquire, craft, fetch, hand_bill


def _drop_at(wm, tile):
    # A receiving building's centre need not be on the output tile.
    for row in wm.view.get("entities", ()):
        if row.get("ghost") or row.get("type") == "character":
            continue
        x, y = row["pos"]
        if tile in footprint(dict(item=row["name"], x=x, y=y, direction=row.get("dir", 0))):
            return {k: row[k] for k in ("name", "unit", "pos") if k in row}
    return {".": "空地", "w": "水", "?": "未知"}.get(wm.tile(tile), "有障碍")


def _action_fact(wm, step):
    if step.name == "walk_to":
        return dict(name=step.name, pos=list(wm.pos), requested_pos=step.expect["pos"])
    if step.name == "pickup":
        if step.expect["kind"] == "stock":
            item = step.expect["item"]
            return dict(name="collect", pos=step.expect["pos"], item=item,
                        inventory=wm.stock[item], delta=wm.stock[item] - step.expect["before"])
        return dict(name="mine", unit=step.args["entity"], pos=step.expect["pos"],
                    present=bool(wm.find(step.args["entity"])))
    if step.name == "repair":
        row = wm.find(step.args["entity"]) or {}
        return dict(name="repair", unit=step.args["entity"], before=step.expect["before"],
                    health=row.get("health", "已无损伤" if row else "未知"))
    if step.name != "place" or step.expect["kind"] != "built":
        return
    row = wm.at(step.expect["pos"], step.expect["name"])
    requested = [step.args["x"], step.args["y"]]
    if not row or ("receipt_unit" in step.expect and row.get("unit") != step.expect["receipt_unit"]):
        unit, actual = step.expect.get("receipt_unit"), (row or {}).get("unit")
        return dict(name=step.name, requested_pos=requested, pos=step.expect["pos"],
                    unit=unit, observed_unit=actual,
                    difference=f"要求在{requested}放置，回执{step.expect['pos']} #{unit}，现场编号{actual or '未知'}，身份未核实")
    fact = dict(name=step.name, item=row["name"], unit=row.get("unit"), pos=row["pos"],
                requested_pos=requested)
    if requested != row["pos"]:
        fact["difference"] = f"要求放在{requested}，实际{row['pos']}，建筑按网格对齐"
    proto = prototypes()["entities"].get(row["name"], {})
    if proto.get("type") != "mining-drill":
        return fact

    x, y = row["pos"]
    radius = proto["resource_searching_radius"]
    fact["covered_resources"] = {}
    for resource in wm.view.get("resources", ()):
        tiles = resource["tiles"]
        # Resource coordinates denote tile corners, the search uses tile centres.
        amount = sum(n for tx, ty, n in tiles if abs(tx + .5 - x) <= radius and abs(ty + .5 - y) <= radius)
        if amount:
            fact["covered_resources"][resource["name"]] = amount
        if resource.get("count", 0) > len(tiles):
            fact["resource_list_truncated"] = True

    dx, dy = proto["vector_to_place_result"]
    if dx or dy:  # Fluid drills have no item drop.
        for _ in range(row["dir"] // 4):
            dx, dy = -dy, dx
        tile = math.floor(x + dx), math.floor(y + dy)
        fact.update(drop_tile=list(tile), drop_at=_drop_at(wm, tile))
    return fact


def manual_count(state, check, moves=()):
    machine, item = check["name"], check["item"]
    previous = state.get("manual", {}).get(machine, {}).get(item, 0)
    return previous + sum(m["count"] for m in moves if m["name"] == "insert"
                          and m.get("machine") == machine and m["item"] == item)


def manual_violation(state, moves=()):
    for check in state.get("checks", ()):
        if check["kind"] == "max_manual_insert":
            count = manual_count(state, check, moves)
            if count > check["count"]:
                return f"任务失败，向 {check['name']} 手动投入 {check['item']} 共 {count}，超过上限 {check['count']}"


def _transfer_difference(wm, step, count):
    item = step.args["item"]
    requested = step.args["count"]
    verb = {"insert": "投", "fuel": "加燃料", "take": "取"}[step.name]
    row = wm.find(step.args["entity"])
    reason = "可见数据无法确定原因"
    if step.name == "take":
        if not row:
            reason = "已看不到来源设施，余量未知"
        elif "output" in row or "items" in row:
            left = max(contents(row, "output")[item], contents(row)[item])
            reason = f"来源可见余量 {left}，原因未确认" if left else "来源可见库存已空"
        if count > requested:
            reason = "游戏实际转移超过请求，具体原因未知"
    elif not wm.stock[item]:
        reason = "背包中该物品已用完"
    if count == requested:
        reason = f"回执数量相符，但背包从 {step.expect['before']} 到 {wm.stock[item]}，变化不符"
    return f"要求{verb} {item} × {requested}，实{verb} {count}，{reason}"


def _record_action(wm, state, step, *, mismatch=False):
    """Keep the receipt count even when subsequent actions change the same stack."""
    state.pop("executed", None)
    if step.name in ("insert", "fuel", "take") and step.expect["kind"] == "stock":
        item, unit = step.args["item"], step.args["entity"]
        count = state.pop("moved", None)
        if count is None:
            delta = wm.stock[item] - step.expect["before"]
            count = max(0, delta if step.name == "take" else -delta)
        move = dict(name=step.name, machine=step.expect.get("machine"), unit=unit,
                    item=item, count=count)
        fact = dict(move, requested_count=step.args["count"], inventory=wm.stock[item])
        if count != step.args["count"] or mismatch:
            fact["difference"] = _transfer_difference(wm, step, count)
        if count and step.name != "fuel":
            if step.name == "take":
                # Only withdrawals from existing output can count towards production.
                move["output_count"] = min(count, step.expect.get("output_before", 0))
            state.setdefault("transfers", []).append(move)
    else:
        fact = _action_fact(wm, step)
    if fact:
        if mismatch and "difference" not in fact:
            if fact["name"] == "walk_to":
                distance = math.dist(fact["pos"], fact["requested_pos"])
                fact["difference"] = (f"要求走到{fact['requested_pos']}，实际{fact['pos']}，"
                                      f"相距{distance:.2f}，容差{step.expect['tol']}，停步原因未知")
            elif fact["name"] == "collect":
                fact["difference"] = f"要求拾取{fact['item']}至少1，背包变化{fact['delta']}，原因未知"
            elif fact["name"] == "mine":
                fact["difference"] = f"要求拆除#{fact['unit']}，回读仍存在={fact['present']}，原因未知"
            else:
                fact["difference"] = f"要求{step.expect}，实际{fact}，未能核实原因"
        state.setdefault("facts", []).append(fact)
    if state.get("transfers"):
        from faiBrain.agent import manual_violation
        return manual_violation(wm.mem.get("brain_task", {}), state["transfers"])


def _action(spec):
    if (not isinstance(spec, dict) or set(spec) - {"name", "args", "expect", "channel"}
            or not isinstance(spec.get("name"), str) or not spec["name"]
            or not isinstance(spec.get("args"), dict) or not isinstance(spec.get("expect"), dict)
            or not spec["expect"].get("kind") or spec.get("channel", "do") not in ("do", "act")
            or {"pack_gate", "steel_gate"} & spec["expect"].keys()):
        raise ValueError("每个动作需提供 name、args 和带 kind 的 expect，只能使用普通玩家动作")
    step = Step(**spec, project="brain")
    if step.name == "craft":
        exp = step.expect
        if (exp.get("kind") not in ("craft", "stock") or not exp.get("item")
                or type(exp.get("before")) is not int
                or type(exp.get("amount", exp.get("delta"))) is not int
                or exp.get("amount", exp.get("delta")) <= 0):
            raise ValueError("制作动作需指定产物、制作前库存及预期新增数量")
    return step


def _check_craft(wm, step):
    recipe, count = step.args.get("recipe"), step.args.get("count")
    if recipe not in prototypes()["recipes"] or type(count) is not int or count <= 0:
        raise ValueError("制作需指定已知配方和正整数次数")
    product = craft(wm, recipe, count, "brain", "").expect
    item = product["item"]
    bill = hand_bill({item: wm.stock[item] + product["amount"]}, wm.stock, wm.done)
    if bill.locked:
        raise ValueError(f"配方尚未解锁，{recipe}")
    if bill.missing:
        raise ValueError("制作材料不足，缺 " + _counts(bill.missing))


def _validate(tool, params):
    if tool == "get_items":
        items = params.get("items")
        if (set(params) - {"items", "allow_craft", "allow_gather"}
                or not isinstance(items, dict) or not items
                or any(k not in prototypes()["items"] or type(n) is not int or n <= 0
                       for k, n in items.items())
                or any(type(params.get(k, True)) is not bool for k in ("allow_craft", "allow_gather"))):
            raise ValueError("items 需指定已知物品和正整数目标库存，制作和采集开关需为布尔值")
        params.setdefault("allow_craft", True)
        params.setdefault("allow_gather", True)
    elif tool == "actions":
        steps = params.get("steps")
        if set(params) != {"steps"} or not isinstance(steps, list) or not 1 <= len(steps) <= 12:
            raise ValueError("steps 需包含 1 到 12 个带预期的动作")
        for spec in steps:
            _action(spec)
    elif tool == "query":
        opening.validate(tool, params)
        for request in params["requests"]:
            if request["tool"] not in ("look", "know"):
                raise ValueError("只能合并 look 和 know")
            opening.validate(request["tool"], {k: v for k, v in request.items() if k != "tool"})
    elif tool in opening.CAPABILITIES:
        opening.validate(tool, params)
    else:
        raise ValueError(f"没有工具 {tool}，请核对工具定义")


def get_items(wm, item, target, *, allow_craft, allow_gather):
    """Ask the existing skills for one step toward the requested inventory."""
    needed = target - wm.stock[item]
    if allow_gather:
        step = acquire(wm, item, needed, "brain")
    else:
        step = fetch(wm, item, "brain", needed)
    if step is not None and (allow_craft or step.name != "craft"):
        return step
    if allow_craft:
        bill = hand_bill({item: target}, wm.stock, wm.done)
        if bill.locked:
            locks = {k: indexes()[1].get(k, []) for k in sorted(bill.locked)}
            raise ValueError(f"配方未解锁，所需科技 {locks}，请用 know 查前置或触发条件")
        if item in bill.crafts and not bill.missing and not bill.locked:
            return craft(wm, item, min(bill.crafts[item], wm.cfg["executor"]["max_craft"]),
                         "brain", f"制作 {item}")
        if item in bill.crafts and bill.missing:
            raise ValueError("制作材料不足，缺 " + _counts(bill.missing))
    return None


def _counts(items):
    return "、".join(f"{k} × {v}" for k, v in items.items())[:160]


def _explain(wm, step=None):
    if step:
        failure = (wm.mem.get("brain_intent", {}).get("resume_failure")
                   or wm.mem["failures"].get(step.key, {}))
        if failure.get("failure") == "unreachable":
            return f"无法走到 {step.args}，请检查地形和通行路线"
        if failure.get("error"):
            return f"{step.name} 未达到预期，{failure['error']}"
    for key in ("shortage", "blocker"):
        if wm.mem.get(key):
            return str(wm.mem[key])
    return f"{step.name} 后游戏回读未达到预期" if step else "当前可见范围和允许的获取方式无法补齐库存"


def _failure_notice(mem, cause):
    # The action arguments, coordinates, unit numbers and counts can change
    # between attempts. Keep the original detail in the message itself.
    reason = cause.split(" 未达到预期，", 1)[-1]
    reason = re.sub(r"\{[^{}]*\}|-?\d+(?:\.\d+)?", "#", reason)
    last = mem.get("brain_last_failure", {})
    count = last["count"] + 1 if last.get("reason") == reason else 1
    mem["brain_last_failure"] = dict(reason=reason, count=count)
    notice = f"，该原因已连续出现 {count} 次" if count > 1 else ""
    return cause[:240 - len(notice)] + notice


class IntentRunner:
    """call(tool, **params) starts a call. resume() continues the saved call, if any.

    Executor.log commits the event and wm.mem together. The active record is
    removed in the same commit as the sole result, including after a restart.
    """
    def __init__(self, executor, *, limit_s=900, no_progress_s=90, clock=time.time):
        self.executor = executor
        self.wm = executor.wm
        self.limit_s = limit_s
        self.no_progress_s = no_progress_s
        self.clock = clock
        self.running = False

    async def call(self, tool, **params):
        """Validate before recording a single resumable call."""
        now = self.clock()
        state = dict(id=uuid4().hex, tool=tool, params=params, start=now, progress=now,
                     index=0, metric={}, reflexes=0, deadline=now + self.limit_s,
                     previous_death=self.wm.mem.get("last_death", {}).get("tick"))
        if self.wm.mem.get("brain_intent"):
            return self._finish(state, "failed", "已有意图正在执行，请先恢复或取消它")
        try:
            _validate(tool, params)
            state["key"] = json.dumps([tool, params], sort_keys=True, ensure_ascii=False)
        except (ValueError, TypeError) as exc:
            return self._finish(state, "failed", str(exc))
        failures = self.wm.mem.setdefault("brain_failures", {})
        if failures.get(state["key"], 0) >= 2:
            return self._finish(state, "failed", "同一工具和参数已失败两次，请换参数或换办法")
        self.wm.mem["brain_intent"] = state
        self.executor.log("brain_start", {"id": state["id"], "tool": tool})
        return await self.resume()

    async def resume(self):
        state = self.wm.mem.get("brain_intent")
        if not state or self.running:
            return
        self.running = True
        try:
            async with asyncio.timeout(max(0, state["deadline"] - self.clock())):
                while True:
                    try:
                        return await self._drive(state)
                    except ConnectionError:
                        # The daemon reconnects. Keep any pending action until
                        # the mirror can confirm its effects via recover().
                        state["disconnected"] = True
                        if self.clock() - state["progress"] >= self.no_progress_s:
                            return self._finish(state, "interrupted", "连接尚未恢复，无法确认动作结果")
                        await asyncio.sleep(0.5)
        except (TimeoutError, asyncio.CancelledError) as exc:
            if self.wm.mem.get("pending"):
                try:
                    await self.executor.cancel("意图停止")
                except Exception:
                    # Keep pending for Executor.recover after reconnect.
                    pass
            if isinstance(exc, asyncio.CancelledError):
                return self._finish(state, "interrupted", "调用已取消")
            if state.get("stalled"):
                return self._finish(state, "failed", f"{self.no_progress_s} 秒内目标没有可测进展")
            return self._finish(state, "timeout", "超过本次调用的时间上限")
        except ValueError as exc:
            return self._finish(state, "failed", str(exc))
        except Exception as exc:
            return self._finish(state, "failed", f"{type(exc).__name__}，{exc}")
        finally:
            self.running = False

    def _finish(self, state, status, cause="", **data):
        mem = self.wm.mem
        death = mem.get("last_death", {})
        if mem.get("brain_intent") is state and (death.get("tick") != state.get("previous_death")
                                               or state.get("died_at")):
            if death.get("tick") == state.get("previous_death"):
                death = dict(tick=self.wm.tick, surface=self.wm.surface, pos=state["died_at"],
                             cause=None, corpse_pos=None, lost=None)
            status, cause = "died", f"角色死亡，死因 {death.get('cause') or '未知'}，已终止当前意图"
            data["death"] = death
            # A cancelled skill must never be retried after respawn.
            mem.pop("pending", None)
        if status in ("failed", "timeout") and (state.get("resume") or state.get("disconnected")):
            status = "interrupted"
            cause = "连接中断后未能继续，" + cause
        if state["tool"] == "actions" and state["index"] and state["index"] < len(state["params"]["steps"]):
            # Step numbers refer to the original request. A dispatched step with no
            # receipt is unknown, never silently mark it as skipped or completed.
            n = state["index"]
            pending = state.get("sent") == n
            data.update(completed=list(range(1, n+1)), unconfirmed=[n+1] if pending else [],
                        skipped=list(range(n+1+pending, len(state["params"]["steps"])+1)))
            if status != "died":
                data["stop_reason"] = status if status != "done" else "result_different"
                status = "partial"
                cause = cause or "回读与请求不符，后续动作未执行"
        if status == "died":
            data["pos"] = death["pos"]
        elif status != "done":
            data["pos"] = list(self.wm.pos)
        if status == "interrupted":
            cause = f"最后观测位置 {data['pos']}，{cause}"
        elif status == "done":
            mem.pop("brain_last_failure", None)
        elif cause and status != "died":
            cause = _failure_notice(mem, cause)
        if mem.get("brain_intent") is state:
            del mem["brain_intent"]
            failures = mem["brain_failures"]
            key = state["key"]
            if status == "done":
                failures.pop(key, None)
            elif status in ("failed", "timeout", "partial"):
                failures[key] = failures.get(key, 0) + 1
        result = dict(id=state["id"], tool=state["tool"], status=status,
                      took_s=round(self.clock() - state["start"], 2),
                      reflexes=state["reflexes"], metric=state["metric"], **data)
        if "needs" in state:
            result["needs"] = state["needs"]
        if "site" in state:
            result["site"] = state["site"]
            job = self.wm.registry.projects.get(state["site"])
            if job and status != "done":
                job["status"] = "abandoned"
                result["confirmed_parts"] = len(job.get("confirmed", {}))
        if state.get("samples"):
            result["walking_sample_share"] = round(state["walking"] / state["samples"], 3)
        if cause:
            result["cause"] = cause[:240]
        if state.get("transfers"):
            result["transfers"] = state["transfers"]
        if state.get("manual_events"):
            result["manual_events"] = state["manual_events"]
        if state.get("facts"):
            result["facts"] = state["facts"]
            differences = [f["difference"] for f in state["facts"] if "difference" in f]
            if differences:
                result.update(outcome="已执行，结果不同", difference="。".join(differences))
        if state["tool"] in opening.CAPABILITIES and tokens(result) > 600:
            # Keep transfers inline for the factual task counters.
            detail_fields = {k: result.pop(k) for k in ("facts", "changed", "needs") if k in result}
            result["changed"] = bounded(self.wm, state, detail_fields, summary=True)
        self.executor.log("brain_result", result)
        return result

    def _progress(self, state, name, value, target):
        metric = state["metric"].setdefault(name, [value, value])
        metric[1] = value
        best = state.setdefault("best", {})
        if min(value, target) > best.setdefault(name, min(value, target)):
            state["progress"] = self.clock()
            best[name] = min(value, target)

    def _action_ready(self, state, step):
        """Recheck the same expectation after recovery, even for a successful receipt."""
        wm = self.wm
        if step.name == "craft":
            item = step.expect["item"]
            amount = step.expect.get("amount", step.expect.get("delta"))
            if wm.stock[item] >= step.expect["before"] + amount:
                return True
            if wm.queued[item]:
                return False
            _check_craft(wm, step)
        elif state.get("sent") == state["index"]:
            return observed(wm, step)
        return satisfied(wm, step)

    async def _execute(self, step):
        """The daemon can wait for respawn before responding to a dead character."""
        signal = getattr(self.wm, "death_event", None)
        if signal is None:
            return await self.executor.execute(step)
        signal.clear()
        action = asyncio.create_task(self.executor.execute(step))
        death = asyncio.create_task(signal.wait())
        try:
            while not action.done() and not death.done():
                state = self.wm.mem.get("brain_intent")
                if state and self.wm.fresh("self"):
                    state["samples"] = state.get("samples", 0) + 1
                    state["walking"] = state.get("walking", 0) + int(bool(self.wm.me.get("walking")))
                await asyncio.wait((action, death), timeout=.25, return_when=asyncio.FIRST_COMPLETED)
            return action.result() if action.done() else False
        finally:
            for task in (action, death):
                task.cancel()
            await asyncio.gather(action, death, return_exceptions=True)

    def _read(self, tool, params, state):
        wm = self.wm
        if tool == "look":
            return dict(changed=bounded(wm, state, detail(wm, **params)))
        if "items" in params:
            return dict(changed=bounded(wm, state, know(**params, stock=wm.stock)))
        task = wm.mem.get("brain_task", {})
        cached = task.get("references", {}).get(notebook.lookup_key(params))
        if cached:
            notebook.remember(task, params, None)
            return dict(cached=True, message="已在资料中", changed=bounded(wm, state, dict(content=cached)))
        data = know(**params)
        notebook.remember(task, params, data)
        return dict(changed=bounded(wm, state, data))

    async def _drive(self, state):
        wm, executor = self.wm, self.executor
        params = state["params"]
        while True:
            await executor.perception.refresh()
            if wm.mem.get("last_death", {}).get("tick") != state.get("previous_death"):
                return self._finish(state, "died")
            if self.clock() >= state["deadline"]:
                return self._finish(state, "timeout", "超过本次调用的时间上限")
            if wm.mode == "blind" or not wm.fresh("self", "inv", "view"):
                await asyncio.sleep(0.25)
                continue
            if "craft_before" in state:
                event = state["manual_events"][state["craft_index"]]
                product = event["product"]
                event["tick"] = wm.tick
                event["crafted"] = max(0, min(event["expected"], wm.stock[product] - state["craft_before"]))
                if not wm.queued[product]:
                    state.pop("craft_before")
                    state.pop("craft_index")
            pending = wm.mem.get("pending")
            if pending:
                state["disconnected"] = True
                previous = Step(**pending["step"])
                try:
                    await executor.recover()
                except RuntimeError as exc:
                    if previous.project != "brain":
                        raise
                    return self._finish(state, "interrupted", str(exc))
                if wm.mem.get("pending"):
                    await asyncio.sleep(0.25)
                continue
            state.pop("disconnected", None)
            tool = state["tool"]
            if tool == "query":
                results = []
                for request in params["requests"]:
                    name = request["tool"]
                    args = {k: v for k, v in request.items() if k != "tool"}
                    try:
                        result = self._read(name, args, dict(id=uuid4().hex))
                        results.append(dict(tool=name, status="done", **result))
                    except ValueError as exc:
                        results.append(dict(tool=name, status="failed", cause=str(exc)[:240]))
                count = sum(r["status"] == "done" for r in results)
                status = "done" if count == len(results) else "partial" if count else "failed"
                return self._finish(state, status, changed=results, cached=all(r.get("cached") for r in results))
            if tool in opening.CAPABILITIES and opening.CAPABILITIES[tool].read_only:
                return self._finish(state, "done", **self._read(tool, params, state))
            reflex = emergency(wm)
            if reflex:
                state["reflexes"] += 1
                await self._execute(reflex)
                continue  # Always observe again before resuming.
            if not wm.alive or wm.mem.get("paused"):
                await asyncio.sleep(0.25)
                continue

            waiting = False
            changed = {}
            if tool == "research":
                if not wm.fresh("research"):
                    await asyncio.sleep(.25)
                    continue
                step = opening.queue_step(wm, params)
                if step is None:
                    return self._finish(state, "done", changed=dict(current=wm.research.get("current"),
                                        queue=wm.research.get("queue", []), progress=wm.research.get("progress")))
            elif tool in ("build_mine", "build_power", "build_line", "connect"):
                step, changed = opening.construction(wm, state)
                job = wm.registry.projects[state["site"]]
                self._progress(state, "installed", len(job.get("confirmed", {})), len(job["parts"]))
                if changed is None:
                    waiting = step is None
                elif not state.get("steps"):
                    return self._finish(state, "done", changed=changed)
            elif tool == "service" and "steps" not in state:
                state["steps"] = opening.service_steps(wm, params["site"], params["do"],
                                                       params.get("item"), params.get("count"))

            if tool == "actions" or ("steps" in state and changed is not None):
                steps = params["steps"] if tool == "actions" else state["steps"]
                self._progress(state, "steps", state["index"], len(steps))
                if state["index"] == len(steps):
                    if changed:
                        return self._finish(state, "done", changed=changed)
                    return self._finish(state, "done")
                step = _action(steps[state["index"]])
                # A prior transfer in this batch may have changed the same stack.
                # Persist the baseline with the dispatch, never recalculate on recovery.
                if (step.name in ("insert", "fuel", "take", "pickup") and step.expect["kind"] == "stock"
                        and step.expect.get("before") is None):
                    step.expect["before"] = wm.stock[step.expect["item"]]
                    row = wm.find(step.args["entity"]) or {}
                    step.expect["machine"] = row.get("name")
                    if step.name == "take":
                        step.expect["output_before"] = contents(row, "output")[step.expect["item"]]
                if self._action_ready(state, step):
                    state.pop("resume", None)
                    violation = _record_action(wm, state, step)
                    state["index"] += 1
                    if violation:
                        return self._finish(state, "failed", violation)
                    continue
                waiting = step.name == "craft" and bool(wm.queued[step.expect["item"]])
            elif tool == "get_items":
                stock = wm.stock
                for item, target in params["items"].items():
                    self._progress(state, item, stock[item], target)
                missing = {k: n - stock[k] for k, n in params["items"].items() if stock[k] < n}
                if not missing:
                    return self._finish(state, "done")
                item = next(iter(missing))
                waiting = bool(wm.queued[item])
                if not waiting:
                    step = get_items(wm, item, params["items"][item],
                                     allow_craft=params["allow_craft"], allow_gather=params["allow_gather"])
                    if inspect.isawaitable(step):
                        step = await step
                    if step is None:
                        return self._finish(state, "failed", f"还缺 {_counts(missing)}，{_explain(wm)}")

            if waiting:
                state["progress"] = self.clock()
                await asyncio.sleep(0.25)
                continue
            if state.get("resume") == "unconfirmed":
                return self._finish(state, "interrupted", "续做时再次中断，未能确认动作完成")
            remaining = self.no_progress_s - (self.clock() - state["progress"])
            if remaining <= 0:
                state["stalled"] = True
                raise TimeoutError
            state["sent"] = state["index"]
            if state.get("resume") == "retry":
                state["resume"] = "sent"
            timer = asyncio.timeout(remaining)
            try:
                async with timer:
                    manual = step.name in ("insert", "fuel", "craft")
                    if manual:
                        started = wm.tick
                        if step.name != "craft":
                            before = wm.stock[step.args["item"]]
                    ok = await self._execute(step)
                    if manual and (ok or state.get("executed") == step.name):
                        count = (step.args["count"] if step.name == "craft" else
                                 state.get("moved", max(0, before - wm.stock[step.args["item"]])))
                        if count:
                            event = dict(name=step.name, item=step.args.get("item") or step.args.get("recipe"),
                                         count=count, start_tick=started, tick=wm.tick, unit=step.args.get("entity"))
                            if step.name == "craft":
                                state["craft_index"] = len(state.get("manual_events", ()))
                                state["craft_before"] = step.expect["before"]
                                event.update(product=step.expect["item"], crafted=0,
                                             expected=step.expect.get("amount", step.expect.get("delta")))
                            state.setdefault("manual_events", []).append(event)
            except TimeoutError:
                state["stalled"] = timer.expired()
                raise
            if state.get("died_at") or wm.mem.get("last_death", {}).get("tick") != state.get("previous_death"):
                return self._finish(state, "died")
            if executor.interrupted or wm.mem.get("pending"):
                if wm.mem.get("pending"):
                    state["disconnected"] = True
                continue
            if not ok:
                if state.get("executed") == step.name:
                    violation = _record_action(wm, state, step, mismatch=True)
                    state["index"] += 1
                    if violation:
                        return self._finish(state, "failed", violation)
                    return self._finish(state, "done", pos=list(wm.pos))
                return self._finish(state, "failed", _explain(wm, step))
            state.pop("resume", None)
