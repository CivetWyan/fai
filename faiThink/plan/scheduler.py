"""Rank eligible jobs at action boundaries. Each job re-reads its own construction checkpoint."""
import inspect
import math
import logging
import traceback
from dataclasses import dataclass
from pathlib import Path

from faiThink.skills.base import approach


# Give long construction jobs an uninterrupted opportunity to reach the
# site before lower-priority projects use the parts they just collected.
# Safety, storage, grid repairs and in-flight transfers stay ahead.
MILESTONE_JOBS={
    "M2.3":("green","red-main"),
    "M3.1":("cell-steel-plate",),
    "M3.2":("cell-stone-brick","refining"),
    "M3.3":("refining",),
    "M3.4":("circuits",),
    "M3.5":("engines","blue","feed-engines","feed-circuits"),
    "M4.1":("personal",),
    "M4.2":("robot-network","robot-circuits"),
    "M4.3":("provider-upgrade",),
    "M4.4":("rail",),
    "M4.5":("purple","yellow","feed-purple","feed-yellow"),
    "M4.6":("solar",),
    "M5.2":("launch",), "M5.3":("launch",),
    "M5.4":("orbit",), "M5.5":("landing",), "M5.6":("flight",),
}


def focus(wm,jobs):
    name=wm.mem.get("milestone")
    if name not in MILESTONE_JOBS or wm.mem.get("goal")!="auto" or wm.surface!="nauvis":
        return
    record=wm.mem.get("focus",{})
    if name!=record.get("milestone"):
        record=wm.mem["focus"]=dict(milestone=name,since=wm.tick)
    # Half of each three-minute cycle is available for routine work.
    if (wm.tick-record["since"])%10800>=5400:
        return
    for job in jobs:
        if job.name in MILESTONE_JOBS[name]:
            job.priority=max(job.priority,668)


@dataclass
class Job:
    name: str
    priority: int
    propose: object
    pos: list | None = None
    ready: bool = True
    surface: str | None = None
    deadline: int | None = None
    exclusive: bool = False


# Only independent, optional proposals may yield to a different job on a
# programming error. Never bypass an emergency, an in-flight transaction,
# authorization or the checks on the actual command.
OPTIONAL={"ring-fire","restore-trunk","wall-workshop","field-ring","wall-inputs","build-ring","rail-convert","push-nests","launch-repair","finish-outpost","local-repair","inspect-supply","mine-kit","inspect-reserve","inspect-fuel","field-repair",
          "laser-stock","fill-flame","flame-wall","extend-flame","flank-crew","rail-survey",
          "repair-field","start-coal","reuse-drills","rearm-field","screen-field","restore-hub","robot-gun","workshop-flame","workshop-guard","shield-posts","repair-near","repair-base","rail-delivery"}


class Scheduler:
    def __init__(self, wm, store):
        self.wm, self.store = wm, store
        self.director=None
        self.candidates = []
        self.preferences = []
        from faiThink.plan.missions import Missions
        self.missions=Missions(wm,store)
        self.visits = []
        self.errands = []
        self.routes = []
        self.finish_trip = None
        self.depot = None
        self.selected = None
        self.noops = {}
        self.local_order = None
        self.arrived_frame = None

    def skipped(self,step):
        """The executor saw the target already satisfied and sent no input."""
        if step is not self.selected:
            return
        wm=self.wm
        job=wm.mem.get("active_job",{}).get("name")
        self.noops={k:t for k,t in self.noops.items() if 0<=wm.tick-t<1800}
        self.noops[(wm.surface,job,step.key)]=wm.tick

    def redundant(self,job,step):
        """Recheck the precise target, keeping the rest of the job eligible."""
        key=self.wm.surface,job.name,step.key
        if key not in self.noops:
            return False
        from faiThink.exec.executor import satisfied
        if 0<=self.wm.tick-self.noops[key]<1800 and satisfied(self.wm,step):
            return True
        self.noops.pop(key)
        return False

    def waiting_here(self,job):
        """Protect a short local craft from a competing journey, never a stale order."""
        if not self.local_order:
            return False
        name,pid,item,tick=self.local_order
        if job.name!=name:
            return False
        wm=self.wm
        site=wm.registry.projects.get(pid,{})
        if (not 0<=wm.tick-tick<1800 or not wm.queued[item] or wm.stock[item]
                or wm.mem.get("active_job",{}).get("name")!=name
                or wm.surface!="nauvis" or site.get("surface")!=wm.surface or site.get("owner")!="self"
                or site.get("status") not in ("planned","building","degraded","running","installed")
                or wm.tick<site.get("check_after",0) or wm.mode!="normal" or wm.players
                or wm.mem.get("shared") or wm.me.get("remote_view") or self.local_alarm()
                or not wm.fresh("view","inv","world") or not wm.complete
                or any(e[1]=="unit" and math.dist(e[2:4],wm.pos)<48 for e in wm.view.get("enemies",()))):
            self.local_order=None
            return False
        from faiThink.core.registry import position,slot_key
        return any(row["item"]==item and math.dist(wm.pos,position(row))<=15
                   and slot_key(wm.surface,position(row)) not in wm.registry.owned
                   for row in site["parts"])

    def completed(self, step):
        """A successful walk is not a completed delivery, repair or placement."""
        from faiThink.plan.progress import workshop_delivery
        workshop_delivery(self.wm,step)
        if step.name=="craft":
            name=self.wm.mem.get("active_job",{}).get("name")
            if (name in ("front-repair","workshop-flame") and step.args.get("recipe")=="flamethrower-turret"
                    and (bus:=self.wm.mem.get("factory_bus"))):
                bus["turret_delivery"]=dict(at=self.wm.tick,site=step.project,job=name)
            if name in ("mine-flame","flank-crew","front-repair","workshop-flame","launch-repair","frontline","field-repair","local-repair"):
                self.local_order=(name,step.project,step.args.get("recipe"),self.wm.tick)
            else:
                self.local_order=None
        if (step.name!="walk_to" or step.project in ("reflex","start","chat")
                or not step.expect.get("pos")):
            self.visits.clear()
            self.errands.clear()
            self.routes.clear()
            self.finish_trip=None
            self.depot=None
            return
        job=self.wm.mem.get("active_job",{}).get("name")
        self.arrived_frame=self.wm.me.get("t")
        visit = (job, step.expect["pos"], self.wm.tick, step.project, step.expect.get("inspection"),
                 step.expect.get("pickup_item"),step.expect.get("destination") or step.expect["pos"])
        self.visits=(self.visits+[visit])[-4:]
        self.errands=(self.errands+[visit])[-8:]
        self.retain_approach(step,visit)
        # A damaged workshop and its new feed can interrupt each other
        # across several waypoints. Match the actual store, not the click.
        if (step.project and self.wm.surface=="nauvis" and (order:=step.expect.get("pickup_order"))
                and job in ("factory","launch-repair","launch-window") and order["count"]>0):
            previous=self.errands[:-1]
            for i in range(len(previous)-1,-1,-1):
                prior=previous[i]
                if prior[3]!=step.project or prior[5]!=order["item"] or prior[6]!=order["source"]:
                    continue
                if (0<=visit[2]-prior[2]<2700 and any(
                        v[3]!=step.project and math.dist(v[6],order["source"])>=25 and
                        v[0] in ("factory","launch-repair","launch-window","repair-supply","local-repair")
                        for v in previous[i+1:])):
                    self.depot=dict(order=order,until=visit[2]+2400,project=step.project,job=job)
                    self.visits.clear()
                    self.errands.clear()
                    return
                break
        if (len(self.visits)>=3 and (order:=step.expect.get("pickup_order"))
                and job in ("guard-breach","guard-sector","repair-supply","factory","ore-supply","oil-supply")
                and step.project and self.wm.surface=="nauvis" and order["count"]>0):
            a,b,c=self.visits[-3:]
            gap=math.dist(b[1],c[1])
            if (a[5]==c[5]==order["item"] and not b[5] and a[3]==c[3]
                    and b[0] in ("guard-breach","guard-sector","repair-supply","factory","ore-supply","oil-supply")
                    and (b[0]!=job or b[3]!=step.project) and not b[4]
                    and 0<=c[2]-a[2]<2700 and gap>=16 and math.dist(a[1],c[1])<.4*gap):
                self.depot=dict(order=order,until=c[2]+3000,project=step.project,job=job)
                self.visits.clear()

    def retain_approach(self,step,visit):
        """Give the interrupted crew one chance to finish before turning it around again."""
        from faiThink.core.continuity import long_return
        wm=self.wm
        if (wm.surface!="nauvis" or wm.mem.get("goal")!="auto" or wm.players or wm.mem.get("shared")
                or wm.me.get("remote_view") or wm.mem.get("expedition") or wm.mem.get("cargo")
                or wm.mode!="normal" or step.expect.get("inspection") or "fire_at" in step.args
                or visit[0] not in ("factory","repair-supply","ore-supply","field-repair","mine-kit",
                                    "smelter-feed","finish-outpost","rail-network","inspect-reserve","launch-repair",
                                    "mobility","workshop-flame","launch-window","circuit-feeds",
                                    "repair-field","start-coal","reuse-drills","receive-packs","robot-gun")):
            self.routes.clear()
            self.finish_trip=None
            return
        self.routes=(self.routes+[(visit[2],visit[1],visit[6],visit[3])])[-48:]
        if note:=long_return(self.routes):
            self.routes.clear()
            if not self.local_alarm():
                self.finish_trip=(visit[0],wm.tick)
                self.store.commit(wm.tick,"finish_trip",dict(job=visit[0],**note),wm.mem)

    def resume_pickup(self):
        """Break a repair / escort reversal only while its own confirmed stock still exists."""
        from faiThink.core.registry import contents,slot_key
        from faiThink.skills.logistics_self import fetch
        wm=self.wm
        trip=self.depot
        if not trip:
            return
        order=trip["order"]
        item=order["item"]
        if (wm.mem.get("goal")!="auto" or wm.surface!="nauvis" or wm.me.get("remote_view")
                or wm.mem.get("expedition") or wm.mem.get("cargo") or wm.players or wm.mem.get("shared")
                or not 0<trip["until"]-wm.tick<=3000 or wm.mem.get("deferred",{}).get(trip["job"],0)>wm.tick
                or wm.mode!="normal" or not wm.fresh("inv","view","self","world") or not wm.complete
                or wm.stock[item]!=order["before"] or wm.queued
                or wm.tick-wm.mem.get("under_attack",-1500)<1200
                or any(e[1]=="unit" and math.dist(e[2:4],wm.pos)<48 for e in wm.view.get("enemies",()))):
            self.depot=None
            return
        e=wm.registry.owned.get(slot_key(wm.surface,order["source"]))
        depot=wm.registry.projects.get((e or {}).get("project"),{})
        if (not e or e.get("unit")!=order["unit"] or depot.get("owner")!="self"
                or depot.get("transport")!="belt" or depot.get("bins",{}).get(item,{}).get("pos")!=order["source"]
                or contents(e)[item]<order["minimum"]):
            self.depot=None
            return
        step=fetch(wm,item,trip["project"],count=order["count"],minimum=order["minimum"])
        if step and (step.expect.get("pickup_order",{}).get("unit")==order["unit"] or
                     step.name=="take" and step.args.get("entity")==order["unit"]):
            return step
        self.depot=None

    def interrupted_delivery(self, job, action):
        """Recognize A-B-A before a second return leg, allowing for partial walks."""
        if (len(self.visits)<3 or action.name!="walk_to" or not action.expect.get("pos")
                or self.wm.surface!="nauvis" or self.wm.mem.get("goal")!="auto"
                or job.name not in ("repair-base","repair-near") or self.wm.me.get("remote_view")):
            return
        a,b,c=self.visits[-3:]
        if (a[0]!=c[0] or a[0] not in ("magazines","guard-sector","factory")
                or a[3]!=c[3] or b[0]!=job.name or b[3]!=action.project
                or not 0<=self.wm.tick-a[2]<3600):
            return
        # Nearby detours change the intermediate waypoint. Compare how much
        # of the journey would be undone instead of requiring identical clicks.
        length=math.dist(b[1],c[1])
        if (length>16 and math.dist(a[1],c[1])<.55*length
                and math.dist(b[1],action.expect["pos"])<.55*length):
            return a[0]

    def repeated_destinations(self,action):
        """A construction or defence task can reverse before reaching either endpoint."""
        from faiThink.core.continuity import alternating_errands,alternating_route
        wm=self.wm
        if (len(self.visits)!=4 or wm.players or wm.mem.get("shared") or wm.queued
                or wm.mode!="normal" or wm.mem.get("expedition") or wm.mem.get("cargo")
                or any(e[1]=="unit" and math.dist(e[2:4],wm.pos)<42 for e in wm.view.get("enemies",()))):
            return False
        pos=action.expect["pos"]
        legs=[(v[1],v[6]) for v in self.visits]
        goal=action.expect.get("destination") or pos
        return (alternating_route([*legs,(pos,goal)]) or
                alternating_errands([(v[1],v[6],v[3]) for v in self.visits]+[(pos,goal,action.project)]))

    def conflicting_pickup(self,job,action):
        """Detect one order switching between a stockroom and a second destination.

        Intermediate waypoints can drift as each walk stops within its tolerance.
        Only suppress the detour, for one item on this project, for a short time.
        """
        wm=self.wm
        if (len(self.visits)<4 or action.name!="walk_to" or not action.expect.get("pos")
                or wm.surface!="nauvis" or wm.mem.get("goal")!="auto" or wm.me.get("remote_view")
                or wm.tick-wm.mem.get("under_attack",-10000)<1200 or not action.project
                or job.name not in ("factory","oil-supply","ore-supply","repair-supply","bootstrap","field-repair")):
            return
        a,b,c,d=self.visits
        if (not 0<=wm.tick-a[2]<5400 or any(v[0]!=job.name or v[3]!=action.project or v[4]
                for v in self.visits) or a[5]!=c[5] or b[5]!=d[5] or a[5]==b[5]
                or action.expect.get("pickup_item")!=a[5]):
            return
        gap=math.dist(c[1],d[1])
        if gap>13 and (max(math.dist(a[1],c[1]),math.dist(b[1],d[1]),
                          math.dist(c[1],action.expect["pos"]))<.46*gap or self.repeated_destinations(action)):
            return a[5] or b[5]

    def repeated_leg(self,job,action):
        """A single order can also alternate two successful walks indefinitely."""
        wm=self.wm
        if (len(self.visits)<4 or action.name!="walk_to" or not action.expect.get("pos")
                or wm.mem.get("goal")!="auto" or wm.me.get("remote_view") or not action.project
                or wm.players or wm.mem.get("shared") or wm.mode!="normal" or wm.queued
                or wm.tick-wm.mem.get("under_attack",-10000)<1200
                or job.name in ("passage","patrol","sortie","restart","intercept")
                or action.project in ("reflex","start","chat","recovery")):
            return
        a,b,c,d=self.visits
        gap=math.dist(c[1],d[1])
        if (gap<8 or not 0<=wm.tick-a[2]<5400 or
                any(v[0]!=job.name or v[3]!=action.project or v[4] for v in self.visits)
                or (max(math.dist(a[1],c[1]),math.dist(b[1],d[1]),
                        math.dist(c[1],action.expect["pos"]))>min(7,gap*.32) and not self.repeated_destinations(action))):
            return
        # Keep the originally requested approach. Block only its repeated
        # intermediary, or the particular forest/ore patch when harvesting.
        leg=dict(surface=wm.surface,project=action.project,start=d[1],end=c[1],until=wm.tick+1800)
        if item:=action.expect.get("gather"):
            dest=action.expect.get("destination",action.expect["pos"])
            key=",".join(str(math.floor(v/32)) for v in dest)
            route=wm.local.setdefault("scouting",{}).setdefault(action.project+":"+item,{})
            route.setdefault("blocked",{})[key]=wm.tick+5400
            if route.get("pos")==dest:
                route.pop("pos")
            leg.update(item=item,region=key)
        wm.mem["blocked_leg"]=leg
        self.visits.clear()
        self.store.commit(wm.tick,"repeated_walk",leg,wm.mem)
        return True

    def local_alarm(self, *, waiting_for_scan=False):
        """Ignore only confirmed distant raids. On lag we can wait briefly, never reroute."""
        wm=self.wm
        last=wm.mem.get("under_attack",-10000)
        if wm.tick-last>=1200:
            return False
        if (not wm.complete or not wm.fresh("view","world","self")
                or wm.mode!="normal" and not (waiting_for_scan and wm.mode=="caution")
                or wm.players or wm.mem.get("shared")
                or any(e[1]=="unit" and math.dist(wm.pos,e[2:4])<48 for e in wm.view.get("enemies",()))):
            return True
        events=[a for a in wm.local.get("attacks",()) if 0<=wm.tick-a["tick"]<1200]
        return (not any(a["tick"]>=last for a in events)
                or any(math.dist(wm.pos,a.get("pos") or wm.pos)<70 for a in events))

    def reversing(self, job, action):
        """Let the other job finish when two errands only undo one another's travel."""
        if (len(self.visits)<4 or action.name!="walk_to" or not action.expect.get("pos")
                or self.wm.surface!="nauvis" or self.wm.mem.get("goal")!="auto"
                or self.wm.me.get("remote_view") or job.name in ("passage","sortie","restart")
                or self.local_alarm()):
            return False
        a,b,c,d=self.visits
        # The factory is one scheduler job with many independent work sites.
        # A recurring inspection can interrupt the same construction on every pass.
        return (a[0]==c[0]==job.name and b[0]==d[0]
                and (a[0]!=b[0] or (a[3]==c[3]==action.project and b[3]==d[3]!=a[3]))
                and 0<=self.wm.tick-a[2]<7200 and math.dist(c[1],d[1])>8
                and ((math.dist(a[1],c[1])<5 and math.dist(b[1],d[1])<5
                      and math.dist(c[1],action.expect["pos"])<5) or self.repeated_destinations(action)))

    def diverting(self,job,action):
        """Let a paid route finish before a third reversal among independent crews."""
        from faiThink.core.continuity import repeated_diversion
        wm=self.wm
        routine={"mine-kit","rail-network","mine-flame","flank-crew","field-repair","local-repair",
                 "ore-supply","workshop-flame","front-repair","flame-wall","inspect-reserve",
                 "factory","launch-repair","launch-window","repair-field","start-coal","reuse-drills",
                 "inspect-fuel","field-post","industry-screen","shield-posts","repair-near","frontline"}
        if (len(self.errands)<3 or action.name!="walk_to" or job.name not in routine
                or job.priority>727 or job.exclusive or not (pos:=action.expect.get("pos"))
                or wm.surface!="nauvis" or wm.mem.get("goal")!="auto" or wm.mode!="normal"
                or wm.players or wm.mem.get("shared") or wm.me.get("remote_view") or wm.me.get("driving")
                or wm.me.get("cursor") or wm.mem.get("expedition") or wm.mem.get("cargo")
                or wm.local.get("sortie") or wm.local.get("staging_raid") or self.local_alarm()
                or not wm.complete or not wm.fresh("self","world","view","inv")
                or any(u[1]=="unit" and math.dist(wm.pos,u[2:4])<48 for u in wm.view.get("enemies",()))):
            return False
        previous=self.errands[-1][0]
        if previous not in routine or previous==job.name:
            return False
        legs=[(v[2],v[1],v[6],v[3]) for v in self.errands]
        legs.append((wm.tick,pos,action.expect.get("destination") or pos,action.project))
        if not repeated_diversion(legs):
            return False
        self.finish_trip=(previous,wm.tick)
        self.errands.clear()
        self.visits.clear()
        self.defer(job.name,"途中多次折返，让在途工单先到现场",1200,route=True)
        return True

    def rotating(self,job,action):
        """Give one job a clear run when three independent orders only generate walks."""
        from faiThink.core.continuity import rotating_route
        wm=self.wm
        if (len(self.errands)<6 or action.name!="walk_to" or not (pos:=action.expect.get("pos"))
                or wm.mem.get("goal")!="auto" or wm.players or wm.mem.get("shared") or wm.queued
                or wm.surface!="nauvis" or wm.me.get("remote_view") or wm.mode!="normal"
                or wm.mem.get("expedition") or wm.mem.get("cargo")
                or wm.tick-wm.mem.get("under_attack",-10000)<1200
                or any(e[1]=="unit" and math.dist(wm.pos,e[2:4])<45 for e in wm.view.get("enemies",()))):
            return False
        history=[v for v in self.errands if 0<=wm.tick-v[2]<5400]
        route=[(v[1],v[6],v[3]) for v in history]
        route.append((pos,action.expect.get("destination") or pos,action.project))
        if not (n:=rotating_route(route)):
            return False
        jobs={v[0] for v in history[-n:]}|{job.name}
        optional={"inspect-reserve","inspect-fuel","inspect-supply","industry-screen","flame-wall",
                  "field-post","shield-posts","patrol","repair-post","fill-flame","workshop-guard"}
        if len(jobs)<3 or not optional.intersection(jobs):
            return False
        self.errands.clear()
        self.visits.clear()
        if job.name in optional:
            self.defer(job.name,"三处工地反复折返，暂停本次巡检",1800,route=True)
            return True
        for name in sorted(jobs&optional):
            self.defer(name,"让在途工单先抵达现场",1800,route=True)
        return False

    def rank(self, jobs):
        wm = self.wm
        prev = wm.mem.get("active_job", {})
        tasks = {}
        for job in jobs:
            if not job.ready or (job.surface and job.surface != wm.surface):
                continue
            if job.deadline is not None and job.deadline < wm.tick:
                continue
            if wm.mem.get("deferred", {}).get(job.name, 0) > wm.tick:
                continue
            if job.name in tasks:
                raise ValueError(f"任务编号重复 {job.name}")
            tasks[job.name] = job

        hold=self.finish_trip
        if hold and (not 0<=wm.tick-hold[1]<1800 or prev.get("name")!=hold[0] or
                wm.mode!="normal" or wm.players or wm.mem.get("shared") or wm.me.get("remote_view")
                or wm.me.get("cursor") or self.local_alarm()):
            self.finish_trip=hold=None

        def score(job):
            preference = self.preferences.index(job.name) if job.name in self.preferences else len(self.preferences)
            distance = math.dist(wm.pos, job.pos) if job.pos else 0
            continuation = job.name == prev.get("name") and wm.tick - prev.get("last", 0) < 1800
            priority=job.priority
            if hold and job.name==hold[0] and priority>=720:
                priority=max(priority,726)
            selected=self.missions.selected
            mission=selected and selected.job==job.name and priority==728
            return (-priority, not mission, not continuation, preference, distance)

        ranked = sorted(tasks.values(), key=score)
        self.candidates = [dict(name=j.name, priority=j.priority, distance=round(math.dist(wm.pos, j.pos))
                                if j.pos else None) for j in ranked if j.priority < 600][:10]
        return ranked

    def leaves_active_craft(self,job,action):
        """Keep a nearby crew in range during the last seconds of a paid tower."""
        wm=self.wm
        order=wm.mem.get("factory_bus",{}).get("mission",{})
        if (not order or order.get("job")!="rearm-field" or job.priority>=728 or job.exclusive
                or job.name not in ("factory","frontline","ore-supply","launch-window","rail-network",
                                    "mine-kit","mine-flame","front-repair","workshop-flame","field-repair")
                or action.name!="walk_to" or not action.expect.get("pos") or action.project==order["site"]
                or not 0<=wm.tick-order["last"]<1800 or wm.mode!="normal"
                or wm.surface!="nauvis" or wm.players or wm.mem.get("shared") or wm.me.get("remote_view")
                or not wm.complete or not wm.fresh("world","self","view","inv") or self.local_alarm()
                or not wm.queued["flamethrower-turret"] or wm.stock["flamethrower-turret"]
                or any(e[1]=="unit" and math.dist(wm.pos,e[2:4])<48 for e in wm.view.get("enemies",()))):
            return False
        from faiThink.core.registry import position,slot_key
        line=wm.registry.projects.get(order["site"],{})
        if (line.get("owner")!="self" or line.get("surface")!=wm.surface or not line.get("oil_span")
                or line.get("status") not in ("building","degraded")):
            return False
        return any(r["item"]=="flamethrower-turret" and math.dist(wm.pos,position(r))<=15
                   and math.dist(action.expect["pos"],position(r))>24
                   and slot_key(wm.surface,position(r)) not in wm.registry.owned for r in line["parts"])

    def reading_site(self,job,action):
        """A walk can finish on the self frame before the destination is visible in the next scan."""
        wm=self.wm
        if (not self.visits or self.arrived_frame is None or action.name!="walk_to" or job.exclusive
                or job.priority>729 or wm.surface!="nauvis" or wm.mem.get("goal")!="auto"
                or wm.players or wm.mem.get("shared") or wm.me.get("remote_view") or wm.me.get("cursor")
                or wm.me.get("driving") or wm.mem.get("expedition") or wm.mem.get("cargo")
                or wm.local.get("sortie") or wm.local.get("staging_raid") or wm.me.get("health",0)<200
                or not wm.complete or self.local_alarm(waiting_for_scan=True) or not wm.fresh("inv","world","view","self")
                or any(e[1]=="unit" and math.dist(wm.pos,e[2:4])<60 for e in wm.view.get("enemies",()))):
            return False
        prev,stop,when,_,_,pickup,goal=self.visits[-1]
        # A long pickup can span many waypoints. Let the next mirror sample
        # arrive before sending it away for a lower priority errand.
        in_transit=(pickup and wm.mode=="caution" and job.priority<wm.mem.get("active_job",{}).get("priority",0))
        if (prev not in ("steel-gate","rail-network","launch-window","receive-packs","laser-support",
                         "repair-field","reuse-drills","screen-field","workshop-flame","front-repair",
                         "launch-repair","smelter-feed","inspect-reserve","repair-delivery","restore-span")
                or prev!=wm.mem.get("active_job",{}).get("name") or not 0<=wm.tick-when<150
                or (math.dist(wm.pos,goal)>12 and not in_transit) or math.dist(wm.pos,stop)>9
                or wm.lag>=2*wm.cfg["reflex"]["lag_caution_ticks"]
                or wm.mode=="normal" and wm.view.get("t",0)>=self.arrived_frame):
            return False
        if job.name not in ("factory","repair-supply","rail-network","launch-repair","launch-window",
                            "receive-packs","mine-kit","ore-supply","repair-field","reuse-drills",
                            "finish-outpost","inspect-reserve","field-repair","laser-support","mobility",
                            "workshop-flame","front-repair","repair-near","frontline","ammunition"):
            return False
        return (prev!=job.name and math.dist(wm.pos,action.expect.get("destination")
                                              or action.expect.get("pos") or wm.pos)>20)


    def crossing_on_lag(self,job,action):
        """Recheck a routine diversion once the mirror has caught up with a verified action."""
        wm=self.wm
        if (action.name!="walk_to" or job.priority>727 or job.exclusive or wm.mode!="caution"
                or wm.lag>=2*wm.cfg["reflex"]["lag_caution_ticks"]
                or not 0<=wm.tick-wm.mem.get("last_verified_tick",-90)<90
                or wm.surface!="nauvis" or wm.mem.get("goal")!="auto" or wm.players or wm.mem.get("shared")
                or wm.me.get("remote_view") or wm.me.get("cursor") or wm.mem.get("expedition")
                or wm.mem.get("cargo") or wm.local.get("sortie") or wm.local.get("staging_raid")
                or wm.tick-wm.mem.get("under_attack",-1200)<1200 or wm.me.get("health",0)<200
                or not wm.complete or not wm.fresh("view","self","world","inv")
                or any(u[1]=="unit" and math.dist(wm.pos,u[2:4])<64 for u in wm.view.get("enemies",()))):
            return False
        prev=wm.mem.get("active_job",{}).get("name")
        return (prev!=job.name and prev in ("launch-repair","launch-window","ore-supply","circuit-feeds",
                    "workshop-flame","front-repair","mobility","rail-network","inspect-reserve","receive-packs",
                    "repair-field","start-coal","reuse-drills","rearm-field","robot-gun",
                    "smelter-feed","repair-delivery","restore-span")
                and job.name in ("ammunition","frontline","mobility","inspect-reserve","field-repair",
                                 "workshop-flame","front-repair","launch-window","ore-supply","silo-stock","receive-packs")
                and math.dist(wm.pos,action.expect.get("destination") or action.expect.get("pos") or wm.pos)>20)

    async def choose(self, jobs):
        self.selected=None
        if self.director:
            self.director.pending=None
            jobs=await self.director.select(jobs)
            if not jobs:
                return
        step=await self._choose(jobs)
        if self.director:
            self.director.selected(step)
        return step

    async def _choose(self, jobs):
        wm = self.wm
        if self.depot and any(j.name==self.depot["job"] and j.ready for j in jobs):
            priority=727 if self.depot["job"] in ("factory","launch-repair","launch-window") else 724
            jobs=[Job("resume-pickup",priority,self.resume_pickup),*jobs]
        for job in self.rank(jobs):
            try:
                action = job.propose()
                if inspect.isawaitable(action):
                    action = await action
            except ValueError as exc:
                # A site/plan error belongs to this job. Keep survival, power and other work available.
                self.defer(job.name, str(exc), 1800)
                continue
            except (NameError,LookupError,AttributeError,TypeError,ArithmeticError) as exc:
                if (job.name not in OPTIONAL or job.exclusive or wm.mem.get("pending")
                        or wm.me.get("cursor") or wm.mem.get("goal")!="auto"
                        or wm.mem.get("shared") or wm.players):
                    raise
                frame=traceback.extract_tb(exc.__traceback__)[-1]
                site=f"{Path(frame.filename).name}:{frame.lineno}"
                kind=type(exc).__name__
                failures=wm.mem.setdefault("proposal_faults",{})
                old=failures.get(job.name,{})
                repeat=(old.get("site")==site and old.get("kind")==kind and
                        0<=wm.tick-old.get("tick",0)<18000)
                count=min(4,old.get("count",0)+1) if repeat else 1
                failures[job.name]=dict(tick=wm.tick,kind=kind,site=site,count=count)
                logging.getLogger(__name__).exception("暂停单项规划 %s",job.name)
                self.defer(job.name,f"单项规划异常 {kind} {site}",900*2**(count-1))
                continue
            if not action:
                if job.exclusive or self.waiting_here(job):
                    return None
                continue
            # Check an interaction before turning it into an approach walk.
            # Reaching a rejected target must never send us across the map again.
            if self.blocked(action):
                self.defer(job.name, f"重复失败 {action.key}", 1800)
                continue
            pickup=action.args.get("item") if action.name=="take" else None
            source=None
            if pickup and job.name=="factory" and isinstance(action.args.get("entity"),int):
                source=dict(item=pickup,unit=action.args["entity"],source=action.expect.get("pos"),minimum=1)
            action = approach(wm, action)
            if action.name in ("place","place_series"):
                from faiThink.skills.egress import outside_before_build
                action = outside_before_build(wm,action) or action
            if action.name=="walk_to" and wm.local.get("walk_failures"):
                from faiThink.planners.waypoints import redirect
                if not (action:=redirect(wm,action)):
                    self.defer(job.name,"同一区域连续无法到达，先处理其他工位",600)
                    continue
            if action.name=="walk_to" and wm.local.get("hot_arc"):
                from faiThink.planners.fire_path import reroute
                if not (action:=reroute(wm,action)):
                    self.defer(job.name,"喷火区暂时无法安全通过，先处理其他工位",300)
                    continue
            if action.name=="walk_to":
                from faiThink.skills.rail_safety import unsafe_stop
                from faiThink.reflex.reflex import returns_to_swarm
                from faiThink.planners.waypoints import interrupted_site
                if interrupted_site(wm,action):
                    self.defer(job.name,"连续两次中断相邻的走位，保留工单并先转到其他区域",900,route=True)
                    continue
                if returns_to_swarm(wm,action):
                    self.defer(job.name,"上次撤离的虫群仍在接近路线，改做安全工位",1200)
                    continue
                if wm.mem.get("corpse"):
                    from faiThink.reflex.rescue import unsafe_departure
                    if unsafe_departure(wm,action):
                        continue
                if unsafe_stop(wm,action):
                    self.defer(job.name,"暂时没有避开运行轨道的落脚点",300)
                    continue
            if self.leaves_active_craft(job,action):
                continue
            if self.reading_site(job,action) or self.crossing_on_lag(job,action):
                return None
            if pickup and action.name=="walk_to":
                action.expect["pickup_item"]=pickup
                if source:
                    action.expect["workshop_source"]=source
            if item:=self.conflicting_pickup(job,action):
                self.visits.clear()
                hold=wm.mem["pickup_detour"]=dict(surface=wm.surface,project=action.project,
                                                   item=item,until=wm.tick+1800)
                self.store.commit(wm.tick,"pickup_detour",hold,wm.mem)
                if action.expect.get("pickup_item")==item:
                    continue
            if self.diverting(job,action) or self.rotating(job,action):
                continue
            if self.repeated_leg(job,action):
                self.defer(job.name,"同一任务重复往返，重新选择路线或取料点",300)
                continue
            if self.noops and self.redundant(job,action):
                continue
            if displaced:=self.interrupted_delivery(job,action):
                self.visits.clear()
                self.defer(displaced,"维修和取料交叉往返，先完成抢修",1800,route=True)
            if self.reversing(job,action):
                previous = self.visits[-1]
                self.visits.clear()
                inspection = action.project if action.expect.get("inspection") else (
                    previous[3] if previous[0] == "factory" and previous[4] else None)
                if job.name == "factory" and inspection in wm.registry.projects:
                    site = wm.registry.projects[inspection]
                    site["inspect_after"] = wm.tick + 3600
                    self.store.commit(wm.tick, "inspection_deferred",
                                      dict(project=inspection, until=site["inspect_after"]), wm.mem)
                    if action.expect.get("inspection"):
                        return None
                else:
                    self.defer(job.name,"两项任务连续往返，先完成另一处工地的操作",1200,route=True)
                    continue
            if self.blocked(action):
                self.defer(job.name, f"重复失败 {action.key}", 1800)
                continue
            blocked=wm.mem.get("blocked_job")
            if blocked==job.name or (blocked and 0<wm.mem.get("deferred",{}).get(blocked,0)<=wm.tick):
                wm.mem.pop("blocked_job", None)
                wm.mem.pop("blocker", None)
            wm.mem.get("deferred", {}).pop(job.name, None)
            previous = wm.mem.get("active_job", {})
            if previous.get("name") != job.name:
                wm.mem["active_job"] = dict(name=job.name, priority=job.priority, at=wm.tick)
                self.store.commit(wm.tick, "switch", dict(previous=previous.get("name"), job=job.name,
                                  priority=job.priority, reason=action.reason, version=wm.mem["plan_version"]))
            wm.mem["active_job"]["last"] = wm.tick
            self.selected=action
            return action
        return None

    def defer(self, name, reason, duration, *, route=False):
        wm = self.wm
        until = wm.tick + duration
        wm.mem.setdefault("deferred", {})[name] = until
        wm.mem["plan_version"] += 1
        wm.mem["blocker"] = reason
        wm.mem["blocked_job"] = name
        record=dict(job=name,reason=reason,until=until)
        if route:
            record["route"]=True
        self.store.commit(wm.tick,"defer",record,wm.mem)

    def blocked(self, step):
        failure = self.wm.mem["failures"].get(step.key)
        cfg = self.wm.cfg["executor"]
        # A previously protected site can become available. Only reconsider
        # a local refusal, not a rejected click or failed server observation.
        if (failure and step.name=="place" and failure.get("failure")=="refused"
                and failure.get("error")=="blocked or protected site"
                and self.wm.complete and self.wm.fresh("world","view")):
            from faiThink.social.ownership import check
            if check(self.wm,step) is None:
                return False
        return bool(failure and failure["count"] >= cfg["retry_limit"] and
                    0 <= self.wm.tick - failure["tick"] < cfg["avoid_ticks"])
