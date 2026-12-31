"""Optional OpenAI-compatible JSON decisions. A response can only reorder allowed option IDs."""
import asyncio
import hashlib
import json
import os
import re
import time
from urllib.error import HTTPError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

from faiThink.core.store import encode
from faiThink.config import ROOT

KINDS = {
    "Q1": ("选择下一批工程", 3), "Q2": ("复盘并选择阶段路线", 1),
    "Q3": ("排列研究顺序", 3), "Q4": ("选择恢复方法", 1),
    "Q5": ("选择风险应对方式", 1), "Q6": ("理解聊天意图", 1),
    "Q7": ("选择要汇报的工作", 1), "Q8": ("选择星球开发顺序和物资", 1),
    "Q10": ("指挥自动游玩。选择本轮一个主任务及至多两个备选任务，执行后依据回读复盘。", 3),
    "Q9": ("选本轮要完成的工单，优先恢复断供、用好随身材料、减少折返。末列为距离", 1),
}

PROMPT_LIMIT = 600
KEY_FILE = ROOT.parent / "DeepseekAPIKEY.txt"


def credential(config):
    """Only explicit model mode reads credentials. The local file is tied to the official endpoint."""
    if not config.get("enabled"):
        return None
    if (config.get("session_key") and
            config["base_url"].rstrip("/") in ("https://api.deepseek.com", "https://api.deepseek.com/v1")):
        return config["session_key"]
    if key := os.environ.get("DEEPSEEK_API_KEY"):
        return key.strip()
    if config["base_url"].rstrip("/") not in ("https://api.deepseek.com", "https://api.deepseek.com/v1"):
        return None
    try:
        with KEY_FILE.open("rb") as f:
            raw = f.read(512)
        tokens = re.findall(rb"sk-[A-Za-z0-9_-]{15,}", raw)
        if len(tokens) == 1:
            return tokens[0].decode("ascii")
    except OSError:
        pass
    return None


def question(kind, context, options):
    """No raw journal, wiki, chat history, or accumulated prose goes into a decision."""
    desc, limit = KINDS[kind]
    system = f'异星工厂。{desc}，选1至{limit}个编号。只回JSON {{"choose":[1],"reason":"一句话理由"}}'
    if kind=="Q10":
        system=('指挥异星工厂到太阳系边缘。保供电，清近巢，主城及各矿闭合外向喷火墙，远矿右行双线分厢。'
                '完成在途任务，遇阻换法，持续科研发射。只照抄候选中双引号内的任务名。主选1个，备选0至2个。'
                '只回JSON {"choose":["原名"],"reason":"短理由"}')
        # Only a typed, current observation is accepted for live play. Reject
        # accidental additions such as a raw error, a dialogue or a short log
        # even if it would fit in the global character budget.
        fields={"阶段","生命","位置","战损","铁板","巢距厂","发射","地点","上轮","在途","上战",
                "掩护塔","主网MW","低电","受威胁设施","有矿无煤铁炉","围墙闭合区","可用墙","随身墙",
                "本次目标","攻击","库存","已停发秒","伤亡","待机秒","地表","供电"}
        if (not isinstance(context,dict) or context.keys()-fields or not 1<=len(options)<=16
                or any(not isinstance(r.get("title"),str) or len(r["title"])>58
                       or any(c in r["title"] for c in '[]"')
                       or not isinstance(r.get("command"),str)
                       or not re.fullmatch(r"[一-龥]{1,9}[2-9]?",r["command"]) for r in options)
                or len({r["command"] for r in options})!=len(options)):
            return None
        def show(v):
            return str(v) if isinstance(v,(int,float,str)) else encode(v)
        facts=" ".join(key+show(v) for key,v in context.items() if v is not None)
        rows="候选 "+" ".join(encode(v["command"])+v["title"] for v in options)
        content=f"{facts}\n{rows}"
        if any(ord(c)<32 for c in facts+rows):
            return None
        if len(system)+len(content)>PROMPT_LIMIT:
            return None
        return [dict(role="system",content=system),dict(role="user",content=content)]
    short = []
    for i, v in enumerate(options, 1):
        if isinstance(v, str):
            short.append([i, v[:50]])
            continue
        value = [i, str(v["name"])[:48]]
        if v.get("title"):
            value.append(str(v["title"])[:18])
        if v.get("distance") is not None:
            value.append(round(v["distance"]))
        if v.get("packs"):
            value.append(sum(v["packs"].values()))
        short.append(value)
    def message():
        return encode(dict(state=context, choices=short))
    content = message()
    if len(system)+len(content) > PROMPT_LIMIT:
        short = [q[:2] for q in short]
        content = message()
    if len(system)+len(content) > PROMPT_LIMIT:
        return None
    return [dict(role="system", content=system), dict(role="user", content=content)]


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


class DecisionError(ValueError):
    """Categorise invalid decisions without recording any raw response text."""


def validate(kind, data, options):
    if not isinstance(data, dict) or set(data) != {"choose", "reason"}:
        raise DecisionError("fields")
    ids = data["choose"]
    if kind=="Q10":
        mapping={opt["command"]:i for i,opt in enumerate(options,1)}
        if not isinstance(ids,list) or any(not isinstance(k,str) for k in ids):
            raise DecisionError("type")
        if len(mapping)!=len(options) or any(k not in mapping for k in ids):
            raise DecisionError("unknown_command")
        ids=[mapping[k] for k in ids]
    if (not isinstance(ids, list) or not 1 <= len(ids) <= KINDS[kind][1]
            or any(type(i) is not int or i < 1 or i > len(options) for i in ids)
            or len(ids) != len(set(ids))):
        raise DecisionError("selection_count_or_duplicates")
    if not isinstance(data["reason"], str) or len(data["reason"]) > 300:
        raise DecisionError("reason")
    return ids


class Budget:
    def __init__(self, config, history):
        self.cfg, self.history = config, history

    def usage(self):
        now = time.time()
        self.history[:] = [r for r in self.history if 0 <= now-r[0] < 3600]
        return sum(r[1] for r in self.history), sum(r[2] for r in self.history)

    def level(self):
        a, b = self.usage()
        return max(a/max(1, self.cfg["budget_input"]), b/max(1, self.cfg["budget_output"]))

    def reserve(self, size):
        a, b = self.usage()
        if a+size > self.cfg["budget_input"] or b+self.cfg["max_tokens"] > self.cfg["budget_output"]:
            return None
        record = [time.time(), size, self.cfg["max_tokens"]]
        self.history.append(record)
        return record


class Client:
    def __init__(self, config, log, memory, transport=None):
        self.cfg, self.log = config, log
        self.budget = Budget(config, memory.setdefault("llm_usage", []))
        self.key = credential(config) if transport is None else None
        self.enabled = config["enabled"] and bool(self.key or transport)
        self.transport = transport or self._post
        self.slots = asyncio.Semaphore(config["max_concurrent"])
        self.cache, self.revisions = {}, {}
        self.cooldown = 0
        self.last_error = {}

    def _post(self, payload, timeout):
        endpoint = self.cfg["base_url"].rstrip("/") + "/chat/completions"
        url = urlsplit(endpoint)
        if url.scheme != "https" or not url.hostname or url.username or url.password:
            raise ValueError("模型 API 需要 HTTPS")
        request = Request(endpoint, data=encode(payload).encode(), headers={
            "Authorization": "Bearer " + self.key, "Content-Type": "application/json"})
        with build_opener(NoRedirect()).open(request, timeout=timeout) as response:
            return json.loads(response.read(1024 * 1024))

    async def decide(self, kind, context, options, version, current):
        """Return zero-based validated choices or the first code-ranked candidate on failure."""
        answer = await self.suggest(kind, context, options, version, current)
        return answer or ([0] if options and kind!="Q10" else [])

    async def suggest(self, kind, context, options, version, current):
        """Use an empty list to distinguish a local fallback from a real vote for option 1."""
        if not options:
            return []
        self.last_error[kind]="cooldown" if self.enabled else "disabled"
        if not self.enabled or time.monotonic() < self.cooldown:
            return []
        self.revisions[kind] = rev = self.revisions.get(kind, 0) + 1
        messages = question(kind, context, options)
        if not messages:
            self.last_error[kind]="size"
            return []
        cache_key = hashlib.sha256(encode([kind, version, messages]).encode()).hexdigest()
        now = time.monotonic()
        self.cache = {k: v for k, v in self.cache.items() if now-v[0] < self.cfg["cache_s"]}
        if kind not in ("Q6", "Q7", "Q10") and cache_key in self.cache:
            return self.cache[cache_key][1] if current() == version else []
        tier = "deep" if kind in ("Q2", "Q4", "Q8") else "fast"
        payload = dict(model=self.cfg[tier], response_format={"type": "json_object"},
                       max_tokens=self.cfg["max_tokens"], stream=False,
                       messages=messages)
        if urlsplit(self.cfg["base_url"]).hostname == "api.deepseek.com":
            payload["thinking"] = {"type": "disabled" if tier == "fast" else "enabled"}
        timeout = self.cfg[f"timeout_{tier}_s"]
        if kind=="Q10":
            payload["max_tokens"]=min(180,payload["max_tokens"])
            timeout=min(timeout,15)
        invalid = 0
        async with self.slots:
            for attempt in range(1 if kind=="Q10" else 3):
                if current() != version or rev != self.revisions[kind]:
                    return []
                record = self.budget.reserve(len(encode(payload).encode()))
                if not record:
                    self.last_error[kind]="budget"
                    return []
                start = time.monotonic()
                audit = dict(question=kind, tier=tier, version=version, options=[
                    o["name"] if isinstance(o, dict) else o for o in options],
                    prompt_chars=sum(len(m["content"]) for m in messages), adopted=False)
                try:
                    result = await asyncio.wait_for(asyncio.to_thread(self.transport, payload, timeout), timeout)
                    usage = result.get("usage") or {}
                    record[1:] = [max(0, int(usage.get("prompt_tokens", record[1]))),
                                  max(0, int(usage.get("completion_tokens", record[2])))]
                    parsed = json.loads(result["choices"][0]["message"]["content"])
                    ids = validate(kind, parsed, options)
                    if current() != version or rev != self.revisions[kind]:
                        audit["error"] = "stale"
                        return []
                    answer = [i-1 for i in ids]
                    if kind=="Q10":
                        audit["commands"]=parsed["choose"]
                    else:
                        self.cache[cache_key] = (time.monotonic(), answer)
                    audit.update(adopted=True, choose=ids, reason=parsed["reason"] if kind != "Q6" else "")
                    return answer
                except HTTPError as exc:
                    audit["error"] = f"http_{exc.code}"
                    if exc.code != 429 and exc.code < 500:
                        self.cooldown = time.monotonic()+60
                        break
                except (OSError, TimeoutError) as exc:
                    audit["error"] = type(exc).__name__
                except (ValueError, KeyError, IndexError, TypeError, AttributeError) as exc:
                    if kind=="Q10":
                        audit["invalid_field"]=(str(exc) if isinstance(exc,DecisionError) else
                                                "json" if isinstance(exc,json.JSONDecodeError) else "response")
                    invalid += 1
                    audit["error"] = "invalid"
                    if invalid >= 2:
                        break
                finally:
                    audit["latency_s"] = round(time.monotonic()-start, 3)
                    audit["tokens"] = record[1:]
                    self.last_error[kind]=audit.get("error")
                    self.log(audit)
                if kind=="Q10":
                    # A failed command decision ends this session. Never
                    # retry in the background while the character plays on.
                    return []
                if attempt < 2:
                    await asyncio.sleep(2**attempt)
        self.cooldown = time.monotonic() + 30
        return []
