"""Translate a frozen faiBuild request into a checked manual build and owned terminals."""
import asyncio
import logging
import math
from collections import Counter

from faiThink.core.registry import contents, position, slot_key
from faiThink.io.faibuild import FaiBuild
from faiThink.planners.power_poles import electrify
from faiThink.planners.site_select import Site, spiral
from faiThink.skills.base import DELTAS, part, transfer, walk
from faiThink.skills.build import build_list
from faiThink.skills.logistics_self import collect, supply

LOG = logging.getLogger(__name__)


def work_area(wm, origin, width, height, hub=None):
    site = Site(wm)
    x, y = map(math.floor, origin)
    # Scan once, then test empty rectangles using a summed-area table.
    ox, oy = wm.view["origin"]
    w, h = wm.view["size"]
    grid = [[0] * (w + 1)]
    for j in range(h):
        row, n = [0], 0
        for i in range(w):
            cell = (ox+i, oy+j)
            if not site.free(cell) or wm.tile(cell, "resource_grid") not in (".", "?"):
                n += 1
            row.append(grid[-1][i+1] + n)
        grid.append(row)
    for dx, dy in spiral(max(w, h)):
        a, b = x+dx-ox-3, y+dy-oy-3
        c, d = a+width+6, b+height+6
        if a < 0 or b < 0 or c > w or d > h:
            continue
        if hub:
            hx, hy = hub["pos"]
            if max(abs(ox+u-hx) for u in (a+3, c-3)) > hub["construction_radius"]-1:
                continue
            if max(abs(oy+v-hy) for v in (b+3, d-3)) > hub["construction_radius"]-1:
                continue
        if grid[d][c] - grid[b][c] - grid[d][a] + grid[b][a] == 0:
            return [ox+a+3, oy+b+3, ox+c-3, oy+d-3]
    return None


def terminals(wm, design, source, goal):
    """Reserve a separate material chest/arm per solid port. Keep the terminal belt directed."""
    arms, additions, inputs, outlet, extra = [], [], [], None, []
    arm = "fast-inserter" if "fast-inserter" in wm.done else "inserter"
    for port in design["ports"]:
        if "belt" not in port or port.get("fluid"):
            raise ValueError("流体接口需要单独接管")
        x, y = port["belt"]
        incoming = port["kind"] == "input"
        if incoming:
            a, b = port["feed_from"]
            dx, dy = a-x, b-y
        else:
            dx, dy = DELTAS[port["flow"]]
        facing = next(k for k, v in DELTAS.items() if v == (-dx, -dy))
        # Inserter direction points at its pickup, opposite to its movement.
        if incoming:
            facing_arm = next(k for k, v in DELTAS.items() if v == (dx, dy))
        else:
            facing_arm = facing
        additions.append(part("transport-belt", x+dx, y+dy, facing if incoming else port["flow"]))
        arms.append(part(arm, x+2*dx, y+2*dy, facing_arm))
        chest = part("wooden-chest", x+3*dx, y+3*dy)
        additions.extend([arms[-1], chest])
        if incoming:
            inputs.append(dict(item=port["item"], pos=position(chest), per_min=port["feed_per_min"]))
            if port["feed_per_min"] > 110 and arm == "fast-inserter":
                extra.append((inputs[-1], x+dx, y+dy, dx, dy))
        elif port["item"] == goal["item"]:
            outlet = position(chest)
    parts = design["place"] + additions
    site = Site(wm)
    if not outlet or not inputs or not site.fits(parts):
        raise ValueError("出入库端口重叠或施工区域被占用")
    # Use both lanes of high-volume inputs such as rail. Side arms place on the far lane.
    for primary, x, y, dx, dy in extra:
        need = min(3, math.ceil(primary["per_min"]/110))
        parallel = [primary]
        for a,b in [(-dy,dx), (dy,-dx)]:
            if len(parallel) >= need:
                break
            face = next(k for k,v in DELTAS.items() if v == (a,b))
            arm2 = part(arm, x+a, y+b, face)
            box = part("wooden-chest", x+2*a, y+2*b)
            if site.fits(parts+[arm2, box]):
                parts.extend([arm2, box])
                arms.append(arm2)
                feed = dict(primary, pos=position(box))
                inputs.append(feed)
                parallel.append(feed)
        per_bin = primary["per_min"]/len(parallel)
        for feed in parallel:
            feed["per_min"] = per_bin
    electrify(wm, parts, arms, source)
    return parts, outlet, inputs


class Tactician:
    def __init__(self, wm, store):
        self.wm, self.store = wm, store
        self.fb = FaiBuild()
        self.rechecks = {}

    def review_site(self, pid, answer):
        wm = self.wm
        site = answer.get("site") or {}
        requests = site.get("rescan") or answer.get("rescan") or []
        label = "红瓶线" if pid == "red" else pid
        for request in requests:
            point = request.get("focus")
            if point and not wm.visible(point) and math.dist(wm.pos, point) > 5:
                return walk(wm, point, f"前往{label}复查未覆盖的工位", tol=4, project=pid)
        reason = answer.get("reason") or "等待工位观测"
        for link in site.get("interfaces", []):
            if link["status"] in ("details", "hidden", "time"):
                item = {"iron-plate":"铁板", "copper-plate":"铜板"}.get(link["item"], link["item"])
                side = "入口" if link["kind"] == "input" else "出口"
                reason = f"{item}{side}连接未确认 {link['at']}"
                break
        # A visible but inconclusive port needs new evidence. Do not submit
        # the same snapshot in a loop or place unchecked terminal equipment.
        wm.mem["waiting"] = f"{label} · {reason}"
        self.rechecks[pid] = (wm.view["t"] + 5*60, wm.mem["waiting"])

    def report(self, pid, answer):
        item = {k: answer[k] for k in ("stage", "reason", "shortage", "locked", "validation", "site")
                if k in answer}
        self.store.commit(self.wm.tick, "foreman", dict(project=pid, **item))
        LOG.info("faiBuild %s %s %s", pid, answer["stage"], answer.get("reason"))

    async def plan_line(self, pid, item, rate, base, source, anchor, size, robot_port):
        """A smaller conditional design may be valid but cannot meet a fixed throughput goal."""
        from faiThink.skills.robots import in_radius
        wm = self.wm
        width, height = size
        choices = [size, (height, width), (width+6, height+6), (height+8, width+6),
                   (max(width, height)+6, max(width, height)+6)]
        problem = "没有已核实的连续空地"
        for w, h in dict.fromkeys(choices):
            hub = wm.at(wm.registry.projects[robot_port]["hub"]) if robot_port else None
            bounds = await asyncio.to_thread(work_area, wm, anchor, w, h, hub)
            if not bounds:
                continue
            goal = dict(kind="line", planet=wm.surface, item=item, per_min=rate, base=base,
                        survey_options=dict(bounds=bounds))
            state = self.fb.state_from_wm(wm)
            answer = await self.fb.next(goal, state)
            self.report(pid, answer)
            if answer["stage"] != "review":
                if answer["stage"] == "blocked" and not answer.get("locked"):
                    problem = str(answer.get("reason"))
                    continue
                raise ValueError(str(answer.get("reason")))
            cp = answer["checkpoint"]
            q = await self.fb.plan(cp["request"])
            if (q.get("schema") != "faibuild.project/1" or not q.get("validation", {}).get("ok")
                    or q["blueprint_sha256"] != cp["blueprint_sha256"]
                    or q["request_sha256"] != cp["request_sha256"] or q["status"] == "blocked"):
                raise ValueError(q.get("error") or "规划指纹不一致")
            if q.get("per_min", 0) + 0.0001 < rate:
                problem = f"工地仅容纳每分钟 {q.get('per_min')} 个 {item}，需要 {rate}"
                continue
            d = q["design"]
            if robot_port:
                hub = wm.at(wm.registry.projects[robot_port]["hub"])
                if not hub or not in_radius(hub, d["place"]):
                    problem = "机器人覆盖不足"
                    continue
            try:
                parts, outlet, inputs = terminals(wm, d, source, goal)
            except ValueError as exc:
                problem = str(exc)
                continue
            p = wm.registry.register(pid, wm.surface, wm.tick, "line", parts, product=item,
                                     outlet=outlet, inputs=inputs, target=rate, ports=d["ports"],
                                     original_count=len(d["place"]), checkpoint=cp, request=goal,
                                     blueprint_sha256=cp["blueprint_sha256"], use_robots=robot_port)
            self.store.commit(wm.tick, "plan", dict(project=pid, request=goal, checkpoint=cp), wm.mem)
            return p
        raise ValueError(problem)

    async def line(self, pid, item, rate, base, source, anchor=None, size=(22, 16), robot_port=None):
        wm = self.wm
        if not wm.complete or not wm.fresh("self", "inv", "view", "research") or "researched" not in wm.research:
            return None
        p = wm.registry.projects.get(pid)
        if not p:
            anchor = anchor or [source[0]-6, source[1]+7]
            p = await self.plan_line(pid, item, rate, base, source, anchor, size, robot_port)
        if p.get("use_robots") and not p.get("robot_done"):
            from faiThink.skills.robots import construct
            ready, action = await construct(wm, p, self.fb)
            if not ready:
                return action
        if p["status"] in ("building", "degraded"):
            costs = Counter(row["item"] for row in p["parts"]
                            if slot_key(wm.surface, position(row)) not in wm.registry.owned)
            ready, step = supply(wm, costs, pid)
            if not ready:
                return step
        if not wm.visible(p["outlet"]):
            return walk(wm, p["outlet"], "检查工地", project=pid)
        if p["status"] in ("building", "degraded", "installed"):
            # A newly placed assembler is temporarily missing its recipe. Complete the
            # previously authorized settings before comparing the design again.
            core = dict(p, parts=p["parts"][:p["original_count"]])
            built, action = build_list(wm, core)
            if action and action.name in ("set_recipe", "rotate"):
                return action
            retry, reason = self.rechecks.get(pid, (0, None))
            if wm.view["t"] < retry:
                wm.mem["waiting"] = reason
                return None
            self.rechecks.pop(pid, None)
            state = self.fb.state_from_wm(wm)
            answer = await self.fb.next(p["request"], state, p["checkpoint"])
            self.report(pid, answer)
            p["checkpoint"] = answer.get("checkpoint", p["checkpoint"])
            p["advice"] = answer["stage"]
            if answer["stage"] == "observe":
                return self.review_site(pid, answer)
            if answer["stage"] not in ("review", "partial", "measure", "diagnose", "connect", "construct", "satisfied"):
                wm.mem["blocker"] = answer.get("reason")
                return None
            if not built:
                return action
            built, action = build_list(wm, p)
            if not built:
                return action
            p["status"] = "commissioning"
        cfg = wm.cfg["factory"]
        for feed in p["inputs"]:
            row = wm.at(feed["pos"])
            if not wm.registry.owns(wm.surface, row):
                return walk(wm, feed["pos"], "复核供料箱", project=pid)
            left = contents(row)[feed["item"]]
            threshold = min(cfg["max_delivery"], max(cfg["feed_min"],
                            math.ceil(feed["per_min"] * cfg["input_low_minutes"])))
            if left < threshold and wm.stock[feed["item"]]:
                amount = min(wm.stock[feed["item"]], cfg["max_delivery"],
                             max(threshold, math.ceil(feed["per_min"] * cfg["input_minutes"]))-left)
                return transfer(wm, "insert", row, feed["item"], amount, pid, "向原料箱供货")
            if left < threshold and feed["item"] in ("transport-belt", "inserter"):
                if not any(contents(src)[feed["item"]] >= min(90, threshold) for src in wm.registry.sources(
                        wm.surface, feed["item"], wm.pos)):
                    if not left:
                        return None
                    continue
            if left < threshold:
                desired = min(cfg["max_delivery"], math.ceil(feed["per_min"] * cfg["input_minutes"]))
                if action := collect(wm, feed["item"], pid, max(desired, cfg["plate_batch"]),
                                     min(cfg["plate_batch"], threshold)):
                    return action
                if not left:
                    return None
        p.setdefault("started", wm.view["t"])
        wm.registry.measure(wm, p, wm.cfg["factory"])
        return None
