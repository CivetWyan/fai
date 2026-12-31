"""Feed an idle cable line from a surplus copper bank beyond the contested trunk."""
from faiThink.core.registry import contents
from faiThink.planners.bus_blocks import COPPER

STAGE="circuit-copper-feed"
SHOP="bus-advanced-circuit"
TAKE=SHOP+"-take-"+COPPER
INLET=SHOP+"-link-"+TAKE[4:]+"-"+COPPER
BANK="bus-regional-copper-plate"
SOURCE=BANK+"-link-regional-copper-plate-copper-plate"

SECOND="green-copper-feed"
STAGES=(STAGE,SECOND)
GREEN="bus-electronic-circuit"
LINK="bus-"+STAGE+"-link-"+STAGE+"-take-"+COPPER+"-"+COPPER


def feeds(stage):
    if stage==STAGE:
        return SHOP,TAKE,INLET,SOURCE,"circuit_copper"
    if stage!=SECOND:
        raise ValueError("未知铜板分流目标")
    take=GREEN+"-take-"+COPPER
    return GREEN,take,GREEN+"-link-"+take[4:]+"-"+COPPER,LINK,"green_copper"


def next_stage(bus):
    return SECOND if STAGE in bus.get("stages",{}) else STAGE


def surplus(wm,stage):
    if stage==STAGE:
        ovens=[e for e in wm.registry.local(wm.surface) if e["project"]==BANK and
               e["name"].endswith("furnace") and 0<=wm.tick-e["last"]<10800]
        return sum(e.get("status")=="full_output" and contents(e,"output")[COPPER]>=50 for e in ovens)>=3
    # The first bypass can supply a second shop only after its own
    # cable machines are all backed up and the link has been installed.
    donors=[e for e in wm.registry.local(wm.surface) if e["project"]==SHOP
            and e.get("recipe")=="copper-cable"]
    expected=sum(r.get("recipe")=="copper-cable" for r in wm.registry.projects[SHOP]["parts"])
    if not expected or len(donors)!=expected:
        return False
    if any(not 0<=wm.tick-e["last"]<=3600 for e in donors):
        return None
    return all(e.get("status")=="full_output" and contents(e,"output")["copper-cable"]>=4
               for e in donors)


def observe(wm,bus):
    stage=next_stage(bus)
    if (wm.surface!="nauvis" or wm.mem.get("goal")!="auto" or wm.players or wm.mem.get("shared")
            or stage in bus.get("stages",{}) or "rocket-silo" not in bus.get("stages",{})
            or not wm.complete or not wm.fresh("view","world")):
        return
    shop,take,inlet,source,key=feeds(stage)
    state=bus.setdefault(key,{})
    if wm.tick-state.get("checked",-360)<360:
        return
    state["checked"]=wm.tick
    projects=wm.registry.projects
    if any(projects.get(pid,{}).get("status") not in ("installed","running","commissioning")
           for pid in (BANK,source,shop,inlet,take,SHOP)):
        state.clear()
        return
    donor=surplus(wm,stage)
    if donor is None:
        # An out-of-view donor on a trip neither resets nor advances
        # the sample count. Revalidate the source before dispatch.
        state.pop("needed",None)
        return
    if not donor:
        state.clear()
        return
    count=sum(r.get("recipe")=="copper-cable" for r in projects[shop]["parts"])
    # A walking segment can end just outside the workshop view. Use
    # the registry's last actual observation time, never the poll time.
    machines=[e for e in wm.registry.local(wm.surface) if e["project"]==shop and
              e.get("recipe")=="copper-cable" and 0<=wm.tick-e["last"]<=2400]
    if not count or len(machines)!=count:
        return
    def hungry(e):
        return (e.get("status")=="item_ingredient_shortage" and not contents(e,"input")[COPPER]
                and not contents(e,"output")["copper-cable"])
    # The starter smelter can intermittently feed one of four cable
    # assemblers. Check actual cycle rates as well as the idle majority.
    slow=stage==SECOND and len(machines)>=3 and projects[shop].get("forecast_rate",0)>0
    if (any(e.get("products_finished") is None for e in machines)
            or not all(hungry(e) for e in machines) and not (slow
                and sum(hungry(e) for e in machines)*2>len(machines)
                and all(hungry(e) or e.get("status")=="working" for e in machines))):
        state.clear()
        return
    stamp=min(e["last"] for e in machines)
    if max(e["last"] for e in machines)-stamp>150:
        return
    product={str(e["unit"]):e["products_finished"] for e in machines}
    steady=state.get("product")==product
    if slow and (initial:=state.get("product")) and initial.keys()==product.keys():
        cycles=sum(product.values())-sum(initial.values())
        elapsed=stamp-state["since"]
        # One cycle supplies two cables. Three cables make one green
        # circuit. Only divert if real supply is below a third of demand.
        steady=(all(product[k]>=v for k,v in initial.items())
                and (elapsed<3600 or cycles*7200<projects[shop]["forecast_rate"]*elapsed))
    if not steady or not 0<=stamp-state.get("at",0)<10800:
        state.clear()
        state.update(checked=wm.tick,product=product,at=stamp,since=stamp,samples=1)
    elif stamp>state["at"]:
        state.update(at=stamp,samples=state["samples"]+1)
        if state["samples"]>=3 and stamp-state["since"]>=3600:
            state["needed"]=stamp
            # Three rejected layouts exhaust one topology. A new physical
            # bridge can make a previously disconnected route admissible.
            links=[k for k in bus["jobs"] if projects[k].get("district")=="reconnect"
                   and projects[k].get("installed") and projects[k].get("owner")=="self"]
            if links:
                checked=bus.setdefault("copper_survey_grid",{})
                if checked.get(stage)!=links[-1]:
                    if bus.get("survey",{}).get(stage,0)>=3:
                        bus["survey"][stage]=0
                    checked[stage]=links[-1]


def due(wm,bus):
    stage=next_stage(bus)
    return (wm.surface=="nauvis" and wm.mem.get("goal")=="auto" and not wm.players
            and not wm.mem.get("shared") and not wm.mem.get("cargo") and not wm.mem.get("expedition")
            and stage not in bus.get("stages",{}) and bus.get("survey",{}).get(stage,0)<3
            and 0<=wm.tick-bus.get(feeds(stage)[4],{}).get("needed",-10800)<10800)


def endpoints(wm,stage=STAGE):
    from faiThink.planners import circuit_feeds
    return circuit_feeds.endpoints(wm,stage)


def bypass(wm,stage=STAGE):
    from faiThink.planners import circuit_feeds
    return circuit_feeds.bypass(wm,stage)
