"""Bounded, stateless DeepSeek tool requests. Never persist a raw reply or API error."""
import asyncio
import json
import math
import time
import tomllib
from pathlib import Path
from urllib.error import HTTPError

from faiThink.llm.client import Client


class Park(Exception):
    """The runtime must checkpoint and disconnect without another decision."""


class BadFormat(ValueError):
    pass


class TooLong(BadFormat):
    pass


def compact(value):
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"), allow_nan=False)


def tokens(value):
    # Conservative estimate for Chinese text interspersed with JSON and game IDs.
    return math.ceil(len(compact(value).encode()) / 2)


def unpack(reply):
    try:
        choice = reply["choices"][0]
        if choice.get("finish_reason") == "length":
            raise TooLong("回复超长，请缩短内容")
        message = choice["message"]
        calls = message.get("tool_calls") or []
        if not 1 <= len(calls) <= 5:
            raise BadFormat("请调用一个行动或至多四个只读查询，不接受文本声明完成")
        action = None
        queries, reasons, following = [], [], []
        for call in calls:
            fn = call["function"]
            name, args = fn["name"], json.loads(fn["arguments"])
            if not isinstance(name, str) or not isinstance(args, dict):
                raise BadFormat("工具名应为字符串，arguments 应为 JSON 对象")
            compact(args)  # Reject NaN and Infinity.
            if args.get("next") is None or isinstance(args["next"], str) and not args["next"].strip():
                args.pop("next", None)
            if name == "actions" and isinstance(args.get("steps"), list):
                steps = []
                for step in args["steps"]:
                    if isinstance(step, dict) and step.get("name") in ("look", "know"):
                        step["tool"] = step.pop("name")
                        queries.append(step)
                    else:
                        steps.append(step)
                args["steps"] = steps
            if len(calls) == 1 and not queries:
                return name, args
            if name not in ("look", "know", "query"):
                if action or name in ("set_goal", "plan", "note"):
                    raise BadFormat("只可提交一个行动，计划和便签需单独提交")
                action = name, args
                continue
            reasons.append(args.pop("why", ""))
            following.append(args.pop("next", ""))
            if name == "query":
                queries.extend(args["requests"])
            else:
                queries.append(dict(args, tool=name))
        if not 1 <= len(queries) <= 4:
            raise BadFormat("一次只可查询 1..4 项")
        if action:
            name, args = action
            return name, dict(args, after=queries)
        batch = dict(why="；".join(filter(None, reasons)), requests=queries)
        if any(following):
            batch["next"] = "；".join(filter(None, following))
        return "query", batch
    except BadFormat:
        raise
    except (KeyError, AttributeError, TypeError, ValueError, IndexError, RecursionError):
        raise BadFormat("工具调用结构或 JSON 格式错误") from None


class Model:
    def __init__(self, cfg, memory, log, *, transport=None, sleep=asyncio.sleep):
        self.rates = tomllib.loads(Path(__file__).with_name("model.toml").read_text())
        self.client = Client(dict(cfg, max_tokens=self.rates["max_tokens"]), log, memory, transport)
        self.costs = memory.setdefault("brain_costs", [])
        self.sleep = sleep

    def reserve(self, payload, tier):
        if not self.client.enabled:
            raise Park("模型未启用或缺少密钥")
        now = time.time()
        self.costs[:] = [row for row in self.costs if now - row[0] < 86400]
        size = tokens(payload)
        _, uncached, out = self.rates[tier]
        estimated = (size * uncached + payload["max_tokens"] * out) / 1e6
        if sum(row[1] for row in self.costs) + estimated > self.rates["daily_yuan"]:
            raise Park("24 小时费用预算用尽")
        cost = [now, estimated]
        self.costs.append(cost)
        return [now, size, payload["max_tokens"]], cost

    async def notify(self, task, violation, progress):
        """Report a terminal constraint violation once, without offering another action."""
        try:
            await self.request([
                dict(role="system", content="任务已经失败。只回复收到，不再行动。"),
                dict(role="user", content=compact(dict(task=task, violation=violation, progress=progress)))],
                notice=True)
        except (Park, BadFormat):
            self.client.log("brain_notice_failed", dict(cause="任务失败通知未送达"))

    async def request(self, messages, *, tools=None, thinking=False, notice=False):
        tier = "fast"
        cfg = self.client.cfg
        limit = self.rates["thinking_max_tokens"] if thinking else cfg["max_tokens"]
        if notice:
            limit = 16
        payload = dict(model=cfg[tier], messages=messages, max_tokens=limit,
                       thinking={"type": "enabled" if thinking else "disabled"})
        if tools:
            payload["tools"] = tools
        timeout = cfg["timeout_deep_s" if thinking else f"timeout_{tier}_s"]
        for delay in ((0,) if not tools else (0, 2, 5, 15, 30, 60)):
            if delay:
                await self.sleep(delay)
            usage, cost = self.reserve(payload, tier)
            try:
                reply = await asyncio.wait_for(
                    asyncio.to_thread(self.client.transport, payload, timeout), timeout)
            except asyncio.CancelledError:
                self.costs.remove(cost)
                raise
            except json.JSONDecodeError:
                self.costs.remove(cost)
                raise BadFormat("模型响应不是有效的 JSON") from None
            except (OSError, TimeoutError, ValueError) as exc:
                self.costs.remove(cost)
                code = exc.code if isinstance(exc, HTTPError) else type(exc).__name__
                self.client.log("brain_offline", dict(error=code, model=payload["model"]))
                if code in (400, 401, 402, 403, 404) or type(exc) is ValueError:
                    raise Park(f"模型服务拒绝请求 {code}") from None
                continue
            data = reply.get("usage") if isinstance(reply, dict) else None
            hit = 0
            if isinstance(data, dict) and all(type(data.get(k)) is int and data[k] >= 0
                                              for k in ("prompt_tokens", "completion_tokens")):
                usage[1:] = data["prompt_tokens"], data["completion_tokens"]
                cached = data.get("prompt_cache_hit_tokens")
                if type(cached) is int and 0 <= cached <= usage[1]:
                    hit = cached
                cost[1] = sum(n * p for n, p in zip((hit, usage[1]-hit, usage[2]), self.rates[tier])) / 1e6
            self.client.log("brain_usage", dict(model=payload["model"], thinking=payload["thinking"]["type"],
                                                prompt=usage[1], cached=hit, completion=usage[2],
                                                estimated_yuan=round(cost[1], 8)))
            if not notice:
                if tools:
                    return unpack(reply)
                return reply["choices"][0]["message"]["content"]
            return
        raise Park("模型失联，重试用尽")


class FormatRetries:
    """Bound malformed tool replies within a decision."""

    def __init__(self, model):
        self.model = model
        self.errors = 0

    async def fail(self, exc):
        self.errors += 1
        self.model.client.log("bad_format", dict(attempt=self.errors, cause=str(exc)[:240]))
        if self.errors >= 18:
            raise Park("连续三轮各 6 次格式错误，暂停任务")
        if self.errors % 6 == 0:
            await self.model.sleep(60)
