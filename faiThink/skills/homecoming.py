"""Deliver a planet's science, board a second rocket, then reclaim the original luggage."""
import math

from faiThink.core.registry import contents
from faiThink.skills.base import walk
from faiThink.skills.electric import nearest_pole
from faiThink.skills.flight import records, sail
from faiThink.skills.landing import PAD
from faiThink.skills.launch import design, operate
from faiThink.skills.orbit import supplies, vessel
from faiThink.skills.passenger import arrange, board, disembark, grounded, onboard, reclaim
from faiThink.skills.planet_grid import solar
from faiThink.skills.unload import unload

PRODUCTS = {"vulcanus":"metallurgic-science-pack","fulgora":"electromagnetic-science-pack",
            "gleba":"agricultural-science-pack","aquilo":"cryogenic-science-pack"}


def launch_site(wm,q):
    planet = q["mission"]["planet"]
    pid = "silo-"+planet
    p = wm.registry.projects.get(pid)
    if not p:
        pad = wm.registry.projects["landing-"+planet]
        near = pad["outlet"]
        if math.dist(near,wm.pos)>30:
            return None,walk(wm,near,"勘察返航发射场",project=pid)
        source = nearest_pole(wm,near)
        if planet in ("vulcanus","gleba") and (not source or math.dist(near,source)>42
                or "solar-"+pid+"-1" in wm.registry.projects):
            done,step = solar(wm,[near[0]-12,near[1]],2,district=pid)
            if not done:
                return None,step
            source = wm.registry.projects["solar-"+pid+"-1"]["pole"]
        if not source:
            raise ValueError("返航发射场附近没有已核实的电源")
        if not wm.visible(source):
            return None,walk(wm,source,"定位发射场电源",project=pid)
        p = design(wm,source,pid)
        ship = vessel(wm,q)
        p["platform"] = dict(name=ship["name"],index=ship["index"])
    return p,None


def load_science(wm,q,ship,amount):
    m = q["mission"]
    planet = m["planet"]
    product = PRODUCTS[planet]
    if not grounded(wm,planet) or ship.get("location")!=planet or not ship.get("paused") or records(ship):
        raise ValueError("发射科研包前需要核对角色与停靠位置")
    if not m.get("export"):
        if contents(ship["hub"],"contents")[product] or ship["hub"].get("contents_truncated"):
            raise ValueError("飞船上已有同类科研包")
        m["export"] = dict(id=q["id"],origin=planet,plan=dict(material={product:amount}))
    silo,step = launch_site(wm,q)
    if not silo:
        return step
    m["launch_site"] = silo["id"]
    # The cargo receipt and the passenger ticket must refer to different launches.
    ready,step = supplies(wm,silo,m["export"],ship)
    if not ready:
        return step
    m["exported"] = wm.tick


async def return_trip(wm,q,amount=100):
    m = q["mission"]
    ship = vessel(wm,q)
    if not ship or not m.get("complete") or wm.me.get("cargo_pod") or not wm.fresh("self","world"):
        return
    if not m.get("exported"):
        return load_science(wm,q,ship,amount)
    if not m.get("return_id"):
        silo = wm.registry.projects[m["launch_site"]]
        row,step = operate(wm,silo)
        if not row:
            return step
        m["return_id"] = m["id"]+"-home"
    p,step = arrange(wm,q,"nauvis",m["return_id"],site=m["launch_site"])
    if not p:
        return step
    if not p.get("boarded"):
        return board(wm,q,p)
    if not p.get("landed"):
        if not onboard(wm,p):
            raise ValueError("角色没有登上返航飞船")
        if not q.get("completed"):
            return await sail(wm,q,ship)
        return disembark(wm,p)
    if not grounded(wm,"nauvis"):
        return
    if records(ship):
        return await sail(wm,q,ship)
    traveller = wm.registry.projects[m["id"]]
    if not traveller.get("reclaimed"):
        if step := reclaim(wm,traveller):
            return step
        if not traveller.get("reclaimed"):
            return
    if not m.get("home_delivery"):
        pad = wm.registry.projects["landing-nauvis"]
        pos = pad["outlet"]
        if not wm.visible(pos):
            return walk(wm,pos,"核查新地星接驳站",project=pad["id"])
        row = wm.at(pos,PAD)
        if not wm.registry.owns(wm.surface,row):
            raise ValueError("无法核实新地星接驳站")
        m["home_delivery"] = dict(planet="nauvis",kind="export",pad_unit=row["unit"],
                                  kit=dict(m["export"]["plan"]["material"]))
    if not m["home_delivery"].get("received"):
        return unload(wm,q)
    from faiThink.skills.pack_loop import release
    ready,step=release(wm,m["home_delivery"])
    if not ready:
        return step
    m.setdefault("returned",wm.tick)


async def trial(wm):
    if wm.players or wm.mem.get("shared"):
        return
    q = next((v for v in wm.registry.projects.values() if v.get("mission",{}).get("complete")
              and v["mission"]["kind"]=="colony" and v["kind"]=="orbital"),None)
    if not q:
        raise ValueError("返航验证需要一次已完成的载人登陆")
    step = await return_trip(wm,q)
    if q["mission"].get("returned"):
        wm.mem["goal_complete"] = True
    return step
