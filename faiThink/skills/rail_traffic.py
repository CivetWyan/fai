"""Bounded traffic observations from train icons. Never infer cargo or a track receipt."""
from math import dist
from statistics import median

from faiThink.skills.base import walk


def track_sample(log,p,tr,stamp):
    """Keep a bounded sample of the two running lines, away from the return loops."""
    if not (tr.get("pos") and p.get("heading") and p.get("origin") and p.get("length")
            and p.get("spacing") and not tr.get("manual")):
        return
    x,y=tr["pos"]
    dx,dy=p["heading"]
    rx,ry=x-p["origin"][0],y-p["origin"][1]
    along,side=rx*dx+ry*dy,ry*dx-rx*dy
    lane=1 if abs(side-p["spacing"])<.25 else -1 if abs(side)<.25 else 0
    if not lane or not 0<=along<=p["length"]:
        return
    if tr.get("state")=="wait_signal":
        value=0
    elif tr.get("state") in ("on_the_path","arrive_signal","arrive_station") and tr.get("speed"):
        value=round(abs(tr["speed"]),2)
    else:
        return
    track=log.setdefault("track",[])
    track.append([stamp,lane,round(along,2),value])
    del track[:-96]
    # An empty drop can take less time than the world map's sample
    # interval. A traversal is a traffic observation only, never a visit.
    prior=log.get("last_lane")
    if prior==lane:
        return
    log["last_lane"]=lane
    if lane==1:
        prev=log.get("outbound")
        if prev and prev<log.get("inbound",0) and 300<=stamp-prev<=108000:
            cycles=log.setdefault("line_cycles",[])
            cycles.append(round((stamp-prev)/60,2))
            del cycles[:-12]
            log["line_cycle_s"]=round(median(cycles),2)
            log["line_sample"]=stamp
        log["outbound"]=stamp
    else:
        log["inbound"]=stamp


def observations(wm,projects,center):
    """Count simultaneous queues near the proposed crossing, never loading time at stations."""
    from collections import defaultdict
    result={}
    queues=defaultdict(set)
    waits=defaultdict(set)
    for p in projects:
        key=p["service"]["load"]
        log=p.get("traffic_log",{})
        sample={}
        for stamp,value in sorted(((log.get("cycle_sample",0),log.get("cycle_s")),
                                   (log.get("line_sample",0),log.get("line_cycle_s"))),key=lambda r:r[0],reverse=True):
            if value and stamp and 0<=wm.tick-stamp<=max(10800,min(36000,180*value)):
                sample["cycle_s"]=value
                break
        dx,dy=p["heading"]
        at=(center[0]-p["origin"][0])*dx+(center[1]-p["origin"][1])*dy
        speeds=[]
        for t,lane,x,speed in log.get("track",()):
            if not 0<=wm.tick-t<=10800:
                continue
            upstream=(at-x)*lane
            if speed==0 and 0<=upstream<=72:
                bucket=(t,dx*lane,dy*lane)
                queues[bucket].add(p["train_id"])
                waits[key].add(bucket)
            elif 1<=speed<=300 and abs(upstream)<=24:
                speeds.append(speed)
        if len(speeds)>=3:
            sample["speed_kmh"]=median(speeds)
        if sample:
            result[key]=sample
    for key,keys in waits.items():
        result.setdefault(key,{})["queue"]=max(len(queues[k]) for k in keys)
    return result


def observe(wm,p,tr):
    stamp=wm.frames["world"].get("t",wm.tick)
    if not 0<=wm.tick-stamp<=600 or stamp<p.get("auto_tick",0):
        return
    log=p.setdefault("traffic_log",{})
    if stamp<=log.get("tick",-1):
        return
    stop=tr.get("station") if tr.get("state")=="wait_station" else None
    previous=log.get("tick",stamp)
    log.update(tick=stamp)
    if stamp-previous>480:
        log["partial"]=True
        for key in ("last_lane","inbound","outbound","waiting"):
            log.pop(key,None)
    track_sample(log,p,tr,stamp)
    # A station can be observed on successive laps without the intermediate
    # stop being sampled. Once the train has left, count the next arrival
    # as a new visit and never merge multiple laps into a single duration.
    if tr.get("state") in ("on_the_path","arrive_station","wait_signal","arrive_signal"):
        log.pop("last_stop",None)
    if stop in p["names"]:
        role=("load","drop","fuel")[p["names"].index(stop)]
        if role!=log.get("last_stop"):
            log.update(last_stop=role,arrived=stamp)
            totals=log.setdefault("arrivals",{})
            totals[role]=totals.get(role,0)+1
            if role=="load":
                first=log.get("lap")
                if first is not None and log.get("unloaded_at",0)>first and not log.get("partial"):
                    duration=(stamp-first)/60
                    if 5<=duration<=1800:
                        samples=log.setdefault("cycles",[])
                        samples.append(round(duration,2))
                        del samples[:-12]
                        log.update(cycle_s=round(median(samples),2),cycle_sample=stamp)
                log.update(lap=stamp,partial=False)
            elif role=="drop":
                if log.get("unloaded_at",0)>log.get("lap",0):
                    log["partial"]=True
                log["unloaded_at"]=stamp
    # A queue is measured per signal, not from loading time or manual stops.
    if tr.get("state")=="wait_signal":
        log.setdefault("waiting",stamp)
        log["longest_wait_s"]=max(log.get("longest_wait_s",0),round((stamp-log["waiting"])/60,2))
    else:
        log.pop("waiting",None)


def approach(wm,p,tr):
    """Follow one short approach to the platform. Do not turn away at the next waypoint."""
    target=p["outlet"]
    if (tr.get("manual") or p.get("interrupted") or p.get("produced_tick")
            or wm.visible(target) and dist(wm.pos,target)<12):
        return
    distance=dist(wm.pos,target)
    trip=p.get("delivery_trip",{})
    if wm.tick<trip.get("until",0):
        if distance<trip["best"]-3:
            trip.update(best=distance,progress=wm.tick)
        if not 0<=wm.tick-trip["progress"]<780:
            return
    else:
        if (wm.tick<trip.get("retry",0) or distance>172 or
                p["names"][0] not in p.get("visits",{}) or
                tr.get("station") not in p["names"][:2] and tr.get("going_to")!=p["names"][1]):
            return
        log=p.get("traffic_log",{})
        if (tr.get("station")==p["names"][0] and log.get("last_stop")=="load"
                and wm.tick-log["arrived"]+distance*9<1740):
            # A just-arrived locomotive may spend up to 30s loading.
            # Keep building until the approach can coincide with its return.
            return
        p["delivery_trip"]=dict(until=wm.tick+1950,retry=wm.tick+6300,best=distance,progress=wm.tick)
    return walk(wm,target,"初次验收双线到站货物与出料带",5,p["id"])
