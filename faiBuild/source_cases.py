"""Small reproducible survey fixtures. Coordinates are local to prepared game plots."""
import resource_site as S

def cases():
    cfg={}
    for world,p in sorted(S.WORLD.items()):
        for name in sorted(p["resources"])+["shore"]:
            node=p["resources"].get(name)
            area=dict(surface=world,origin=[-16,-13],rows=["."*32]*26)
            if node:
                item=node["products"][0]
                solid=node["category"]!="basic-fluid"
                tiles=([[x,y,500+13*(x+8)+17*(y+5)]for x in range(-8,9)for y in range(-5,6)]
                    if solid else [[-6,-1,301211],[5,3,215728],[3,-6,107725]])
                area.update(resources=[dict(name=name,tiles=tiles)])
                if solid:
                    # Preserve a cliff and a second patch near the preferred outlet.
                    area["rows"][14]="."*27+"^^"+"."*3
                    if world=="nauvis"and item=="iron-ore":
                        area["resources"].append(dict(name="copper-ore",tiles=[[8,6,339],[9,6,211]]))
                    goal={"tungsten-ore":125,"iron-ore":175,"scrap":340,"uranium-ore":44}.get(item,96)
                else:goal=108 if item in ("fluorine","lithium-brine") else 850
            else:
                item=next(iter(p["tiles"].values()))
                area.update(rows=["~"*32]*6+["."*32]*20,liquids={item:[[x,y]for x in range(-16,16)for y in range(-13,-7)]})
                goal=2400
            params=dict(kind="extract",planet=world,item=item,per_min=goal,horizon_min=60,area=area)
            if node:params["productivity_pct"]=20
            if item in ("iron-ore","uranium-ore","scrap","copper-ore"):params["machine"]="electric-mining-drill"
            if item in ("uranium-ore","iron-ore","crude-oil","heavy-oil","lithium-brine","tungsten-ore","water"):
                area.update(outputs=[dict(tile=[11,4],item=item,dir="east")])
            if item=="uranium-ore":area.update(inputs=[dict(tile=[-11,0],item="sulfuric-acid",dir="east")])
            cfg[world+"_"+item.replace("-","_")]=params
    return cfg
