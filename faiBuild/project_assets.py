"""Read original player-supplied blueprints. Preserve wires, modules and platform hub settings."""
from collections import Counter
import functools
import gzip
import hashlib
import json
from pathlib import Path

import corpus
import industry as I

INDEX=Path(__file__).with_name("data")/"project_assets.json"


def _walk(obj, path=(), major=0):
    if "blueprint_book" in obj:
        b=obj["blueprint_book"]
        for i,c in enumerate(b.get("blueprints") or []):
            yield from _walk(c,path+(i,), (b["version"]>>48) if b.get("version") else major)
    if "blueprint" in obj:
        b=obj["blueprint"]
        if ((b["version"]>>48) if b.get("version") else major)>=2:
            yield path,b


def fingerprint(b):
    raw=json.dumps(b,sort_keys=True,ensure_ascii=True,separators=(",",":"))
    return hashlib.sha256(raw.encode("ascii")).hexdigest()


def geometry_key(b):
    ents=b.get("entities",[])
    # Match corpus.walk's keys only. Never rename a 2.x stack inserter on import.
    data=sorted((corpus.RENAME.get(e["name"],e["name"]),e["position"]["x"],e["position"]["y"],e.get("direction",0) or 0) for e in ents)
    return hashlib.sha1(json.dumps(data).encode()).hexdigest()


def quality_exclusions(entities,*,strip=False):
    """2.1 disallows quality in some recipes. A circuit can change the
    recipe of a crusher, including when it was unset at blueprint time."""
    banned=set(I.DATA["quality_excluded"])
    fixed=Counter()
    switchable=Counter()
    count=0
    affected=0
    for e in entities:
        recipe=e.get("recipe")
        blocked=recipe in banned
        dynamic=e["name"]=="crusher"and (e.get("control_behavior")or {}).get("set_recipe")
        if not (blocked or dynamic):continue
        retained=[]
        subtotal=0
        for row in e.get("items",[]):
            if not isinstance(row,dict)or not row.get("id",{}).get("name","").startswith("quality-module"):
                retained.append(row)
                continue
            n=sum(x.get("count",1)for x in row["items"].get("in_inventory",[]))
            if blocked:fixed[recipe]+=n
            else:switchable[recipe or "unset"]+=n
            subtotal+=n
        if subtotal:
            affected+=1
            count+=subtotal
            if strip:
                if retained:e["items"]=retained
                else:e.pop("items",None)
    return dict(machines=affected,modules=count,conflicts=dict(fixed),switchable=dict(switchable))


def analyze(b):
    entities=b['entities']
    counters=Counter(e['name'] for e in entities)
    recipes=Counter(e["recipe"]for e in entities if e.get("recipe"))
    by_grade=Counter((e['name'],e.get('quality','normal')) for e in entities)
    modules=Counter()
    requests=Counter()
    for e in entities:
        for info in e.get("items") or []:
            if not isinstance(info,dict):
                continue
            name=info["id"]["name"]
            q=info['id'].get('quality','normal')
            number=sum(item.get('count',1)for item in info["items"].get("in_inventory",[]))
            if name.startswith(("quality-module","speed-module","efficiency-module","productivity-module")):
                modules[name,q]+=number
            elif number:
                requests[name,q]+=number
    squares=Counter(e["name"] for e in b.get("tiles",[]))
    grades=Counter()
    costs=Counter()
    for (name,q),n in by_grade.items():
        grades[q]+=n
        if name!="space-platform-hub":
            costs[I.BUILD_ITEM.get(name,name),q]+=n
    for (name,q),n in modules.items():
        costs[name,q]+=n
    for item,n in squares.items():
        costs[item,"normal"]+=n
    if "space-platform-hub" in counters:
        costs["space-platform-starter-pack","normal"]+=counters["space-platform-hub"]
    def manifest(counts):
        return [dict(item=n,quality=q,count=c) for (n,q),c in sorted(counts.items()) if c>0]
    hub=next((e for e in entities if e["name"]=="space-platform-hub"),{})
    return dict(quality_exclusions=quality_exclusions(entities),counts=dict(counters),size=len(entities),tiles=dict(squares),
                recipes=dict(recipes),qualities=dict(grades),manifest=manifest(costs),
                modules=manifest(modules),additional_requests=manifest(requests),
                copper_and_signal_wires=len(b.get("wires")or []),
                schedule=bool(hub.get("schedule")or b.get("schedules")))


def rebuild():
    index={}
    for i,(src,code) in enumerate(corpus.sources()):
        try:
            doc=corpus.dec(code)
        except (ValueError,KeyError,TypeError,corpus.zlib.error):
            continue
        for path,b in _walk(doc):
            es=b.get("entities")or []
            names=Counter(e["name"]for e in es)
            kind="platform" if names['space-platform-hub'] else ("rail" if names['rail-ramp'] or names['elevated-straight-rail'] else None)
            if not kind:
                continue
            key=geometry_key(b)
            if key in index:
                continue
            entry=dict(kind=kind,source=i,path=path,sha256=fingerprint(b),**analyze(b))
            index[key]=entry
    INDEX.write_text(json.dumps(index,ensure_ascii=False,sort_keys=True,indent=1),encoding='utf8')
    library.cache_clear()
    return index


@functools.lru_cache(maxsize=1)
def library():
    return json.loads(INDEX.read_text(encoding="utf8"))


def find(key):
    if not isinstance(key,str) or len(key)<8:
        raise ValueError("请给出至少 8 位的蓝图标识")
    keys=[k for k in library() if k.startswith(key)]
    if len(keys)!=1:
        raise ValueError("未找到唯一匹配的项目蓝图。")
    return keys[0],library()[keys[0]]


@functools.lru_cache(maxsize=3)
def _original(key):
    full,row=find(key)
    if row.get("packaged"):
        with gzip.open(INDEX.parent/"templates"/f"{full}.json.gz","rt",encoding="utf8") as stream:
            b=json.load(stream)
    else:
        obj=corpus.dec(next(v for i,(_,v) in enumerate(corpus.sources())if i==row["source"]))
        for i in row["path"]:
            obj=obj["blueprint_book"]["blueprints"][i]
        b=obj["blueprint"]
    if fingerprint(b)!=row["sha256"] or geometry_key(b)!=full:
        raise ValueError("本地原始蓝图与索引不符，请重新生成项目蓝图库。")
    return json.dumps(b,separators=(",",":"))


def original(key):
    return json.loads(_original(key))


if __name__=="__main__":
    print(dict(Counter(x['kind']for x in rebuild().values())))
