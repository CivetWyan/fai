"""Only structured, player-visible facts and completed tool/result pairs cross the API."""
import math

from faiThink.config import prototypes
from faiThink.skills.base import DIRECTIONS, craft, place, transfer
from faiThink.social.ownership import may_salvage
from faiBrain.state import view
from faiBrain.model import BadFormat, compact

RULES = """你是独立玩异星工厂太空时代的玩家，最终目标是飞船到太阳系边缘。本轮只执行给定任务。
自己决定方案、顺序、用量和地点。每轮一个行动，或用 query 合并至多四项只读查询（也可同时调用 look、know）。why 用一句中文说明依据和目的，next 可选。
开局先列计划。已有任务 checks 时用 plan，全部任务条件必须满足且不可更改。没有时用 set_goal 提交计划与可核验的任务条件。受阻可用 plan 修订，why 写明理由。
末尾“已办到”由游戏事实生成，≤t 是最迟确认解锁时间，设施是末次观测，累产的次数为完成周期，? 表示未知。便签和计划可能过时，以事实为准。先读现状和“已查到”，有答案就直接用，需要多项资料时合并查询。
版本以本机 gamedata.json 为准，配方、解锁、前置或触发条件不确定时先用 know 核实，不要依赖旧版本记忆。资源与机器用游戏内部英文 ID。现状随时间刷新，位置都是世界坐标，北为 y 减小。视野外、旧数据和未知字段不能当成当前事实。age_ticks 为观测距今的游戏 tick（60/秒），machines_last_seen 汇总各设备末次观测，资源储量是单次视野合计，不能叠加。
每次行动前检查所需材料、距离、数量与位置。利用工具批量操作。观察实际结果与目标差距，失败先诊断再换办法，不要原样重试。
手工用于起步和救急，长期需要的东西要有不靠人的供应。等待时用 wait 说明在等什么，避免反复空查。工具不会替你决定下一项工作。"""

CONDITIONS = """checks 为非空数组，全部要满足。仅以下格式，name 按各行含义填写。
has_item(name物品,count) 背包、可见自有箱和机器输出槽合计库存。entity_count(name建筑,count) 已建数量。
working(name建筑) 目前工作中。working_recipe(name配方) 目前运行该配方。researched(name科技) 已完成研究。research_started(name科技) 已有实际研究进度或已完成，仅排队不算。
production(name机器,item产物,count,working可选) 本任务中同一台机器产出至少该数量。working=true 时该机器此刻还须工作中。按完工差值或输出槽加已核实取走的成品，取较大值，直送按接收端实测增量。
supplies(name采矿机,item矿物,target接收建筑名) 采矿机工作过，出矿格在接收建筑内，已观测到该物品送达。同一对设备拆移前持续有效。
max_manual_insert(name机器,item物品,count) 整个任务内向该类机器手动投入该物品的总数上限。禁止手投时 count 为 0，超过上限任务立即失败。
hands_off(name机器,item产物,per_min,minutes) 同一供料链放手达标，期间不手搓该物品、不向任何建筑投料或加燃料，供料库存不净减少。违规重新计时。
supplies 的接收方、production 和 hands_off 默认按机器名关联；可用同一 bind 字符串要求同一台，独立条件用不同 bind，unit 可指定设备编号。
其余数量均为正整数。只给必要条件，生产数量用 production，supplies 已包含生产并送达。无法表达的要求保留在计划中。"""

STRING = {"type": "string"}
INT = {"type": "integer", "minimum": 1}
NUM = {"type": "number"}
BOOL = {"type": "boolean"}


def obj(fields, *required):
    return dict(type="object", properties=fields, additionalProperties=False, required=list(required))


def array(schema, limit):
    return dict(type="array", items=schema, minItems=1, maxItems=limit)


def tool(name, description, fields, *required):
    schema = obj(dict(why=STRING, next=STRING, **fields), "why", *required)
    return dict(type="function", function=dict(name=name, description=description, parameters=schema))


CHECK = obj(dict(kind=STRING, name=STRING, count=dict(INT, minimum=0), item=STRING, target=STRING, working=BOOL,
                 per_min=NUM, minutes=NUM, unit=INT, bind=STRING), "kind", "name")
STEP = obj(dict(name=STRING, item=STRING, x=NUM, y=NUM, direction=STRING, entity=INT, count=INT), "name")
POINT = dict(array(NUM, 2), minItems=2)
PLAN_STEP = obj(dict(goal=STRING, checks=array(CHECK, 8), status=STRING), "goal")
LOOK = dict(wait_s=INT, what=STRING, target=dict(anyOf=[INT, POINT, STRING]), ref=STRING)
KNOW = dict(item=STRING, tech=STRING, per_min=NUM, furnaces=INT,
            items=dict(type="object", additionalProperties=INT))
READ = obj(dict(tool=STRING, **LOOK, **KNOW), "tool")
QUERIES = {"look", "know", "query"}
TOOLS = [
    tool("set_goal", CONDITIONS, dict(plan=array(dict(anyOf=[STRING, PLAN_STEP]), 8), checks=array(CHECK, 8)), "checks"),
    tool("plan", "列出或替换完整计划，最多8步。每步 goal，status 待办(默认)、进行中或受阻，可附 checks。"
         "已满足的步骤由游戏观测自动勾选并记 tick。修改须用 why 说明原因，不能改变任务条件。",
         dict(steps=array(PLAN_STEP, 8)), "steps"),
    tool("wait", "until 为 checks 数组，全部成立立即返回，最多等 max_s 秒。production 仍从任务开始计，可指定 unit。",
         dict(until=array(CHECK, 8), max_s=INT), "until", "max_s"),
    tool("query", "一次查询1..4项，按顺序返回，合计一步。每项 tool 为 know 或 look，直接填该工具参数，不带 why/next。"
         "有等待时先统一等最长的 wait_s。", dict(requests=array(READ, 4)), "requests"),
    tool("look", "只读，可等 1..45 秒。what 默认 overview；site 查本方建筑，target 可填 unit、工地编号或中心 [x,y]；area 查地形 target=[x,y]；"
         "resources 查矿格和水，target 可填资源名；enemies 查敌情。把结果中的 ref 原样传入可读下一页。",
         LOOK),
    tool("know", "只读本版游戏数据。item 查物品配方、解锁和每分钟用料，可指定目标产量 per_min；"
         "或 tech 查科技前置、触发条件和解锁内容。items={成品名:目标数量} 查扣背包后的总账，furnaces 指定石炉数(默认1)。", KNOW),
    tool("build_line", "铺设固体产线，inputs 指定外供物品名数组，默认直接原料。near 可指定布局原点 [x,y]。"
         "返回实测速率、进料带 unit、需求和来源、出口。需自备建材和电网。look(site) 可复核。",
         dict(item=STRING, per_min=NUM, inputs=array(STRING, 12), near=POINT), "item", "per_min"),
    tool("connect", "用带直连。from 填矿机、炉、出料带 unit 或产线 site，to 填进料带 unit，"
         "或填目标产线 site 并指定 item。回读到货，未到货会说明。需自备建材及电力。",
         {"from": dict(anyOf=[INT, STRING]), "to": dict(anyOf=[INT, STRING]), "carry": STRING,
          "item": STRING}, "from", "to"),
    tool("build_mine", "在视野内建烧煤矿机，drills 1..6，每台直送一座炉 furnace、箱 chest 或一格带 belt。"
         "near 可给 [x,y]，缺建筑可用背包原料手搓。fuel 可指定每台燃烧设备装煤数，省略不加。",
         dict(ore=STRING, drills=INT, output=STRING, near=POINT, fuel=INT), "ore", "drills", "output"),
    tool("build_power", "在可见水岸建蒸汽机组和电杆，mw 为额定容量，按 0.9 向上取整，每次至多 1.8。"
         "用背包成品或手搓，fuel 可给锅炉装煤数量，省略不加。安装不保证带负载。",
         dict(mw=NUM, fuel=INT), "mw"),
    tool("research", "把 tech 或 queue 中的科技追加到研究队列，返回排队情况，不代表已经产生进度。",
         dict(tech=STRING, queue=array(STRING, 7))),
    tool("service", "site 为当前视野内自有建筑 unit 或至多四个 unit 的数组。do 选 fuel 加燃料、feed 投料、empty 取出，"
         "指定 item 和每台数量 count。repair 用修理包修复损伤，不带 item/count。",
         dict(site=dict(anyOf=[INT, array(INT, 4)]), do=STRING, item=STRING, count=INT), "site", "do"),
    tool("get_items", "items 为物品名到目标背包总数的映射。默认允许手工制作、采集。"
         "不能凭空得到非手搓产物，缺原料会报告缺口。多个目标必须能同时满足。",
         dict(items=dict(type="object", additionalProperties=INT), allow_craft=BOOL, allow_gather=BOOL), "items"),
    tool("actions", """steps 顺序执行，每步是扁平对象，name 为动作名，下列括号中为其余字段，不要嵌套 args。
walk_to(x,y) 走到附近。place(item,x,y,direction可选) 放置，中心坐标偶数边长用整数、奇数用半整数；
方向 north/east/south/west，采矿机按朝向输出到紧邻的下一格。人物和障碍物会挡建造，须在触及距离内。
fuel(entity,item,count) 加燃料，insert(entity,item,count) 放材料，take(entity,item,count) 取物。
entity 填视野中建筑的 unit 数字。facts 返回步行终点、放置后的 unit，采矿机还返回可见矿量和出矿格（整格坐标）及占用。可连续向不同目标转移同种物品。
craft(item,count) 按配方名手工制作指定次数。mine(entity) 拆回自有建筑。collect(x,y) 拾取 ground_items 中该格地面物品。""", dict(steps=array(STEP, 12)), "steps"),
    tool("note", "新增便签 text 限300字，最多5条。可附关联科技 techs 和设施编号 units，变化时提醒。"
         "或只传 delete 删除一条便签编号。", dict(text=STRING, techs=array(STRING, 8), units=array(INT, 8), delete=INT)),
]


def require_conclusion(tool):
    fn = tool["function"]
    schema = fn["parameters"]
    conclusion = dict(STRING, description="一句话说明查到了什么、说明什么")
    params = dict(schema, properties=dict(conclusion=conclusion, **schema["properties"]),
                  required=["conclusion", *schema["required"]])
    return dict(tool, function=dict(fn, parameters=params))


def validate(value, schema, path="参数"):
    if "anyOf" in schema:
        for choice in schema["anyOf"]:
            try:
                return validate(value, choice, path)
            except BadFormat:
                pass
        raise BadFormat(f"{path} 类型或长度不符合工具定义")
    kind = schema["type"]
    if kind == "object":
        if not isinstance(value, dict) or not value:
            raise BadFormat(f"{path} 需要非空对象")
        for key in schema.get("required", ()):
            if key not in value:
                raise BadFormat(f"{path} 缺 {key}")
        for key, part in value.items():
            field = schema.get("properties", {}).get(key, schema["additionalProperties"])
            if not field:
                raise BadFormat(f"{path} 未知字段 {key[:32]}")
            validate(part, field, f"{path}.{key}")
    elif kind == "array":
        if not isinstance(value, list) or not schema["minItems"] <= len(value) <= schema["maxItems"]:
            raise BadFormat(f"{path} 需 1..{schema['maxItems']} 项")
        for part in value:
            validate(part, schema["items"], path)
    elif not {"string": isinstance(value, str) and value.strip() and len(value) <= 300,
              "boolean": type(value) is bool,
              "number": type(value) in (int, float) and abs(value) < 1_000_000,
              "integer": type(value) is int and schema.get("minimum", 1) <= value <= 2**32-1}[kind]:
        raise BadFormat(f"{path} 需要有效的 {kind}，字符串限 300 字，整数须为正")


def actions(wm, steps):
    """Derive expectations from allowed actions, never execute a model-supplied channel."""
    result = []
    for row in steps:
        name = row["name"]
        item, count = row.get("item"), row.get("count")
        if name == "collect":
            pos = [row["x"], row["y"]]
            candidates = [e for e in wm.view.get("entities", ()) if e.get("type") == "item-entity"
                          and e.get("item") and list(map(math.floor, e["pos"])) == list(map(math.floor, pos))]
            if not candidates:
                raise BadFormat("该格未看到地面物品，请核对 ground_items 的坐标")
            target = min(candidates, key=lambda e: math.dist(e["pos"], pos))
            result.append(dict(name="pickup", args=dict(entity=dict(name=target["name"], pos=target["pos"])),
                               expect=dict(kind="stock", item=target["item"]["name"], delta=1,
                                           pos=target["pos"], before=None)))
            continue
        if name in ("walk_to", "place"):
            x, y = row["x"], row["y"]
            if name == "walk_to":
                result.append(dict(name=name, args=dict(x=x, y=y, tol=1, timeout=45),
                                   expect=dict(kind="near", pos=[x, y], tol=1.5)))
                continue
            if not prototypes()["items"].get(item, {}).get("place_result"):
                raise BadFormat("place 需要可放置的 item")
            direction = row.get("direction", "north")
            if direction not in DIRECTIONS:
                raise BadFormat("方向需为 north/east/south/west")
            step = place(dict(item=item, x=x, y=y, direction=direction), "brain", "")
        elif name == "craft":
            if item not in prototypes()["recipes"] or not count:
                raise BadFormat("craft 需要配方名 item 和次数 count")
            step = craft(wm, item, count, "brain", "")
        elif name in ("insert", "fuel", "take", "mine"):
            entity = wm.find(row["entity"])
            if not entity:
                raise BadFormat("视野中找不到该 unit")
            if not wm.registry.owns(wm.surface, entity) and not (name == "take" and may_salvage(wm, entity)):
                raise BadFormat("该建筑未登记为自有，不能执行此操作")
            if name == "mine":
                result.append(dict(name="pickup", args=dict(entity=entity["unit"]),
                                   expect=dict(kind="absent", pos=entity["pos"], name=entity["name"])))
                continue
            if item not in prototypes()["items"] or not count:
                raise BadFormat("转移需有效 item 和正整数 count")
            step = transfer(wm, name, entity, item, count, "brain", "")
            step.expect["before"] = None
        else:
            raise BadFormat(f"未知动作 {name[:32]}，请查 actions 定义")
        result.append(dict(name=step.name, args=step.args, expect=step.expect))
    return result


def messages(state, scene, error, *, brief=False):
    goal = {k: state[k] for k in ("task", "checks") if k in state}
    tail = {k: state[k] for k in ("summary", "death", "plan", "plan_reason", "已办到", "已查到", "note") if k in state}
    tail["notes"] = [{k: v for k, v in n.items() if k != "changes"} for n in state.get("notes", ())]
    history = state["history"]
    if state.get("queries", 0) >= 3:
        tail["本步要求"] = "连续查询三步。先填 conclusion，一句话说明查到了什么、说明什么，再行动或用 wait 等明确条件。"
    if brief:
        history = history[-6:]
        tail.pop("summary", None)
        tail.pop("note", None)
    return [dict(role="system", content=RULES + ("\n" + CONDITIONS if state.get("checks") else "")),
            dict(role="user", content=compact(goal)),
            *(dict(role="user", content=compact(row)) for row in history),
            dict(role="user", content=compact(dict(scene, **tail, correction=error)))]
