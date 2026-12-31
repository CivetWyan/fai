"""Gleba-only production. Decisions use receipts and fresh inventory observations."""
import math

from faiThink.core.registry import contents, position, slot_key
from faiThink.planners.agriculture import CHAMBER, EGG, FOOD, MIX, PACK, cell, mixer, workshop
from faiThink.planners.orchard import FRUITS
from faiThink.skills.base import Step, craft, transfer, walk
from faiThink.skills.build import build_list
from faiThink.skills.frontier import harvest, reachable, samples
from faiThink.skills.orchard import SHELLS, forage
from faiThink.skills.planet_grid import solar


def fresh(wm,item,seconds=0):
    inv = wm.frames["inv"]["main"]
    left = {i:t for i,_,t in inv.get("spoil",[])}
    return sum(n for i,k,n,*_ in inv["slots"] if k==item and left.get(i,-1)>seconds*60)


def remember_shells(wm):
    known = wm.local.setdefault("shells",{})
    for key,pos in list(known.items()):
        if wm.visible(pos):
            del known[key]
    for _,pos in samples(wm,SHELLS):
        known[str(pos)] = pos
    return known


def find_egg(wm,pid):
    seen = remember_shells(wm)
    if seen and not any(wm.visible(pos) for pos in seen.values()):
        return walk(wm,min(seen.values(),key=lambda p:math.dist(p,wm.pos)),"返回观测过的蜕壳",project=pid)
    return harvest(wm,SHELLS,pid,"从蜕壳收集五足虫卵")


def starter(wm,n,pid):
    if wm.queued["nutrients-from-spoilage"]:
        return
    need = n-fresh(wm,FOOD,25)
    if need<=0:
        return
    if step := forage(wm,10*need,pid):
        return step
    return craft(wm,"nutrients-from-spoilage",need,pid,"准备短保质期的启动原料")


def build_chamber(wm,p,*,initial=False):
    pid=p["id"]
    if p["status"] not in ("building","degraded","installed"):
        return True,None
    if not wm.stock[CHAMBER] and not wm.registry.owned.get(slot_key(wm.surface,p["machine"])):
        if wm.queued[CHAMBER]:
            return False,None
        if not wm.stock[EGG]:
            if not initial:
                return False,None
            return False,find_egg(wm,pid)
        if fresh(wm,FOOD,25)<5:
            return False,starter(wm,5,pid)
        return False,craft(wm,CHAMBER,1,pid,"制作句芒星加工设备")
    ready,step=build_list(wm,p)
    if ready:
        p.update(status="commissioning",installed=wm.tick)
    return ready,step


def production(wm):
    if wm.surface!="gleba" or not wm.complete or wm.players or wm.mem.get("shared"):
        return
    remember_shells(wm)
    projects=wm.registry.projects
    # A wild egg may already have used more than half its inventory time.
    # Store the first one as a durable machine before long building jobs.
    if CHAMBER in wm.done and MIX not in wm.done and not wm.stock[CHAMBER]:
        if wm.queued[CHAMBER]:
            return
        if wm.stock[EGG]:
            if fresh(wm,FOOD,25)<5:
                return starter(wm,5,"gleba-opening")
            return craft(wm,CHAMBER,1,"gleba-opening","优先消耗有时限的第一枚卵")
    # A fallen shell can seal the last tile beside a power pole. Mine a
    # reachable one before trying to cross the orchard to the next site.
    if (not wm.stock[EGG] and not wm.stock[CHAMBER] and not wm.queued[CHAMBER]
            and "gleba-mix" not in projects and
            any(math.dist(wm.pos,pos)<3.4 for pos in wm.local["shells"].values())):
        return find_egg(wm,"gleba-opening")
    near=wm.local.get("press_site")
    if near and "solar-press-1" in projects:
        near=projects["solar-press-1"]["pole"]
    if not near:
        target=workshop(wm)
        distances=reachable(wm)
        sites=[(math.dist((x+.5,y+.5),target),d,x+.5,y+.5)
               for (x,y),d in distances.items() if d<=34]
        _,_,x,y=min(sites)
        near=wm.local["press_site"]=[x,y]
    ready,step=solar(wm,near,7,district="press")
    if not ready:
        return step
    source=projects["solar-press-1"]["pole"]
    mix=projects.get("gleba-mix")
    if not mix:
        if not wm.visible(source):
            return walk(wm,source,"复核加工区电源",project="gleba-mix")
        mix=mixer(wm,source)
    return operate(wm,mix,source)


def local_row(wm,p,key):
    row=wm.at(p[key])
    if wm.registry.owns(wm.surface,row):
        return row
    return {}


def debit(wm,p,row,item,count,key=None):
    if not row or not wm.registry.owns(wm.surface,row) or not wm.stock[item] or count<=0:
        return
    action=transfer(wm,"insert",row,item,min(wm.stock[item],count),p["id"],"投放 "+item)
    action.expect.update(planet_feed=True,feed_key=key or item)
    return action


def collect(wm,p,item,n=None):
    if not wm.visible(p["outlet"]):
        return walk(wm,p["outlet"],"核对果园加工出货",project=p["id"])
    box=local_row(wm,p,"outlet")
    amount=contents(box)[item]
    if amount:
        return transfer(wm,"take",box,item,min(n or amount,amount),p["id"],"收取 "+item)


def fruit(wm,item,pid):
    farm=wm.registry.projects["farm-"+item]
    pos=farm["machine"]
    if not wm.visible(pos):
        return walk(wm,pos,"返回果园补货",project=pid)
    tower=local_row(wm,farm,"machine")
    if not tower:
        raise ValueError("需要复核农业塔")
    stock=contents(tower,"output")
    seed=item+"-seed"
    if wm.stock[seed] and contents(tower,"input")[seed]<5:
        return transfer(wm,"insert",tower,seed,min(10,wm.stock[seed]),farm["id"],"用收回的种子补种")
    for product in (item,"spoilage","wood"):
        if stock[product]:
            return transfer(wm,"take",tower,product,stock[product],farm["id"],"收取果园产物")
    return harvest(wm,[FRUITS[item]],pid,"在塔外补采成熟果实")


def set_mode(wm,p,recipe):
    row=local_row(wm,p,"machine")
    if not row:
        return walk(wm,p["machine"],"返回加工设备",project=p["id"])
    p["parts"][0]["recipe"]=recipe
    if row.get("recipe")!=recipe:
        return Step("set_recipe",dict(entity=row["unit"],recipe=recipe),
                    dict(kind="property",field="recipe",value=recipe,pos=p["machine"]),
                    p["id"],"切换启动配方")


def bootstrap_food(wm,p):
    """Use the first chamber for its own starting batch before switching recipes."""
    recipe="nutrients-from-yumako-mash"
    if step:=set_mode(wm,p,recipe):
        return step
    machine=local_row(wm,p,"machine")
    if not machine or machine.get("recipe")!=recipe:
        return
    box=local_row(wm,p,"outlet")
    pid=p["id"]
    if not box:
        return walk(wm,p["outlet"],"查看启动批次",project=pid)
    if fresh(wm,FOOD,55)>=138:
        p["seeded"]=wm.tick
        return
    loose=contents(box)[FOOD]
    total=fresh(wm,FOOD,55)+loose+contents(machine,"output")[FOOD]
    if loose and (total>=138 or (not contents(machine,"fuel")[FOOD] and wm.stock[FOOD]<8)):
        return collect(wm,p,FOOD)
    if total>=138:
        return
    if not contents(machine,"fuel")[FOOD] and machine.get("status")!="working":
        if fresh(wm,FOOD,12)<8:
            return starter(wm,8,pid)
        return debit(wm,p,machine,FOOD,min(10,wm.stock[FOOD]),"initial-fuel")
    if contents(machine,"input")["yumako-mash"]>=4 or machine.get("status")=="working":
        return
    if wm.queued["yumako-processing"]:
        return
    if wm.stock["yumako-mash"]>=80:
        return debit(wm,p,machine,"yumako-mash",wm.stock["yumako-mash"])
    if not wm.stock["yumako"]:
        return fruit(wm,"yumako",pid)
    return craft(wm,"yumako-processing",min(wm.stock["yumako"],20),pid,"就地加工果实")


def egg_supply(wm,p,*,bootstrap=False):
    """Keep a seed in the chamber and use a separate input bin for nutrients."""
    if p.get("seeking") and not wm.stock[EGG]:
        return find_egg(wm,p["id"])
    p.pop("seeking",None)
    machine=local_row(wm,p,"machine")
    box=local_row(wm,p,"outlet")
    feed=local_row(wm,p,"feed")
    pid=p["id"]
    if not machine or not feed or not box:
        return walk(wm,p["machine"],"回到供水区",project=pid)
    if step:=set_mode(wm,p,EGG):
        return step
    inputs=contents(machine,"input")
    available=contents(box)[EGG]
    if available and ((not inputs[EGG] and machine.get("status")!="working") or
                      available>=(5 if bootstrap else 10)):
        return collect(wm,p,EGG)
    empty=not inputs[EGG] and machine.get("status")!="working"
    if empty or (not bootstrap and inputs[EGG]<3 and wm.stock[EGG]>=5):
        if wm.stock[EGG]:
            # The game's split-stack action rounds up. It lets the machine
            # choose the filtered slot and leaves the rest for science.
            n=(wm.stock[EGG]+1)//2
            action=debit(wm,p,machine,EGG,n)
            if action:
                action.expect["split_stack"]=True
            return action
        if contents(machine,"output")[EGG]:
            return
        p["seeking"]=wm.tick
        return find_egg(wm,pid)
    if bootstrap and wm.stock[EGG]+available>=4:
        return
    if contents(feed)[FOOD]+inputs[FOOD]<100 and wm.stock[FOOD]>42:
        return debit(wm,p,feed,FOOD,min(220,wm.stock[FOOD]-22),"feed")


def bootstrap_cells(wm,egg):
    pid=egg["id"]
    if wm.stock[CHAMBER]>=3:
        egg.setdefault("expanded",wm.tick)
        return
    if wm.queued[CHAMBER]:
        return
    # Bring back a seed before committing a fresh batch of ingredients.
    # Do not consume those ingredients while looking for a distant shell.
    if not egg.get("seeded") and not wm.stock[EGG] and not egg.get("switched"):
        return find_egg(wm,pid)
    if not egg.get("seeded"):
        return bootstrap_food(wm,egg)
    egg["switched"]=wm.tick
    if wm.stock[EGG]>=4:
        need=3-wm.stock[CHAMBER]
        if fresh(wm,FOOD,10)<5*need:
            return starter(wm,5*need,pid)
        return craft(wm,CHAMBER,need,pid,"扩建果园加工区并保留下一枚卵")
    if step:=egg_supply(wm,egg,bootstrap=True):
        return step
    machine=local_row(wm,egg,"machine")
    if (machine.get("recipe")==EGG and machine.get("status")!="working"
            and contents(machine,"input")[FOOD]+contents(local_row(wm,egg,"feed"))[FOOD]<30
            and wm.stock[FOOD]<=42):
        egg.pop("seeded",None)


def operate(wm,mix,source):
    ps=wm.registry.projects
    egg=ps.get("gleba-"+EGG)
    if not egg:
        egg=cell(wm,EGG,source)
        egg["parts"][0]["recipe"]="nutrients-from-yumako-mash"
    ready,step=build_chamber(wm,egg,initial=True)
    if not ready:
        return step
    if not egg.get("expanded"):
        return bootstrap_cells(wm,egg)
    ready,step=build_chamber(wm,mix)
    if not ready:
        return step
    food=ps.get("gleba-"+FOOD) or cell(wm,FOOD,source)
    ready,step=build_chamber(wm,food)
    if not ready:
        return step
    wm.local.setdefault("mix_installed",wm.tick)
    return process(wm,mix,food,egg,source)


def stock_fruit(wm,mix,rounds):
    """Complete a trip with one type of fruit, then split it at the presses."""
    pid=mix["id"]
    paid=mix.get("delivered",{})
    for i,f in enumerate(mix["inputs"]):
        item=f["item"]
        key=f"{item}-{i}"
        initial,batch=(225,300) if item=="yumako" else (180,240)
        due=initial+batch*(rounds-1)-paid.get(key,0)
        if due<=0:
            continue
        minimum=min(100,due)
        if wm.stock[item]<minimum:
            for d in mix["parts"]:
                if d.get("recipe")!=item+"-processing":
                    continue
                e=wm.at(position(d))
                seed=item+"-seed"
                n=contents(e or {},"output")[seed]
                if n and wm.registry.owns(wm.surface,e):
                    return False,transfer(wm,"take",e,seed,n,pid,"回收果实加工时产出的种子")
            return False,fruit(wm,item,pid)
        if not wm.visible(f["pos"]):
            return False,walk(wm,f["pos"],"把果实送到加工区",project=pid)
        return False,debit(wm,mix,wm.at(f["pos"]),item,due,key)
    return True,None


def refuel(wm,p,count,*,minimum=5):
    machine=local_row(wm,p,"machine")
    if not machine:
        return walk(wm,p["machine"],"复核生物室燃料",project=p["id"])
    fuel=contents(machine,"fuel")[FOOD]
    if fuel>=minimum:
        return
    if wm.stock[FOOD]<minimum:
        return starter(wm,min(12,count),p["id"])
    return debit(wm,p,machine,FOOD,min(count-fuel,wm.stock[FOOD]),"fuel")


def clear_spoilage(wm,p):
    for d in p["parts"]:
        if not d.get("recipe") and "fruit" not in d and position(d)!=p.get("feed"):
            continue
        row=wm.at(position(d))
        if not wm.registry.owns(wm.surface,row):
            continue
        recipe=d.get("recipe","")
        if recipe in ("jellynut-processing","yumako-processing"):
            # A seed has its own output slot. A full one stops processing
            # even when the arm has already transferred all pulp.
            seed=recipe.split("-")[0]+"-seed"
            n=contents(row,"output")[seed]
            if n>=2 or (n and row.get("status")=="full_output"):
                return transfer(wm,"take",row,seed,n,p["id"],"取回种子，恢复果实加工")
        n=sum(contents(row,k)["spoilage"] for k in ("input","output","items","fuel"))
        if n:
            return transfer(wm,"take",row,"spoilage",n,p["id"],"取出阻塞工位的腐烂物")


def replenish(wm,mix,food):
    """Make only a short working supply. Unprocessed bioflux lasts much longer."""
    box=local_row(wm,food,"outlet")
    if contents(box)[FOOD]>=120 or (wm.stock[FOOD]<25 and contents(box)[FOOD]>=60):
        return collect(wm,food,FOOD)
    maker=local_row(wm,food,"machine")
    if not maker:
        return walk(wm,food["machine"],"检查营养素生产",project=food["id"])
    if contents(maker,"input")[MIX]>=5 or maker.get("status")=="working":
        if maker.get("status")=="no_fuel":
            return refuel(wm,food,8,minimum=1)
        return
    if wm.stock[MIX]<15:
        if step:=collect(wm,mix,MIX):
            return step
    if wm.stock[MIX]<5:
        return
    if step:=refuel(wm,food,10,minimum=2):
        return step
    return debit(wm,food,maker,MIX,min(25,wm.stock[MIX]//5*5))


def feed_science(wm,p):
    """Time small deliveries against the observed game tick, including after a restart."""
    machine=local_row(wm,p,"machine")
    if not machine:
        return walk(wm,p["machine"],"返回农业科研站",project=p["id"])
    box=local_row(wm,p,"outlet")
    if contents(box)[PACK]:
        p.setdefault("produced_tick",wm.view["t"])
        p.setdefault("started",wm.view["t"])
        wm.registry.measure(wm,p,wm.cfg["factory"])
    if wm.stock[EGG]<6 and not contents(machine,"input")[EGG]:
        return
    if step:=refuel(wm,p,30,minimum=4):
        return step
    inputs=contents(machine,"input")
    if inputs[MIX]<12 and wm.stock[MIX]>=15:
        return debit(wm,p,machine,MIX,min(45,wm.stock[MIX]-5))
    paid=p.get("delivered",{}).get(EGG,0)
    previous=p.get("sent_eggs",0)
    if paid>previous:
        at=p.get("last_received",{}).get(EGG,wm.tick)
        p.update(sent_eggs=paid,lot_tick=at,lot=paid-previous)
    if wm.tick-p.get("lot_tick",-100000)<290*p.get("lot",0):
        return
    # Keep at least one for the next cycle. One chamber gives a nominal
    # 1.5 packs per craft, so 9 deliveries per minute leave some margin.
    n=min(9,wm.stock[EGG]-1,inputs[MIX])
    if n>0:
        return debit(wm,p,machine,EGG,n)


def process(wm,mix,food,egg,source):
    ps=wm.registry.projects
    line=ps.get("gleba-"+PACK)
    # Once an orchard run has started, finish it. Otherwise each return
    # trip can be preempted by an idle machine whose fuel has spoiled.
    if mix.get("restocking"):
        ready,step=stock_fruit(wm,mix,mix["restocking"])
        if not ready:
            return step
        mix.update(stocked=wm.tick,rounds=mix.pop("restocking"))
    for p in (egg,food,line,mix if wm.stock[MIX]<130 else None):
        if p and (step:=clear_spoilage(wm,p)):
            return step
    if not mix.get("stocked"):
        ready,step=stock_fruit(wm,mix,1)
        if not ready:
            return step
        mix.update(stocked=wm.tick,rounds=1)
    if line and (step:=egg_supply(wm,egg)):
        return step
    if contents(local_row(wm,food,"outlet"))[FOOD]>=140 and wm.stock[FOOD]<150:
        return collect(wm,food,FOOD)
    if contents(local_row(wm,mix,"outlet"))[MIX]>=40 and wm.stock[MIX]<130:
        return collect(wm,mix,MIX)
    row=local_row(wm,mix,"machine")
    bins=[wm.at(f["pos"]) for f in mix["inputs"]]
    dry=(row and all(bins) and any(not contents(b)[f["item"]]
                                  for b,f in zip(bins,mix["inputs"])))
    if (dry and not contents(local_row(wm,mix,"outlet"))[MIX] and
            wm.stock[MIX]<35 and wm.tick-mix["stocked"]>3000 and
            (contents(row,"input")["yumako-mash"]<15 or contents(row,"input")["jelly"]<12)):
        mix["restocking"]=mix["rounds"]+1
        return
    if wm.stock[FOOD]<100 and wm.stock[MIX]>=5 and (step:=replenish(wm,mix,food)):
        return step
    if ((not row or not dry or (contents(row,"input")["yumako-mash"]>=15 and
            contents(row,"input")["jelly"]>=12)) and wm.stock[MIX]<130 and
            (not line or wm.stock[FOOD]>=60 or not wm.stock[MIX])):
        if step:=refuel(wm,mix,30,minimum=4):
            return step
    if PACK in wm.done:
        if not line:
            line=cell(wm,PACK,source)
        ready,step=build_chamber(wm,line)
        if not ready:
            return step
    if wm.stock[FOOD]<60:
        if step:=replenish(wm,mix,food):
            return step
    if not line:
        if step:=egg_supply(wm,egg):
            return step
    if line:
        if step:=feed_science(wm,line):
            return step
    if wm.stock[FOOD]<150 and wm.stock[MIX]>=20:
        if step:=replenish(wm,mix,food):
            return step
    if contents(local_row(wm,mix,"outlet"))[MIX] and wm.stock[MIX]<30:
        return collect(wm,mix,MIX)
    if wm.stock[MIX]<30:
        if dry and wm.tick-mix["stocked"]>3000:
            mix["restocking"]=mix["rounds"]+1
            return
        return refuel(wm,mix,30)
    if line and not wm.visible(line["outlet"]):
        return walk(wm,line["outlet"],"复核农业科研包产量",project=line["id"])
