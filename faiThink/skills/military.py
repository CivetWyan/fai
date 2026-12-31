"""Personal kit, ammunition handling and field repairs via ordinary player actions."""
import math

from faiThink.core.registry import contents
from faiThink.plan.economy import hand_bill
from faiThink.skills.base import Step, craft, equipped_count, transfer, walk
from faiThink.skills.logistics_self import fetch

AMMO = "firearm-magazine"
AP = "piercing-rounds-magazine"
URANIUM = "uranium-rounds-magazine"
MAGAZINES = (URANIUM,AP,AMMO)
GUN = "submachine-gun"
PACK = "repair-pack"
TOWER = "gun-turret"


def slots(wm, name):
    return wm.frames["inv"].get(name,{}).get("slots",[])


def reserve(wm, item):
    return wm.stock[item] + equipped_count(wm,item)


def prepare(wm, item, count, pid, reason):
    """One small order, never walk to an empty furnace while an attack is in progress."""
    if wm.queued or wm.stock[item]>=count:
        return
    need = count-wm.stock[item]
    # Stock up at finished ammunition bins before collecting ingredients.
    # One fresh round on the output belt is not worth another cross-base trip.
    post=pid.startswith(("guard-","defense-","ring-"))
    automated=item in MAGAZINES and post and wm.registry.projects.get(
        "bus-pickup-"+item,{}).get("status") in ("installed","running")
    pickup=max(need,wm.cfg["reflex"]["defense_ammo"]) if automated else need
    if step := fetch(wm,item,pid,count=pickup,minimum=min(10,need) if automated else 1):
        return step
    required=need+need%2
    if (item==AP and post and wm.stock[AMMO]<required and
            wm.registry.projects.get("bus-pickup-"+AMMO,{}).get("status") in ("installed","running")):
        # A pistol can absorb the entire visit. Transfer its loaded rounds to
        # the crafting inventory without spending the active SMG's reserve.
        if reserve(wm,AMMO)>wm.stock[AMMO]:
            step=unload(wm,pid,required-wm.stock[AMMO],minimum=wm.cfg["reflex"]["personal_ammo"],
                        item=AMMO,split_only=True)
            if step:
                return step
        if step:=fetch(wm,AMMO,pid,count=max(required,40),minimum=10):
            return step
    bill = hand_bill({item:count},wm.stock,wm.done)
    if bill.locked:
        return
    if not bill.missing:
        return craft(wm,item,min(bill.crafts[item],wm.cfg["executor"]["max_craft"]),pid,reason)
    if item==AMMO and wm.stock["iron-plate"]>=4:
        return craft(wm,item,min(need,20,wm.stock["iron-plate"]//4),pid,reason)
    for material,n in bill.missing.items():
        # A busy automated furnace can lose its single plate to the belt
        # before the character reaches it. Do not chase such output forever.
        minimum=min(10,n) if (pid=="personal-defense" and magazine_count(wm)>=8
                               and wm.mem.get("factory_bus",{}).get("oil_connected")) else 1
        if step := fetch(wm,material,pid,count=max(n,100),minimum=minimum):
            return step


def magazine_count(wm):
    return sum(reserve(wm,k) for k in MAGAZINES)


def ammunition(wm, count, pid, upgrade=False):
    """Collect filled magazines first. Upgrade in batches without counting conversions as new ammo."""
    missing=count-magazine_count(wm)
    if wm.queued:
        return
    for item,tech in ((URANIUM,"uranium-ammo"),(AP,"military-2"),(AMMO,None)):
        if tech and tech not in wm.done:
            continue
        if missing>0:
            pickup=missing
            if (pid=="personal-defense" and item==AP and wm.surface=="nauvis"
                    and wm.registry.projects.get("bus-pickup-"+AP,{}).get("status") in ("installed","running")
                    and wm.frames["inv"]["main"]["free"]>wm.cfg["executor"]["free_slots"]):
                # One trip for the SMG and an emergency tower. Only take
                # surplus from our capped magazine bin, never handcraft it.
                pickup=max(missing,min(100-wm.stock[AP],missing+wm.cfg["reflex"]["defense_ammo"]))
            if step:=fetch(wm,item,pid,count=pickup):
                return step
        if item==AMMO:
            if missing>0:
                return prepare(wm,item,wm.stock[item]+min(20,missing),pid,"制作备用弹匣")
            return
        if missing<=0 and not upgrade:
            return
        # AP yields two per craft. Leave the equipped stack alone and avoid
        # repeatedly fetching a material when another ingredient has no source.
        batch=2 if item==AP else 1
        lower=wm.stock[AMMO] if item==AP else wm.stock[AP]
        qty=min(20,max(missing,lower))
        qty-=qty%batch
        if not qty:
            continue
        ingredient="steel-plate" if item==AP else "uranium-238"
        if wm.stock[ingredient]:
            qty=min(qty,wm.stock[ingredient]*batch)
        target=wm.stock[item]+qty
        bill=hand_bill({item:target},wm.stock,wm.done)
        if bill.locked or any(not wm.registry.sources(wm.surface,k,wm.pos) for k in bill.missing):
            continue
        if step:=prepare(wm,item,target,pid,"升级贫铀弹匣" if item==URANIUM else "补充穿甲弹匣"):
            return step


def select(slot,pid,reason):
    return Step("select_gun",dict(slot=slot),dict(kind="selected"),pid,reason)


def empty_slot(wm):
    used={r[0] for r in slots(wm,"main")}
    return next((i for i in range(1,wm.frames["inv"]["main"]["size"]+1) if i not in used),None)


def stow(wm,section,slot,item,pid):
    if dest:=empty_slot(wm):
        return Step("move_items",dict(src=f"{section}:{slot}",dst=f"main:{dest}"),
                    dict(kind="stock",item=item,before=wm.stock[item],delta=1),pid,"收起 "+item)


def load_slot(wm,slot,options,goal,pid,urgent=False):
    current,n=next(((k,q) for i,k,q,*_ in slots(wm,"ammo") if i==slot),(None,0))
    if urgent and n and current in options:
        return
    for key in options:
        if key==current and n>=goal:
            return
        for section in ("ammo","main"):
            for i,item,qty,*_ in slots(wm,section):
                if item!=key or (section=="ammo" and i==slot):
                    continue
                args=dict(src=f"{section}:{i}",dst=f"ammo:{slot}")
                if current and key!=current:
                    if qty<min(goal,15) or (qty<goal and n>=goal):
                        continue
                    # A full-stack swap is necessary for different ammo types.
                    total=qty
                else:
                    args["count"]=min(qty,(100 if section=="ammo" else goal)-n)
                    total=n+args["count"]
                return Step("move_items",args,dict(kind="loaded",slot=slot,item=key,count=total),
                            pid,"给随身武器装弹 · "+key)
        if key==current and n>=min(15,goal):
            return


def arm(wm, urgent=False, standby=False):
    guns = {i:name for i,name,*_ in slots(wm,"guns")}
    selected = wm.me.get("gun_index",1)
    pid = "reflex" if urgent else "personal-defense"
    slot = next((i for i,name in guns.items() if name==GUN),None)
    if not slot and len(guns)==3 and "military" in wm.done and not urgent:
        spare=next((i for i,name in guns.items() if name=="pistol"),None)
        if spare:
            return stow(wm,"guns",spare,"pistol",pid)
    if not slot and wm.stock[GUN] and len(guns)<3:
        return Step("equip",dict(item=GUN),dict(kind="equipped",slot="guns"),pid,"装备冲锋枪")
    if not slot:
        slot = next((i for i,name in guns.items() if name=="pistol"),None)
    if not slot:
        return
    if (standby or not urgent) and wm.surface=="nauvis" and not wm.local.get("sortie"):
        from faiThink.skills.arsenal import loaded, FLAME
        fire=loaded(wm,FLAME)
        if fire and any(i==slot and n>=15 for i,_,n,*_ in slots(wm,"ammo")):
            if fire!=selected:
                return select(fire,pid,"新地星巡防，喷火枪待命")
            return load_slot(wm,slot,MAGAZINES,wm.cfg["reflex"]["personal_ammo"],pid,urgent)
    if slot!=selected and any(i==slot and n for i,_,n,*_ in slots(wm,"ammo")):
        return select(slot,pid,"切换到已装弹的武器")
    return load_slot(wm,slot,MAGAZINES,wm.cfg["reflex"]["personal_ammo"],pid,urgent)


def field_reload(wm):
    """Keep the SMG ready when higher priority repairs delay the full kit."""
    if (wm.surface!="nauvis" or wm.players or wm.mem.get("shared") or wm.local.get("sortie")
            or not wm.mem.get("factory_bus") or wm.mode!="normal"
            or not wm.fresh("self","inv","world","view")
            or any(e[1]=="unit" and math.dist(wm.pos,e[2:4])<=22 for e in wm.view.get("enemies",()))):
        return
    slot=next((i for i,g,*_ in slots(wm,"guns") if g==GUN),None)
    if not slot or any(i==slot and k in MAGAZINES and n>=8 for i,k,n,*_ in slots(wm,"ammo")):
        return
    # Never switch types in the middle of firing. Even a loaded sidearm can
    # cover the trip back to base while the AP works are offline.
    pid="personal-defense"
    if step:=load_slot(wm,slot,MAGAZINES,10,pid):
        return step
    if wm.queued or wm.frames["inv"]["main"]["free"]<=wm.cfg["executor"]["free_slots"]:
        return
    for key in MAGAZINES:
        if (wm.registry.projects.get("bus-pickup-"+key,{}).get("status") in ("installed","running")
                and any(math.dist(e["pos"],wm.pos)<=24 and contents(e)[key]>=10
                        for e in wm.registry.sources(wm.surface,key,wm.pos))):
            step=fetch(wm,key,pid,count=60,minimum=10)
            if step and step.name=="take" and math.dist(step.expect["pos"],wm.pos)<=24:
                return step
    # Spend only spare plates. Leave enough for a replacement drill or pump.
    count=min(20,(wm.stock["iron-plate"]-50)//4)
    if count>=10:
        return craft(wm,AMMO,count,pid,"给施工队补充随身弹匣")


def issued_plate(wm):
    """Crafting armour into an empty slot can equip it immediately."""
    issued=wm.mem.get("issued_suit")
    if (issued not in ("light-armor","heavy-armor") or wm.mem.get("equipped_by_ai")==issued
            or wm.surface!="nauvis" or wm.players or wm.mem.get("shared") or wm.me.get("remote_view")
            or not wm.fresh("inv","self") or wm.mem.get("goal")!="auto"
            or not any(row[1]==issued for row in slots(wm,"armor"))):
        return
    if (wm.mem.get("corpse") and wm.mem.get("power_suit_order") and wm.mem.get("deaths")
            and wm.mem.get("equipped_by_ai")=="power-armor"):
        wm.mem["lost_power_suit"]=wm.mem["deaths"][-1]
    wm.mem["equipped_by_ai"]=issued


def replacement(wm):
    """Rearm in a safe moment even if taking back the original pack remains unsafe."""
    deaths=wm.mem.get("deaths")
    if (not deaths or wm.surface!="nauvis" or wm.mem.get("goal")!="auto" or wm.players
            or wm.mem.get("shared") or not wm.mem.get("factory_bus") or not wm.alive
            or wm.tick-deaths[-1]<900 or not wm.complete or not wm.fresh("inv","self","view","world")
            or wm.me.get("cursor") or wm.queued or wm.me.get("remote_view") or wm.me.get("driving")
            or wm.mem.get("cargo") or wm.mem.get("expedition") or wm.local.get("sortie")
            or wm.local.get("staging_raid") or wm.frames["inv"].get("opened") or slots(wm,"armor")
            or "military" not in wm.done or recovered_armor(wm)
            or any(e[1]=="unit" and math.dist(wm.pos,e[2:4])<36 for e in wm.view.get("enemies",()))):
        return
    pid="personal-defense"
    if step:=arm(wm):
        if step.name in ("move_items","select_gun","equip"):
            return step
    for suit in ("heavy-armor","light-armor"):
        if wm.stock[suit] and wm.mem.get("issued_suit")==suit:
            return Step("equip_armor",dict(item=suit),dict(kind="equipped",slot="armor"),pid,
                        "穿戴补制的护甲",effects={"equipped_by_ai":suit})
    # Do not preempt a trip for armour ingredients, and reserve one pair
    # of flamethrowers when consuming the steel already in the pack.
    for suit,item,limit in (("heavy-armor","steel-plate",110),("light-armor","iron-plate",80)):
        if wm.stock[item]<limit or wm.stock[suit]:
            continue
        price=hand_bill({suit:1},wm.stock,wm.done)
        if price.missing or price.locked or not price.crafts[suit]:
            continue
        step=craft(wm,suit,1,pid,"取回装备前先用随身材料补制护甲")
        step.effects["issued_suit"]=suit
        if (wm.mem.get("corpse") and wm.mem.get("power_suit_order")
                and wm.mem.get("issued_suit")==wm.mem.get("equipped_by_ai")=="power-armor"):
            step.effects["lost_power_suit"]=deaths[-1]
        return step


def recovered_item(wm):
    deaths=wm.mem.get("deaths")
    if (deaths and wm.mem.get("lost_power_suit")==wm.mem.get("recovered_death")==deaths[-1]
            and wm.mem.get("power_suit_order") and wm.stock["power-armor"]==1
            and wm.mem.get("issued_suit") in ("light-armor","heavy-armor")):
        return "power-armor"
    return wm.mem.get("issued_suit")


def recovered_armor(wm):
    """Only reclaim the same self-issued suit after automatic corpse looting."""
    deaths=wm.mem.get("deaths")
    issued=recovered_item(wm)
    if (not deaths or wm.mem.get("recovered_death")!=deaths[-1] or wm.players or wm.mem.get("shared")
            or wm.surface!="nauvis" or not issued or wm.mem.get("equipped_by_ai")!=wm.mem.get("issued_suit")
            or wm.stock[issued]!=1):
        return False
    old=next((s[1] for s in slots(wm,"armor")),None)
    if issued=="power-armor":
        return bool(wm.mem.get("power_suit_order") and old in (None,"light-armor","heavy-armor","modular-armor"))
    if issued=="modular-armor":
        return bool(wm.mem.get("modular_order") and old in (None,"light-armor","heavy-armor"))
    return issued=="heavy-armor" and old in (None,"light-armor")


def loadout(wm, emergency=False):
    if step:=arm(wm):
        return step
    pid="personal-defense"
    if recovered_armor(wm):
        suit=recovered_item(wm)
        return Step("equip_armor",dict(item=suit),dict(kind="equipped",slot="armor"),
                    pid,"换回已取回的护甲",effects=dict(recovered_death=None,issued_suit=suit,
                                                        equipped_by_ai=suit,lost_power_suit=None))
    if magazine_count(wm)<(8 if emergency else wm.cfg["reflex"]["personal_ammo"]):
        if step:=ammunition(wm,wm.cfg["reflex"]["personal_ammo"],pid):
            return step
    if "military" in wm.done and not reserve(wm,GUN) and len(slots(wm,"guns"))<3:
        if step:=prepare(wm,GUN,1,pid,"制作冲锋枪替换手枪"):
            return step
    suit = next((row[1] for row in slots(wm,"armor")),None)
    if suit in ("light-armor","heavy-armor") and wm.mem.get("issued_suit")==suit:
        wm.mem["equipped_by_ai"]=suit
    if suit and (suit!="light-armor" or wm.mem.get("equipped_by_ai")!=suit):
        return
    stocked=wm.mem.get("factory_bus",{}).get("oil_connected") and all(
        wm.stock[item]+sum(contents(r)[item] for r in wm.registry.sources(wm.surface,item,wm.pos)
                           if 0<=wm.tick-r["last"]<18000)>=amount
        for item,amount in (("steel-plate",50),("copper-plate",100)))
    heavy = ("heavy-armor" in wm.done and (wm.stock["heavy-armor"] or wm.stock["steel-plate"]>=50
             or stocked or (suit and wm.registry.sources(wm.surface,"steel-plate",wm.pos))))
    name = "heavy-armor" if heavy else "light-armor"
    if suit==name:
        return
    if wm.stock[name]:
        return Step("equip_armor",dict(item=name),dict(kind="equipped",slot="armor"),pid,
                    "穿戴重甲" if heavy else "穿戴轻甲",effects={"equipped_by_ai":name})
    if heavy and not suit and wm.stock["copper-plate"]<100 and not wm.stock[name] and not wm.queued:
        if wm.stock["light-armor"]:
            return Step("equip_armor",dict(item="light-armor"),dict(kind="equipped",slot="armor"),
                        pid,"先穿轻甲",effects={"equipped_by_ai":"light-armor"})
        if wm.stock["iron-plate"]>=40 and not stocked:
            name,heavy="light-armor",False
    if step:=prepare(wm,name,1,pid,"制作重甲" if heavy else "制作轻甲"):
        if step.name=="craft":
            step.effects["issued_suit"]=name
        return step


def unload(wm, pid, wanted, minimum=None, item=None, *, split_only=False):
    """Unload sidearms first. Never empty the active SMG to service a turret."""
    # Freshly crafted magazines auto-load the gun slot. Splitting a
    # half-finished stack every second can keep the character in place.
    if minimum is None and any(wm.queued[k] for k in MAGAZINES):
        return
    keep = wm.cfg["reflex"]["personal_ammo"] if minimum is None else minimum
    slot=empty_slot(wm)
    active=next((i for i,g,*_ in slots(wm,"guns") if g==GUN),wm.me.get("gun_index",1))
    for i,key,n,*_ in sorted(slots(wm,"ammo"),key=lambda r:r[0]==active):
        if key not in MAGAZINES or (item and key!=item) or not slot:
            continue
        spare=n-(keep if i==active else 0)
        if spare>0:
            amount=min(spare,wanted)
            return Step("move_items",dict(src=f"ammo:{i}",dst=f"main:{slot}",count=amount),
                        dict(kind="stock",item=key,before=wm.stock[key],delta=amount),
                        pid,"预留随身弹药，分装炮塔弹匣")
    if split_only:
        return
    if item:
        return prepare(wm,item,wm.stock[item]+min(20,wanted),pid,"制作炮塔弹匣")
    return ammunition(wm,keep+wanted,pid)


def rounds(row):
    return sum(contents(row,"ammo").values())


def reload_tower(wm, tower, *, target=None, field=False):
    pid = tower["project"]
    pos = tower["pos"]
    row = wm.at(pos,TOWER)
    target = target or wm.cfg["reflex"]["defense_ammo"]
    if row and (not wm.registry.owns(wm.surface,row) or row.get("summary")):
        return
    if not row and wm.visible(pos):
        return
    # Losing sight of the gun on a shopping trip must not reverse the trip.
    # Its last reading can plan a purchase, never authorize an insertion.
    left=rounds(row or tower)
    if left>=target:
        if not row and math.dist(wm.pos,pos)>7:
            return walk(wm,pos,"巡检炮塔弹量",tol=5,project=pid)
        return
    need=target-left
    # Use the time it takes to craft AP rounds for the return trip.
    # A partially loaded gun accepts only its current ammunition.
    if (pid=="guard-power" and not field and math.dist(wm.pos,pos)>9
            and any(wm.queued[k] for k in (tuple(contents(row or tower,"ammo")) or MAGAZINES))
            and not wm.players and not wm.mem.get("shared") and wm.surface=="nauvis"):
        return walk(wm,pos,"携带在制弹匣返回电站",tol=5,project=pid)
    # An occupied turret slot only accepts more of its current ammo type.
    item=next(iter(contents(row or tower,"ammo")),None)
    # One leftover AP round can occupy the only empty slot while the
    # builder is already making a full stack of ordinary magazines.
    # Keep other work eligible until a usable load arrives.
    if (not item and not field and pid.startswith("guard-") and wm.queued[AMMO]
            and not any(wm.stock[k]>=min(need,10) or reserve(wm,k)>=min(need,10)+10 for k in MAGAZINES)
            and not any(e[1]=="unit" and math.dist(pos,e[2:4])<25 for e in wm.view.get("enemies",()))):
        return
    if not item and pid=="guard-power" and "military-2" in wm.done:
        # Spitters that break through the first line require a stronger load
        # at the next empty station. Do not mix ammo in occupied turret slots.
        threshold = wm.cfg["reflex"]["ammo_min"]
        if wm.stock[AP]>=min(need,10):
            item=AP
        elif reserve(wm,AP)>=threshold+10:
            if wm.queued[AP]:
                return
            if step:=unload(wm,pid,threshold,minimum=10,item=AP):
                return step
    if (not item and not field and pid.startswith("guard-") and wm.mem.get("factory_bus")
            and not any(wm.stock[k]>=min(need,10) for k in MAGAZINES)):
        # A stray AP magazine locks the only slot. Stage a usable load before
        # choosing ammo for a new gun. Never spend a minute upgrading on-site.
        for key in MAGAZINES:
            if reserve(wm,key)>=min(need,10)+10:
                if step:=unload(wm,pid,min(need,20),minimum=10,item=key):
                    return step
        # An empty slot can accept the contents of either finished bin.
        # Use a known AP stack before walking to a furnace to handcraft
        # ammunition. Keep the loaded gun compatible until it is empty.
        if ("military-2" in wm.done and not wm.players and not wm.mem.get("shared") and
                not wm.view.get("enemies") and wm.surface=="nauvis" and
                wm.registry.projects.get("bus-pickup-"+AP,{}).get("status") in ("running","installed")
                and wm.frames["inv"]["main"]["free"]>wm.cfg["executor"]["free_slots"] and
                any(contents(e)[AP]>=20 and wm.tick-e["last"]<10800
                    for e in wm.registry.sources(wm.surface,AP,wm.pos))):
            if step:=fetch(wm,AP,pid,count=100,minimum=20):
                return step
        if step:=prepare(wm,AMMO,min(20,need),pid,"快速补齐首批炮塔弹匣"):
            return step
        if (pid=="guard-power" and wm.stock[AP]<10 and
                (wm.queued[AMMO] or wm.stock["iron-plate"]>=100) and
                not any(u[1]=="unit" and math.dist(u[2:4],pos)<40 for u in wm.view.get("enemies",()))):
            # Two stray AP magazines can lock an empty turret into a
            # minute-long upgrade while ordinary rounds are being made.
            return
    if not item:
        item=next((k for k in MAGAZINES if wm.stock[k]>=min(need,20)),
                  max(MAGAZINES,key=lambda k:wm.stock[k]))
    have=wm.stock[item]
    if not field and left and have<need and math.dist(wm.pos,pos)>9:
        # The SMG reserve is protected once. A pistol can have an entire
        # stack of normal magazines while the SMG is loaded with AP.
        active = next((i for i,g,*_ in slots(wm,"guns") if g==GUN),wm.me.get("gun_index",1))
        loaded = next((k for i,k,n,*_ in slots(wm,"ammo") if i==active and n),None)
        keep = wm.cfg["reflex"]["personal_ammo"] if loaded in (None,item) else 0
        if (keep and left<wm.cfg["reflex"]["ammo_min"]//2 and pid.startswith("guard-")
                and wm.mem.get("factory_bus") and reserve(wm,item)>=need+10):
            if step:=unload(wm,pid,need-have,minimum=10,item=item):
                return step
        shortage = need+keep-reserve(wm,item)
        if shortage>0:
            if step:=prepare(wm,item,have+min(20,need-have,shortage),pid,"制作炮塔弹匣"):
                return step
        if step:=unload(wm,pid,need-have,item=item):
            return step
    if have:
        if not row:
            return walk(wm,pos,"带弹返回原炮塔",tol=5,project=pid)
        n=min(need,have)
        step = transfer(wm,"insert",row,item,n,pid,f"炮塔余 {left} 匣，补充 {n} 匣")
        fail = wm.mem["failures"].get(step.key)
        if fail and fail["count"] >= wm.cfg["executor"]["retry_limit"] and 0 <= wm.tick - fail["tick"] < wm.cfg["executor"]["avoid_ticks"]:
            # Skip this gun only. Other towers and industrial work remain eligible.
            return
        return step
    if field:
        return
    return unload(wm,pid,need,minimum=10 if not left else None,item=item if left else None)


def repair(wm, nearby=False, *, sector=None, target_units=None):
    if "repair-pack" not in wm.done:
        return
    from faiThink.planners.fire_path import firing_arcs,exposed,workshop_stance
    arcs=firing_arcs(wm)
    targets=[]
    for e in wm.registry.local(wm.surface):
        if target_units is not None and e.get("unit") not in target_units:
            continue
        if not e.get("health") or e["health"]>=e.get("max_health",float("inf")):
            continue
        pos=e["pos"]
        distance=math.dist(wm.pos,pos)
        if nearby and distance>20:
            continue
        if sector and (e["name"]!=TOWER or math.dist(pos,sector)>15):
            continue
        if any(math.dist(pos,r["pos"])<24 for r in wm.local.get("nests",{}).values()):
            continue
        urgent=e["name"] in (TOWER,"flamethrower-turret","steam-engine","boiler","offshore-pump","electric-mining-drill","small-electric-pole")
        ratio=e["health"]/max(e.get("max_health",1),e["health"])
        if ratio>.8 and not sector:
            from faiThink.plan.progress import active_order, builder_focus, pending_construction
            bus=wm.mem.get("factory_bus")
            if (distance>20 and (builder_focus(wm) or (bus and distance>48 and pending_construction(wm,bus)))):
                continue
            # Even a nearby one-point scratch used to restart a repair tour
            # across short stretches of wall. Let the next patrol handle it.
            if (bus and wm.tick-wm.mem.get("under_attack",-1200)>=1200 and not wm.view.get("enemies")
                    and (builder_focus(wm) or active_order(wm) or active_order(wm,"oil-supply")
                         or wm.mem.get("industrial",{}).get("alert") or pending_construction(wm,bus))):
                continue
        # Do not start a remote trip for a device we would decline on arrival.
        # At the view boundary this otherwise creates an endless 40-tile round trip.
        key=Step("repair",{},dict(pos=pos),"repair").key
        failed=wm.mem["failures"].get(key,{})
        age=wm.tick-failed.get("tick",-100000)
        cooldown=min(18000,900*4**min(3,failed.get("count",0)))
        if age<=cooldown and (distance>12 or not wm.visible(pos)):
            continue
        targets.append((distance*.25+ratio*12-18*urgent,e))
    if not targets:
        return
    if not wm.stock[PACK]:
        count=3 if not hand_bill({PACK:3},wm.stock,wm.done).missing else 1
        return prepare(wm,PACK,count,"repair","紧急制作修理包")
    for _,e in sorted(targets,key=lambda x:x[0]):
        pos=e["pos"]
        row=wm.at(pos,e["name"])
        if arcs and (exposed(pos,arcs,3) or math.dist(wm.pos,pos)<=8 and exposed(wm.pos,arcs)):
            stance=workshop_stance(wm,pos,arcs)
            if stance is None:
                continue
            if stance is not True:
                return stance
        if not wm.visible(pos):
            visit = walk(wm,pos,"回访受损建筑，检查剩余耐久",tol=5,project="repair")
            if wm.tick - wm.mem["failures"].get(visit.key,{}).get("tick",-100000) > 900:
                return visit
            continue
        if not row or not wm.registry.owns(wm.surface,row) or not row.get("health"):
            continue
        step=Step("repair",dict(entity=row.get("unit") or dict(name=e["name"],pos=pos)),
                  dict(kind="repaired",pos=pos,before=row["health"]),"repair",f"修复 {e['name']} · 剩余 {row['health']} HP")
        failed=wm.mem["failures"].get(step.key,{})
        age=wm.tick-failed.get("tick",-100000)
        if (failed.get("error")=="repair made no progress" and age<3600
                and math.dist(wm.pos,pos)<=12):
            # A tree's canopy may cover the entire wall selection box.
            tree=next((t for t in wm.view.get("trees",[]) if abs(t[0]-pos[0])<=1.1
                       and 0<t[1]-pos[1]<=2.2 and not wm.at(t)),None)
            if tree:
                clear=Step("mine",dict(target=tree,count=1,timeout=15),
                           dict(kind="clear",pos=tree),"repair","清理遮挡维修目标的树木")
                if wm.tick-wm.mem["failures"].get(clear.key,{}).get("tick",-100000)>3600:
                    return clear
        # An unreachable wall must not suppress repairs on other buildings.
        cooldown=min(18000,900*4**min(3,failed.get("count",0)))
        if age>cooldown:
            return step


def fish(wm,*,raid=False):
    if wm.stock["raw-fish"]>=wm.cfg["reflex"]["raid_fish"]:
        return
    points = sorted(wm.view.get("fish",[]),key=lambda p:math.dist(p,wm.pos))
    for q in points:
        if math.dist(q,wm.pos)<=8:
            return Step("catch_fish",dict(pos=q),dict(kind="stock",item="raw-fish",before=wm.stock["raw-fish"],delta=1),
                        "fishing","在岸边捕鱼，储备战斗治疗物资")
    from faiThink.skills.egress import component
    # Lake islands look just like shore on the tile grid. A proposed bank
    # must be in the same observed component and outside a failed approach.
    refused=[r["goal"] for r in wm.local.get("walk_failures",())
             if r.get("project")=="fishing" and 0<=wm.tick-r["tick"]<3600]
    def safe(pos):
        return (all(math.dist(pos,p)>4 for p in refused)
                and (not raid or math.dist(pos,wm.local["base"])<128)
                and all(math.dist(pos,n["pos"])>(54 if raid else 40)
                        for n in wm.local.get("nests",{}).values())
                and all(e[1]!="unit" or math.dist(pos,e[2:4])>32 for e in wm.view.get("enemies",())))
    if points:
        grid=wm.view.get("grid",[])
        steps=component(wm,tuple(map(math.floor,wm.pos)),limit=sum(map(len,grid)))
        banks=[]
        for q in points[:12]:
            x,y=map(math.floor,q)
            for i in range(x-7,x+8):
                for j in range(y-7,y+8):
                    d=steps.get((i,j))
                    if not d:
                        continue
                    pos=[i+.5,j+.5]
                    gap=math.dist(q,pos)
                    if gap>7.25 or not safe(pos) or wm.at(pos,ghosts=True):
                        continue
                    banks.append((d+2*gap,pos))
        if banks:
            shore=min(banks)[1]
            wm.local["fishing_bank"]=shore
            return walk(wm,shore,"从可达岸边准备治疗物资",tol=.55,project="fishing")
    bank=wm.local.get("fishing_bank")
    if bank and not wm.visible(bank) and safe(bank):
        return walk(wm,bank,"返回已知渔场",project="fishing")
