"""Measure player inactivity and action gaps from independent journal signals."""
from math import dist


def alternating_route(legs):
    """Five walking targets return to the same two jobs despite drifting waypoints."""
    if len(legs)!=5:
        return False
    stops,goals=zip(*legs)
    # A turret and the damaged building behind it can be only 15 tiles
    # apart. Require a closer repeat when distinguishing two nearby sites.
    gap=dist(goals[0],goals[1])
    if (gap<8 or any(dist(goal,goals[i%2])>min(5,.18*gap) for i,goal in enumerate(goals[2:]))):
        return False
    lengths=[dist(a,b) for a,b in zip(stops,stops[1:])]
    return (min(lengths)>=8 and dist(stops[0],stops[-1])<.24*sum(lengths)
            and all(dist(stops[i],stops[i+2])<.65*max(lengths[i:i+2]) for i in range(3)))


def alternating_errands(legs):
    """One fixed worksite alternates with shifting approaches to the same other project."""
    if len(legs)!=5:
        return False
    stops,goals,projects=zip(*legs)
    if (not all(projects) or projects[0]==projects[1]
            or any(p!=projects[i%2] for i,p in enumerate(projects))):
        return False
    lengths=[dist(a,b) for a,b in zip(stops,stops[1:])]
    travel=sum(lengths)
    if (min(lengths)<18 or dist(stops[0],stops[-1])>.17*travel
            or any(dist(stops[i],stops[i+2])>.58*min(lengths[i:i+2]) for i in range(3))):
        return False
    # A fixed endpoint on one side and a repeated reversal in the other
    # direction distinguish a missed delivery from two linear work fronts.
    spreads=[max(dist(a,b) for a in side for b in side) for side in (goals[::2],goals[1::2])]
    return min(spreads)<=1 and max(spreads)<=min(22,.55*min(lengths)) and all(
        dist(goals[i],goals[i+1])>=30 for i in range(4))


def rotating_route(legs):
    """Spot three or four recurring errands even when approach positions drift."""
    for size in (3,4):
        if len(legs)<2*size+1:
            continue
        lap=legs[-(2*size+1):]
        if len({project for _,_,project in lap})<3:
            continue
        length=sum(dist(a[0],b[0]) for a,b in zip(lap,lap[1:]))
        if not (length>16*size and dist(lap[0][0],lap[-1][0])<min(18,.18*length)):
            continue
        if all(a[2] and a[2]==b[2] and dist(a[0],b[0])<=14 and dist(a[1],b[1])<=10
               for a,b in zip(lap,lap[size:])):
            return size
    return 0


def abandoned_approach(leg,next_leg):
    """Observe a change of direction well before arrival. It may be a legitimate interruption."""
    tick,stop,goal,project=leg
    now,point,other,following=next_leg
    if (not project or not following or project==following or not 0<=now-tick<1800
            or dist(stop,goal)<24 or dist(other,goal)<48):
        return
    length=dist(point,stop)
    lost=dist(point,goal)-dist(stop,goal)
    if length<16 or lost<.65*length or dist(point,other)>dist(stop,other)-.45*length:
        return
    return dict(tick=now,project=project,next=following,away=round(lost,1))


def repeated_diversion(legs):
    """Three reversals without a delivery, including interruptions by different projects."""
    if len(legs)<4 or len(legs)>48:
        return
    end=legs[-1][0]
    reversals=[]
    for i in range(len(legs)-1,0,-1):
        if not 0<=end-legs[i-1][0]<4200:
            break
        if turn:=abandoned_approach(legs[i-1],legs[i]):
            reversals.append((i,turn))
            if len(reversals)==3:
                break
    if len(reversals)<3 or reversals[0][0]!=len(legs)-1:
        return
    last=legs[-1]
    if not any(legs[i-1][3]==last[3] and dist(legs[i-1][2],last[2])<=10
               for i,_ in reversals[1:]):
        return
    start=reversals[-1][0]-1
    return dict(start=legs[start][0],end=end,project=last[3],legs=len(legs)-start,
                away=round(sum(r["away"] for _,r in reversals),1))


def long_return(legs):
    """Two multi-waypoint walks return to the starting area with no work in between."""
    if len(legs)<6:
        return
    cut=len(legs)-1
    while cut and legs[cut-1][3]==legs[-1][3]:
        cut-=1
    if cut<3 or len(legs)-cut<3:
        return
    start=cut-1
    while start and legs[start-1][3]==legs[cut-1][3]:
        start-=1
    if cut-start<3 or not legs[start][3] or not legs[cut][3]:
        return
    a,turn,b=legs[start],legs[cut-1],legs[-1]
    if not 0<=b[0]-a[0]<14400:
        return
    outward=dist(a[1],turn[1])
    inward=dist(turn[1],b[1])
    # Require that the original destination remained far away, excluding
    # completed inspections, parallel errands and short local corrections.
    if (min(outward,inward)<68 or dist(turn[1],turn[2])<22 or
            dist(a[1],b[1])>.32*max(outward,inward) or
            dist(turn[1],a[2])>dist(a[1],a[2])-48 or dist(b[1],turn[2])<outward):
        return
    return dict(start=a[0],end=b[0],projects=[a[3],b[3]],legs=len(legs)-start,
                tiles=round(outward+inward,1),turn=turn[1])


class Continuity:
    """A position sample can show a long stop, never prove a player was AFK."""
    def __init__(self):
        self.anchor = self.last = self.since = self.action = None
        self.surface = None
        self.maximum = self.gap = self.samples = self.breaks = 0
        self.spans = []
        self.longest_stop = None
        self.cycles = []
        self.rotations = []
        self.approaches = []
        self.diversions = []
        self.repeated = []
        self.returns = []
        self.redirected = []
        self.travel = []
        self.retries = []
        self.failed = {}
        self.pending = None
        self.count = self.sampled = 0
        self.previous_sample = None
        self.work = {}
        self.walk_series = None
        self.longest_travel = None
        self.walk_only = []

    def close_walks(self):
        run,self.walk_series=self.walk_series,None
        if not run:
            return
        run["seconds"]=round((run["end"]-run["start"])/60,1)
        if not self.longest_travel or run["seconds"]>self.longest_travel["seconds"]:
            self.longest_travel=run
        if run["seconds"]>=45 and run["legs"]>=4:
            self.walk_only.append(run)

    def count_walk(self,tick,step,entry):
        """A verified retreat should not hide a cycle of failed approaches."""
        if not step or step.get("name")!="walk_to":
            if entry.get("verified"):
                self.close_walks()
            return
        start=entry.get("sent_tick",tick)
        if self.walk_series and not 0<=start-self.walk_series["end"]<2400:
            self.close_walks()
        if not self.walk_series:
            self.walk_series=dict(start=start,legs=0,interruptions=0,retreats=0,projects=[])
        run=self.walk_series
        run.update(end=tick,legs=run["legs"]+1)
        run["interruptions"]+=entry.get("failure")=="interrupted"
        run["retreats"]+=step.get("project")=="reflex"
        if (name:=step.get("project")) and name not in run["projects"] and len(run["projects"])<8:
            run["projects"].append(name)

    def end(self):
        if self.last is not None:
            elapsed = self.last-self.since
            if elapsed>self.maximum or elapsed>=60*60:
                span=dict(start=self.since,end=self.last,seconds=round(elapsed/60,1),
                          surface=self.surface,pos=self.anchor,verified=self.sampled,observed_work=self.work)
                if elapsed>self.maximum:
                    self.maximum=elapsed
                    self.longest_stop=span
                if elapsed>=60*60:
                    self.spans.append(span)
            if self.action is not None:
                self.gap = max(self.gap,self.last-self.action)
        self.last = self.action = self.anchor = None
        self.count = 0
        self.previous_sample = None
        self.work = {}

    def track_travel(self,tick,kind,entry):
        if kind=="intent" and not entry.get("control"):
            self.pending=entry.get("step")
        elif kind in ("start","stop") or (kind in ("snapshot","activity") and
                (entry.get("paused") or entry.get("mode")=="blind" or entry.get("hp")==0)):
            self.pending=None
            self.close_walks()
            self.travel.clear()
            self.approaches.clear()
        elif kind=="result" and not entry.get("control"):
            step,self.pending=self.pending,None
            self.count_walk(tick,step,entry)
            expect=(step or {}).get("expect",{})
            if (not step or step.get("name")!="walk_to" or not entry.get("verified")
                    or not expect.get("pos")):
                self.travel.clear()
                self.approaches.clear()
                return
            leg=(tick,expect["pos"],expect.get("destination") or expect["pos"],step.get("project"))
            if self.approaches and (turn:=abandoned_approach(self.approaches[-1],leg)):
                self.diversions.append(turn)
            self.approaches=(self.approaches+[leg])[-12:]
            if repeat:=repeated_diversion(self.approaches):
                self.repeated.append(repeat)
                self.approaches=[leg]
            self.travel.append(leg)
            self.travel=[v for v in self.travel[-48:] if 0<=tick-v[0]<14400]
            if turn:=long_return(self.travel):
                self.returns.append(turn)
                self.travel.clear()
                return
            recent=[v for v in self.travel[-9:] if tick-v[0]<5400]
            pair=recent[-5:]
            if (alternating_route([(r[1],r[2]) for r in pair])
                    or alternating_errands([(r[1],r[2],r[3]) for r in pair])):
                self.cycles.append(dict(start=pair[0][0],end=tick,
                                        projects=[v[3] for v in pair],goals=[r[2] for r in pair[:2]]))
                self.travel.clear()
            elif n:=rotating_route([(r[1],r[2],r[3]) for r in recent]):
                loop=self.travel[-(2*n+1):]
                self.rotations.append(dict(start=loop[0][0],end=tick,projects=[v[3] for v in loop[:n]],
                                           goals=[v[2] for v in loop[:n]]))
                self.travel.clear()

    def track_retries(self,tick,kind,entry):
        """Include failed interactions separated by successful evasive walks."""
        if kind in ("start","stop") or (kind in ("snapshot","activity") and (
                entry.get("paused") or entry.get("mode")=="blind" or entry.get("hp")==0)):
            self.failed.clear()
            return
        if kind!="result" or entry.get("control") or not (key:=entry.get("key")):
            return
        self.failed={k:v for k,v in self.failed.items() if 0<=tick-v["end"]<=2700}
        if entry.get("verified"):
            if (run:=self.failed.pop(key,None)) and run["attempts"]>=3:
                run["verified_at"]=tick
            return
        run=self.failed.setdefault(key,dict(key=key,start=entry.get("sent_tick",tick),attempts=0))
        run.update(end=tick,attempts=run["attempts"]+1,last_failure=entry.get("failure"))
        if run["attempts"]==3:
            self.retries.append(run)

    def add(self, tick, kind, entry):
        self.track_retries(tick,kind,entry)
        self.track_travel(tick,kind,entry)
        # A proposed fifth leg can be suppressed before it generates an
        # intent. Keep these interventions apart from completed walk loops.
        if (kind in ("repeated_walk","inspection_deferred") or kind=="defer" and (
                entry.get("route") or entry.get("reason","").startswith(
                    ("两项任务连续往返","维修和取料交叉往返","三处工地反复折返","让在途工单先抵达现场")))):
            self.redirected.append(dict(tick=tick,kind=kind,**{k:entry[k] for k in
                ("job","project","reason","until","start","end") if k in entry}))
        if kind=="result" and entry.get("verified") and not entry.get("control"):
            if self.last is not None and self.last <= tick <= self.last+2400:
                self.gap = max(self.gap,tick-self.action)
                self.action = tick
                self.count += 1
        if kind not in ("start","snapshot","activity","stop"):
            return
        pos=entry.get("pos")
        if (not pos or entry.get("paused") or entry.get("mode")=="blind"
                or entry.get("hp")==0):
            self.end()
            return
        if self.last is not None:
            if kind=="start" or tick-self.last>2400 or tick<self.last or entry.get("surface")!=self.surface:
                self.breaks+=1
                self.end()
            elif dist(self.anchor,pos)>2:
                # Preserve the action gap across ordinary movement.
                previous=self.action
                self.end()
                self.action=previous
        if self.last is None:
            self.anchor=pos
            self.surface=entry.get("surface")
            self.since=tick
            if self.action is None:
                self.action=tick
        if kind=="activity":
            prior=self.previous_sample
            if prior is not None:
                before=prior.get("mining")
                now=entry.get("mining")
                if before and now and before[0]==now[0] and now[1]>before[1]:
                    item="mined:"+now[0]
                    self.work[item]=self.work.get(item,0)+now[1]-before[1]
                for recipe,n in prior.get("queue",{}).items():
                    left=entry.get("queue",{}).get(recipe,0)
                    if left<n:
                        name="queue_reduced:"+recipe
                        self.work[name]=self.work.get(name,0)+n-left
            self.previous_sample=entry
        self.sampled=self.count
        self.last=tick
        self.samples+=1
        if kind=="stop":
            self.end()

    def result(self):
        self.end()
        self.close_walks()
        return dict(samples=self.samples,observation_breaks=self.breaks,
                    longest_walk_series=self.longest_travel,walk_only_45s=self.walk_only,
                    longest_stationary_s=round(self.maximum/60,1) if self.samples else None,
                    longest_stationary=self.longest_stop,
                    longest_unverified_s=round(self.gap/60,1) if self.samples else None,
                    stationary_60s=self.spans,alternating_walks=self.cycles,rotating_walks=self.rotations,
                    long_returns=self.returns,redirected_walks=self.redirected,repeated_failures=self.retries,
                    diverted_approaches=self.diversions,repeated_diversions=self.repeated)
