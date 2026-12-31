"""Build and site non-recipe layouts using the same tiles and blueprint encoder as fb.design."""
import base64
from collections import Counter, defaultdict
import json
import math
import zlib

import geo
import heating
import industry as I
import integrity
import layout
import orient
import plan
import terrain


def encode(bp):
    return "0"+base64.b64encode(zlib.compress(json.dumps({"blueprint":bp},ensure_ascii=False,separators=(",",":")).encode("utf-8"),9)).decode()


def decode(value):
    return json.loads(zlib.decompress(base64.b64decode(value[1:])))["blueprint"]


def tiles(e):
    return geo.tiles(dict(n=e["item"], x=e["x"], y=e["y"], d=I.DIR.get(e.get("direction"), e.get("direction",0))))


def bounds(cells):
    if not cells:
        return None
    xs,ys=zip(*cells)
    return [min(xs),min(ys),max(xs)+1,max(ys)+1]


class Yard(layout.Build):
    def port(self, kind, item, tile, *, step=None, flow=None, fluid=False, note="", **values):
        if tuple(tile) not in self.occ:
            raise ValueError(f"{item} 的接点没有实体 {tile}")
        q = dict(kind=kind,item=item,belt_tile=list(tile),note=note,**values)
        if step is not None:
            q["feed_from"] = [x+y for x,y in zip(tile, step)]
        if flow is not None:
            q["flow"]=flow
        if fluid:
            q["fluid"]=True
        self.ports.append(q)
        return q

    def pipe(self,x,y):
        if (x,y) not in self.occ:
            return self.add("pipe",x,y)
        i=self.occ[x,y]
        if self.ents[i]["name"]!="pipe":
            raise ValueError(f"管道被占用 {(x,y)}")
        return i

    def connect(self):
        """Power every producer and consumer, including generators and accumulators.

        Build a connected set of ordinary poles, reserving the item handoff tiles.
        A long gap uses the same reach-limited search as conventional lines.
        """
        targets = {i for i,e in enumerate(self.ents)
                   if integrity.needs_power(e["name"]) or geo.etype(e["name"]) in
                   ("generator","solar-panel","accumulator","fusion-reactor","fusion-generator","lab","beacon")
                   or I.ENERGY.get(e["name"],{}).get("active_kw")}
        if not targets:
            return
        keep = {tuple(q["feed_from"]) for q in self.ports if q.get("feed_from")}
        for q in self.ports:
            if q["kind"]=="output" and q.get("flow") in geo.VEC:
                keep.add(tuple(a+b for a,b in zip(q["belt_tile"],geo.VEC[q["flow"]])))
        for e in self.ents:
            if geo.etype(e["name"])=="inserter":
                keep.update(geo.inserter_ends(dict(n=e["name"],x=e["x"],y=e["y"],d=e["d"])))
        x0,y0,x1,y1=bounds(self.occ)
        def available(t):
            return (t not in self.occ and t not in keep and t not in getattr(self,'forbid',())
                    and x0-2<=t[0]<x1+2 and y0-2<=t[1]<y1+2)

        poles,degree={},Counter()
        def add(t, parent=None):
            idx = self.add("small-electric-pole",*t)
            poles[idx]=(*t,"small-electric-pole")
            if parent is not None:
                self.wires.append((parent,idx))
                degree[parent]+=1
                degree[idx]+=1
            tx,ty=t
            for x in range(tx-2,tx+3):
                for y in range(ty-2,ty+3):
                    targets.discard(self.occ.get((x,y)))
            return idx

        # Prefer coverage of several machines to a pole at the end of each one.
        while targets:
            i = min(targets)
            e = self.ents[i]
            w,h=geo.size(e["name"],e["d"])
            ends=[(x,y) for x in range(e["tx"]-2,e["tx"]+w+2)
                  for y in range(e["ty"]-2,e["ty"]+h+2) if available((x,y))]
            if not ends:
                raise ValueError(f"{e['name']} 附近无电杆位置")
            def key(t):
                x,y=t
                hits=len({self.occ.get((u,v)) for u in range(x-2,x+3) for v in range(y-2,y+3)} & targets)
                distance=(x+.5-e["x"])**2+(y+.5-e["y"])**2
                return -hits, distance, y, x
            ends.sort(key=key)
            if not poles:
                add(ends[0])
                continue
            sources=[(k,x,y) for k,(x,y,_) in poles.items() if degree[k]<5]
            for end in ends:
                x,y=end
                d,idx=min(((x-u)**2+(y-v)**2,j) for j,u,v in sources)
                if d<=7.5**2:
                    add(end,idx)
                    break
            else:
                route=integrity._relay_path(poles,degree,ends,available)
                if not route:
                    raise ValueError("电网找不到可用的中继路径")
                start,way=route
                for cell in way:
                    start=add(cell,start)

    def finish(self, label, planet, researched=None, origin=(0,0), area=None, *, flow="south", auto_heat=False):
        is_space = planet=="space-platform"
        if not self.ents:
            raise ValueError("项目没有实体")
        if not is_space:
            self.connect()
        p=dict(target=label,per_min=1,planet=planet,stages=[],base_inputs={},researched=researched)
        if planet=="fulgora" and any(geo.etype(e['name'])=='lightning-attractor' for e in self.ents):
            p["dedicated_lightning"]=True
        p["route_heat"]=auto_heat
        d=layout.finish(self,p,[])
        issues=[]
        for n in d["notes"]:
            if n.startswith("电网检查失败"):
                issues.append(I.issue("grid",n))
        recipes=sorted({e["recipe"] for e in self.ents if e.get("recipe")})
        materials=I.count_materials(d["place"])
        locked=I.validate_technology(materials, recipes, researched)
        if locked:
            issues.append(I.issue("research","当前未解锁所需的设备或配方。",required=locked))
        for name in sorted({e['name'] for e in self.ents}):
            conditions = I.EQUIPMENT.get(name,{}).get("surface_conditions") or geo.GD["surface_conditions"].get(name)
            reasons = plan.surface_ok(conditions,planet)
            if reasons:
                issues.append(I.issue("surface",f"当前地表不支持 {name}",details=reasons))
        for recipe in recipes:
            reasons=plan.surface_ok(plan.SURF.get('recipes',{}).get(recipe), planet)
            if reasons:
                issues.append(I.issue("surface",f"当前地表不支持 {recipe}",details=reasons))
        for port in self.ports:
            if tuple(port.get("feed_from",())) in self.occ:
                issues.append(I.issue("access",f"{port['item']} 的接口被占用",tile=port["feed_from"]))
        origin=I.coord(origin)
        receiver=any(e['name'] in ('cargo-landing-pad','cargo-bay') for e in self.ents)
        if receiver and area is None and any(v%2 for v in origin):
            # The engine applies build_grid_size=2 to receiver entities.
            origin=[v+v%2 for v in origin]
            issues.append(I.issue("grid_snap","着陆舱已按两格网格对齐，请按返回坐标施工。","info",origin=origin))
        if flow not in I.DIR:
            raise ValueError("不支持的布局方向")
        side=dict(south="east",west="south",north="west",east="north")[flow]
        if area is not None:
            import survey
            area=survey.normalize(area)
            if area.get("truncated"):
                issues.append(I.issue("incomplete","地形快照中实体未列全。"))
            if area.get("surface") in I.resources.LOCAL and area["surface"]!=planet:
                issues.append(I.issue("surface","地表与指定星球不符。"))
            mask=terrain.parse(area)
            fit=terrain.place(d,mask) if mask else None
            if not fit:
                issues.append(I.issue("area","区域无法容纳全部设备和接口。"))
            else:
                _,flow,side,origin=fit
        if planet=="aquilo":
            missing=cold_entities(self)
            if missing:
                issues.append(I.issue("frozen","仍需接入供热，未加热的设备会冻结。","warning",counts=missing))
            if d.get('heat_inlets'):
                issues.append(I.issue("heat_external","预留热管入口需连接外部热源。","warning"))
        orient.apply(orient.Frame(flow,side,origin),d)
        for e in d["place"]:
            e["direction"]=I.DIRNAME[e["direction"]]
        for q in d["ports"]:
            if "flow" in q:
                q["flow"]=I.DIRNAME[q["flow"]]
        occupied={pt for e in d["place"] for pt in tiles(e)}
        d["footprint"]=bounds(occupied)
        x0,y0,x1,y1=d["footprint"]
        d["size"]=[x1-x0,y1-y0]
        d["origin"]=list(origin)
        d["materials"]=materials
        if area is not None:
            d["clear"]=terrain.to_clear(area,d)
            issues+=survey.check_ports(d,area)
        bp=decode(d["blueprint"])
        bp["label"]="faiBuild · "+label
        if planet=="aquilo":
            foundation=sorted(occupied)
            d["ground"]=dict(paving="concrete",tiles=[list(t) for t in foundation],count=len(foundation),
                             note="已铺地面可复用。氨海格需先铺冰平台，再铺混凝土。")
            materials["concrete"]=len(foundation)
            bp["tiles"]=[dict(name="concrete",position=dict(x=x-origin[0],y=y-origin[1])) for x,y in foundation]
        if is_space:
            # Rectangular foundation for an extension. Placement requires a
            # free edge of a connected platform, never an independent island.
            foundation=[(x,y) for y in range(y0,y1) for x in range(x0,x1)]
            bp["tiles"]=[dict(name="space-platform-foundation",position=dict(x=x-origin[0],y=y-origin[1])) for x,y in foundation]
            materials["space-platform-foundation"]=len(foundation)
            d["tiles"]=[list(t) for t in foundation]
            if area is not None and not set(foundation)<=mask:
                issues.append(I.issue("foundation","平台扩建地板超出给定区域。"))
        d["blueprint"]=encode(bp)
        d["validation"]=I.validation(issues)
        if not d["validation"]["ok"]:
            d["place"]=[]
            d["ports"]=[]
            d["blueprint"]=""
        return d


def cold_entities(b):
    warm={t for t,i in b.occ.items() if b.ents[i]['name'] in ('heat-pipe','nuclear-reactor','heating-tower','heat-exchanger')}
    covered={b.occ.get((x+dx,y+dy)) for x,y in warm for dx,dy in heating.ADJACENT}
    return dict(Counter(e["name"] for i,e in enumerate(b.ents)
                        if i not in covered and I.ENERGY.get(e['name'],{}).get('heat_kw')))
