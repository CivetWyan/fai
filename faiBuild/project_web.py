"""Examples and geometry for the local project workbench. No game write path."""
import gzip
import json
import math
from pathlib import Path

import geo
import industry as I
import projects
import yard
import survey


def examples():
    cases=[]
    def add(key,group,label,kind,**params):
        cases.append(dict(id=key,group=group,label=label,request=dict(kind=kind,**params)))
    add("fulgora","行星生产","雷神星 · 电磁科技包","line",planet="fulgora",item="electromagnetic-science-pack",per_min=45)
    add("scrap","行星生产","雷神星 · 十二路废料分选","scrap",planet="fulgora",per_min=900)
    for key,title,n,r in (
        ("oil","轻油","light-oil",600),("acid","硫酸","sulfuric-acid",60),("plate","钬板","holmium-plate",20),
        ("electro","电解液","electrolyte",300),("super","超导体","superconductor",20),("rocket","火箭燃料","rocket-fuel",5),
        ("battery","电池","battery",4),("em","电磁科技包","electromagnetic-science-pack",6),("solution","钬溶液","holmium-solution",90)):
        add("sea-"+key,"废料联产","雷神星 · 从废料到"+title,"reclaim",planet="fulgora",item=n,per_min=r,reserve_pct=20)
    add("sea-pair","废料联产","雷神星 · 两组独立制轻油","reclaim",planet="fulgora",item="light-oil",per_min=1200)
    for name,title,world,it,n,opt in [
        ("coal","新地星 · 锅炉与红瓶","nauvis","automation-science-pack",30,dict(first_fill="auto")),
        ("day","新地星 · 太阳能与红瓶","nauvis","automation-science-pack",30,dict(mode="solar",first_fill="auto")),
        ("core","新地星 · 裂变与绿电路","nauvis","electronic-circuit",120,dict(mode="fission",first_fill="auto")),
        ("loop","新地星 · 聚变与绿电路","nauvis","electronic-circuit",120,dict(mode="fusion",first_fill="auto")),
        ("tungsten","祝融星 · 蒸汽发电与钨板","vulcanus","tungsten-plate",20,{}),
        ("jet","祝融星 · 发电、引油与火箭燃料","vulcanus","rocket-fuel",18,
         dict(production="chemistry",options=dict(mode="cycle",auto_prime=True,water_limit=180))),
        ("li","玄冥星 · 供热塔与锂","aquilo","lithium",10,{}),
        ("nuclear","玄冥星 · 裂变供热与锂","aquilo","lithium",10,dict(mode="fission")),
        ("farm","句芒星 · 果实发电与铜板","gleba","copper-plate",330,dict(first_fill={"yumako":60,"jellynut":15})),
        ("storm","雷神星 · 雷电与钬板","fulgora","holmium-plate",20,{}),
        ("sea-ice","雷神星 · 雷电与废料制水","fulgora","water",300,dict(production="reclaim")),
        ("sea-plate","雷神星 · 雷电与废料制钬板","fulgora","holmium-plate",20,dict(production="reclaim")),
    ]:add("powered-"+name,"发电与生产",title,"powered",planet=world,item=it,per_min=n,**opt)
    add("sea-control","废料联产","雷神星 · 电磁科技包无库存控制对照","reclaim",
        planet="fulgora",item="electromagnetic-science-pack",per_min=6,regulate=False)
    add("sea-limited","废料联产","雷神星 · 低速电磁科技包","reclaim",
        planet="fulgora",item="electromagnetic-science-pack",per_min=5)
    add("pair-review","行星生产","句芒星 · 电磁工厂并联对照","steady",planet="gleba",item="processing-unit",per_min=40,
        equipment={"electromagnetic-plant":10},margin_pct=4,adaptive=False,sample_case="screened-screenredHalf",
        area={"origin":[110,210],"surface":"gleba","rows":["."*320]*225})
    add("island-launch","行星生产","雷神星 · 小岛发射单元","island",planet="fulgora",launches_per_min=.08,
        robots=24,buffer_min=3,reserve_pct=20)
    add("salvage","行星生产","雷神星 · 库存与余料回收","salvage",planet="fulgora",per_min=600,buffer_min=4,
        stock={"processing-unit":100,"low-density-structure":100,"holmium-ore":200})
    add("island","行星生产","雷神星 · 小岛拆废料制水","district",planet="fulgora",item="water",per_min=300,
        area={"origin":[-13,-13],"rows":["~~~~"+"."*19+"~~~"]*2+["."*25+"~"]*5+["."*24+"~~"]*19})
    add("chemistry","行星生产","祝融星 · 煤液化与冷启动","chemistry",planet="vulcanus",item="plastic-bar",per_min=30,mode="auto",seed_stock=0)
    add("auto-primer","行星生产","祝融星 · 自动引油做塑料","chemistry",planet="vulcanus",item="plastic-bar",per_min=60,mode="cycle",auto_prime=True)
    add("auto-jet","行星生产","祝融星 · 自动引油做火箭燃料","chemistry",planet="vulcanus",item="rocket-fuel",per_min=18,mode="cycle",auto_prime=True)
    add("tank-limit","行星生产","祝融星 · 冷凝水位控制","chemistry",planet="vulcanus",item="solid-fuel",per_min=120,mode="cycle",auto_prime=True,outlet_tanks=True,water_limit=180,flow="east")
    for key,label,item,n,f in (("tank-gas","石油气","petroleum-gas",1800,"south"),("tank-lube","润滑油三罐分流","lubricant",90,"west"),
                               ("tank-jet","火箭燃料","rocket-fuel",18,"north"),("tank-solid","固体燃料","solid-fuel",120,"east")):
        add(key,"行星生产","祝融星 · "+label+"与出口储罐","chemistry",planet="vulcanus",item=item,per_min=n,
            mode="cycle",auto_prime=True,outlet_tanks=True,flow=f)
    for key,label,item,n in (("pair-blue","蓝电路","processing-unit",21),("pair-thin","轻质材料","low-density-structure",26),
                             ("pair-up","进口电磁工厂制蓝电路","processing-unit",40),("pair-copper","铜板","copper-plate",600)):
        opts={"equipment":{"electromagnetic-plant":10},"margin_pct":4}if key=="pair-up"else{"margin_pct":5}
        add(key,"行星生产","句芒星 · 并联"+label,"steady",planet="gleba",item=item,per_min=n,**opts,
            area={"origin":[110,210],"surface":"gleba","rows":["."*320]*225})
    add("steady-chips","行星生产","句芒星 · 按实收扩产蓝电路","steady",planet="gleba",item="processing-unit",per_min=21,margin_pct=5)
    add("steady-em","行星生产","句芒星 · 实测进口电磁工厂","steady",planet="gleba",item="processing-unit",per_min=20,margin_pct=4,equipment={"electromagnetic-plant":5})
    add("steady-lds","行星生产","句芒星 · 按实收扩产轻质材料","steady",planet="gleba",item="low-density-structure",per_min=26,margin_pct=5)
    add("gleba","行星生产","句芒星 · 农业科技包","line",planet="gleba",item="agricultural-science-pack",per_min=20)
    add("gleba-ore","行星生产","句芒星 · 铜矿回流","line",planet="gleba",item="copper-ore",per_min=840)
    add("gleba-plates","行星生产","句芒星 · 铜矿与冶炼","line",planet="gleba",item="copper-plate",per_min=600)
    add("aquilo","行星生产","玄冥星 · 锂与供热","line",planet="aquilo",item="lithium",per_min=10)
    for item,label,n in [("cryogenic-science-pack","低温科技包",10),("ice-platform","冰平台",4),
                         ("rocket-fuel","氨制火箭燃料",3),("fusion-power-cell","聚变燃料电池",5),
                         ("quantum-processor","量子处理器",3),("foundation","地基",2),
                         ("cryogenic-plant","首批低温工厂",1),("lithium-plate","锂板",15),
                         ("fusion-reactor","聚变反应堆",.048),("fusion-generator","聚变发电机",.24)]:
        add("cold-"+item,"玄冥星工区","自供热 · "+label,"cold",planet="aquilo",item=item,per_min=n)
    add("ice","行星生产","雷神星 · 冰融水","line",planet="fulgora",item="water",per_min=300)
    add("upgrade","行星生产","新地星 · 电磁工厂改造对比","compare",planet="nauvis",item="electronic-circuit",per_min=120,
        equipment={"electromagnetic-plant":3},max_mw=12,objective="ores")
    add("casting","行星生产","新地星 · 跨星球铸造","compare",planet="nauvis",item="iron-gear-wheel",per_min=120,
        equipment={"foundry":2},calcite_per_min=2,objective="ores")
    add("station","行星生产","新地星 · 轨道接收站","landing",planet="nauvis",requests={"space-science-pack":600})
    for key,label,w,mode,mw in [
        ("boiler","新地星 · 火电","nauvis","boiler",8),("fission","新地星 · 核裂变","nauvis","fission",39),
        ("fusion","新地星 · 核聚变","nauvis","fusion",86),("acid","祝融星 · 硫酸中和","vulcanus","acid",100),
        ("lightning","雷神星 · 雷电与蓄电","fulgora","lightning",.9),("fruit","句芒星 · 供热塔","gleba","tower",37),
        ("cold","玄冥星 · 燃料与供热","aquilo","tower",37),("cold-atom","玄冥星 · 核裂变","aquilo","fission",37),
        ("cold-fusion","玄冥星 · 核聚变","aquilo","fusion",86),("solar","新地星 · 太阳能","nauvis","solar",3),
        ("orbital","新地星轨道 · 太阳能","space-platform","solar",3)]:
        add(key,"供电",label,"power",planet=w,mode=mode,mw=mw)
    add("science","科研与物流","科研 · 火箭发射井科技","science",technology="rocket-silo",units_per_min=4,lab="lab",delivery="belt")
    add("biolab","科研与物流","科研 · 生物研究所","science",technology="rocket-silo",units_per_min=4,lab="biolab",delivery="belt")
    add("rocket","科研与物流","雷神星 · 持续发射","rocket",planet="fulgora",launches_per_min=.3,buffer_launches=2)
    for key,label,item,rate,advanced,reserve in [
        ("polar-science","低温科技包", "cryogenic-science-pack",.3,True,5),
        ("polar-metal","锂板 · 化工厂起步","lithium-plate",.14,False,5),
        ("polar-chip","量子处理器","quantum-processor",.3,True,5)]:
        add(key,"玄冥星工区","自供热发射 · "+label,"cold_launch",planet="aquilo",
            load_item=item,launches_per_min=rate,advanced=advanced,reserve_pct=reserve)
    add("cold-rocket","科研与物流","玄冥星 · 发射与补给","rocket",planet="aquilo",launches_per_min=.3)
    for w,label in (("fulgora","雷神星"),("vulcanus","祝融星"),("gleba","句芒星"),("aquilo","玄冥星"),("nauvis","新地星")):
        defaults=dict(planet=w,goal=dict(kind="rocket",launches_per_min=.3),scrap_margin=10)
        opts={"nauvis":{"nauvis.processing-unit":dict(headroom_pct=20)},
              "gleba":{"gleba.processing-unit":dict(headroom_pct=40),"gleba.low-density-structure":dict(design_per_min=26)}}.get(w)
        if opts:
            add("launch-"+w+"-base","配套生产","发射对照 · "+label+" 原始配比","chain",**defaults)
            defaults["line_options"]=opts
        add("launch-"+w,"配套生产","发射全链 · "+label,"chain",**defaults)
    em={k:"electromagnetic-plant"for k in ("advanced-circuit","copper-cable","electronic-circuit","processing-unit")}
    add("launch-gleba-em","配套生产","句芒星发射 · 引入电磁工厂","chain",planet="gleba",
        goal=dict(kind="rocket",launches_per_min=.3),scrap_margin=10,
        line_options={"gleba.processing-unit":dict(design_per_min=18,machine_override=em),
                      "gleba.low-density-structure":dict(design_per_min=26)})
    for w,desc,ds,rate in [("nauvis","新地星",(180,156),.3),("gleba","句芒星 · 电磁工厂",(295,210),.3),
                            ("vulcanus","祝融星",(285,270),.3),("fulgora","雷神星 · 直连分拣",(92,80),.09)]:
        entry="launch-"+w+("-em"if w=="gleba"else "")
        spec=next(c["request"]for c in cases if c["id"]==entry)
        line_opts=spec.get("line_options")
        if w=="nauvis":
            line_opts={**line_opts,"nauvis.low-density-structure":dict(layout="bus")}
        add("zone-"+w,"配套生产","整张发射区 · "+desc,"district",planet=w,
            area=dict(cleared=[0,0,*ds]),goal=dict(kind="rocket",launches_per_min=rate),line_options=line_opts)
    for key,local,quantity in (("boost",False,21),("reserve",False,25),("local",True,25)):
        name="launch-gleba" if local else "launch-gleba-em"
        spec=next(c["request"]for c in cases if c["id"]==name)
        limits={**spec["line_options"],"gleba.rocket-fuel":dict(design_per_min=quantity)}
        title="本地设备" if local else "电磁工厂"
        add("gleba-zone-"+key,"配套生产",f"句芒星 · {title} · 燃料 {quantity}/分","district",
            planet="gleba",area=dict(cleared=[0,0,335,235] if local else [0,0,295,210]),
            goal=dict(kind="rocket",launches_per_min=.3),line_options=limits)
    for key,label,base,opts in [
        ("pair-green","电磁工厂 · 另一种设备分配","pair-up",dict(sample_case="screened-screengreenHalf")),
        ("pair-cu-two","铜板双组对照 · 按单线估算","pair-copper",dict(adaptive=False,sample_case="screened-screenblockPlate")),
        ("pair-blue-15","处理器 · 每组设计 15 件","pair-blue",dict(block_per_min=15))]:
        req=next(c["request"] for c in cases if c["id"]==base)
        add(key,"行星生产","句芒星 · "+label,**dict(req,**opts))
    for key,title,dims,fit in [
        ("balance","句芒星 · 现有 8 台电磁工厂",(295,210),dict(equipment={"electromagnetic-plant":8},
            supply={"yumako":420,"jellynut":200,"water":550},first_by_s=680)),
        ("margin","句芒星 · 发射余量 16%",(295,210),dict(equipment={"electromagnetic-plant":8},margin_pct=16)),
        ("home","句芒星 · 无进口设备",(335,235),dict(equipment={})),
    ]:
        add("fit-"+key,"发射区选型",title,"district",planet="gleba",area=dict(cleared=[0,0,*dims]),
            goal=dict(kind="rocket",launches_per_min=.3),launch_fit=fit)
    add("research-packs","配套生产","科研全链 · 火箭发射井","chain",planet="nauvis",
        goal=dict(kind="science",technology="rocket-silo",units_per_min=4,lab="lab"))
    add("research-fresh","科研与物流","聚变科研 · 农业科技包保鲜","science",planet="nauvis",
        technology="fusion-reactor",units_per_min=4,lab="biolab",delivery="bots",freshness_pct=80,age_seconds=1080)
    add("research-worlds","配套生产","跨星科研 · 聚变科技","chain",planet="nauvis",
        goal=dict(kind="science",technology="fusion-reactor",units_per_min=4))
    add("joint","配套生产","雷神星 · 多产线共享分拣","chain",planet="fulgora",orders={"water":300,"rocket-fuel":4},scrap_margin=10)
    add("cargo","科研与物流","火箭 · 混装货单","cargo",mode="mixed",items={"iron-plate":400,"steel-plate":80,"solar-panel":8})
    add("freight","科研与物流","跨星货运 · 新地星至句芒星","freight",start="nauvis",end="gleba",
        per_min={"automation-science-pack":50},period_min=20,cruise_km_s=60,load_seconds=240,unload_seconds=90)
    add("perishable","科研与物流","易腐货物 · 句芒星至新地星","freight",start="gleba",end="nauvis",
        per_min={"agricultural-science-pack":4},period_min=6,freshness_pct={"agricultural-science-pack":80})
    add("storage","科研与物流","连续收货 · 已有库存与扩展舱","cargo",items={"iron-plate":8000},
        hub=dict(slots=99,empty_slots=98,contents=[["space-platform-foundation",10]]),spare_slots=4)
    add("pad","科研与物流","雷神星 · 轨道投送","landing",planet="fulgora",requests={"calcite":3000},spare_slots=8)
    area={"origin":[-30,-16],"rows":["."*60]*12+["."*25+'~'*11+'.'*24]*7+["."*60]*15,
          "hazards":[dict(bounds=[-26,-13,-20,-5])],"auto_ports":True}
    add("site","地形与改造","环湖布局 · 自动选进出口","line",planet="nauvis",item="electronic-circuit",per_min=15,base="iron-plate,copper-plate",area=area)
    add("survey","地形与改造","勘察 · 不规则岛屿","survey",area=dict(origin=[-4,-2],rows=[
        "??....~~....###","......~~......#","...^..~~.......","......~~..RR...","..!!..~~.......","......~~....???"]))
    add("mosaic","地形与改造","多视野选址 · 保留检修通道","line",planet="fulgora",item="water",per_min=300,
        area=dict(views=[
            dict(origin=[-24,-10],t=900,surface="fulgora",grid=["."*28]*6+["."*9+"www"+"."*16]*7+["."*28]*11),
            dict(origin=[0,-10],t=1200,surface="fulgora",grid=["."*22+"????"]*24,
                 entities=[dict(name="recycler",type="furnace",pos=[9,0],dir=0)])],
            at_tick=1260,max_age=600,access=[dict(start=[-22,0],end=[19,0],radius=1)],
            hazards=[dict(bounds=[-23,-10,-16,-5])]))
    add("bridge","地形与改造","雷神星 · 双线高架跨岛","rail",planet="fulgora",start=[5,7],end=[87,7],tracks=2,
        item="scrap",per_min=5400,area=dict(rows=["."*16+"o"*62+"."*24]*28))
    add("shuttle","地形与改造","雷神星 · 跨岛废料专列","shuttle",planet="fulgora",start=[5,7],end=[87,7],
        item="scrap",per_min=300,wagons=1,cycle_seconds=180,
        area=dict(origin=[-25,-4],rows=["."*41+"o"*60+"."*41]*24))
    add("bus","地形与改造","总线 · 自动选位分流","bus",planet="nauvis",item="iron-gear-wheel",per_min=60,
        bus={"lanes":[{"item":"iron-plate","x":1,"from":-20,"to":20,"flow":"south"}]},supply={"iron-plate":160},
        area=dict(origin=[0,-20],rows=[".M"+"."*28]*14+[".R...####"+"."*21]*5+[".M"+"."*28]*22))
    history=dict(exclusive=True,settle_seconds=60,samples=[
        dict(tick=t*3600,stock=n,removed=m)for t,n,m in [(0,0,0),(1,20,0),(2,140,0),(3,60,200),(4,185,200),(5,105,400)]])
    add("tank-measure","地形与改造","储罐验收 · 带累计抽出量","measure",planet="fulgora",item="water",
        per_min=300,exclusive=True,settle_seconds=60,tanks=[[7.5,9.5]],
        samples=[dict(tick=i*3600,removed=drawn,view=dict(surface="fulgora",tick=i*3600,entities=[
            dict(name="storage-tank",type="storage-tank",unit_number=71,pos=[7.5,9.5],fluids=[[1,"water",n,15]]if n else [[1]])]))
            for i,(n,drawn)in enumerate(((0,0),(90,0),(390,0),(190,500),(115,875)))])
    add("measure","地形与改造","出口验收 · 只计独立收货箱","measure",planet="nauvis",item="iron-gear-wheel",
        per_min=120,**history)
    add("batch","科研与物流","平台收货 · 只计整批到货","measure",planet="space-platform",item="iron-plate",
        samples=json.loads(Path(__file__).with_name("data").joinpath("delivery_samples.json").read_text(encoding="utf8")),
        batch_size=1000,exclusive=True)
    add("drawdown","科研与物流","库存消耗 · 核对火箭补料","measure",
        **json.loads(Path(__file__).with_name("data").joinpath("material_samples.json").read_text(encoding="utf8")))
    add("expand","地形与改造","按实收扩建 · 补齐齿轮缺口","expand",planet="nauvis",item="iron-gear-wheel",base="iron-plate",
        per_min=300,block_per_min=60,history=history,area=dict(origin=[0,0],rows=["."*32+"~~~~"+"."*32]*40),
        existing={"place":[dict(item="assembling-machine-2",x=x+.5,y=8.5,recipe="iron-gear-wheel") for x in range(5,26,4)]})
    add("mass","地形与改造","大规模生产 · 百万齿轮预算","expand",planet="nauvis",item="iron-gear-wheel",per_min=1000000)
    add("patch","地形与改造","局部改造 · 保留原工厂","patch",planet="nauvis",bounds=[0,0,8,7],
        upgrades={"assembling-machine-2":"assembling-machine-3"},existing=dict(place=[
            dict(item="assembling-machine-2",x=x+.5,y=3.5,recipe="iron-gear-wheel",direction="north")for x in (1,5,9,13,17)]))
    add("resume","地形与改造","局部续建 · 保留设备与虚影","reconcile",
        target=dict(kind="line",planet="fulgora",item="water",per_min=300),
        observed=dict(surface="fulgora",origin=[-8,-4],grid=["."*26]*18,
                     entities=[dict(name="chemical-plant",unit=7001,pos=[2.5,3.5],type="assembling-machine",recipe="ice-melting",dir=0),
                               dict(name="entity-ghost",pos=[-1.5,.5],type="entity-ghost",ghost="transport-belt",dir=4)]))
    target=dict(kind="line",planet="fulgora",item="water",per_min=300)
    sample=projects.plan(target)
    sample_rows=[dict(name=v["item"],pos=[v["x"],v["y"]],type=geo.etype(v["item"]),unit=1000+i,
                      **(dict(recipe=v["recipe"],status="item_ingredient_shortage") if v.get("recipe")else {}))
                 for i,v in enumerate(sample["design"]["place"])]
    scene=dict(surface="fulgora",origin=[-5,-3],grid=["."*14]*15,entities=sample_rows)
    add("diagnose","地形与改造","诊断 · 融冰线持续缺料示例","diagnose",target=target,
        history=[dict(scene,t=60)],observed=dict(scene,t=2760))
    def scan(t):
        frames=[]
        for a,b in [(-5,2),(0,9)]:
            rows=[e for e in sample_rows if any(a<=x<b for x,y in survey.footprint(e))]
            frames.append(dict(surface="fulgora",origin=[a,-3],grid=["."*(b-a)]*15,entities=rows,t=t))
        return dict(views=frames,max_age=600)
    add("inspect","地形与改造","多视野巡检 · 追踪断料时长","diagnose",target=target,
        history=[scan(60)],observed=scan(2760))
    cut=scan(2800)
    cut["views"][0]["entities_total"]=3500
    add("rescan","地形与改造","局部复查 · 视野截断","diagnose",target=target,observed=cut)
    bins=json.loads(gzip.decompress(Path(__file__).with_name("data").joinpath("culture-observations.json.gz").read_bytes()))
    add("culture-check","现场验收","句芒星 · 矿箱混入变质物","diagnose",**bins["fruitCu20"])
    add("culture-match","现场验收","句芒星 · 入箱白名单复核","diagnose",**bins["sortbaseCu20"])
    captures=json.loads(gzip.decompress(Path(__file__).with_name("data").joinpath("utility-observations.json.gz").read_bytes()))
    for k,label in (("jet","祝融星 · 化工与邻厂分网"),("polar","玄冥星 · 热网解冻与配电"),("sunRed","新地星 · 太阳能和储电")):
        add("grid-"+k,"现场验收",label,"diagnose",**captures[k])
    loop=[(x,0,"east")for x in range(5)]+[(5,y,"south")for y in range(4)]+[(x,4,"west")for x in range(5,0,-1)]+[(0,y,"north")for y in range(4,0,-1)]
    add("ring","地形与改造","环带 · 保留朝向与接线","ring",planet="gleba",tile=[0,0],belt="express-transport-belt",
        existing={"place":[dict(item="transport-belt",x=x+.5,y=y+.5,direction=d)for x,y,d in loop]})
    builds=json.loads(Path(__file__).with_name("data").joinpath("construction_samples.json").read_text(encoding="utf8"))
    for key,tag,label in (("red","pass-red","机器人验收 · 红瓶线电网绕接"),("cu","pass-cu","机器人验收 · 培养线控制连接")):
        add(tag,"地形与改造",label,**builds[key]["request"])
    first=builds["cu"]["request"]
    add("pass-start","地形与改造","分批施工 · 铜菌线首批 29 件",**dict(first,observed=dict(first["observed"],entities=[],entities_total=0)))
    sample=json.loads(Path(__file__).with_name('data').joinpath('renovation_samples.json').read_text(encoding='utf8'))
    for data,tag,label in zip(sample["goals"],["ring-site","patch-site"],["闭环地下带 · 现场升级","按配方升级 · 跨过保留设备"]):
        goal=dict(data,view=sample["view"])
        cases.append(dict(id=tag,group="地形与改造",label=label,request=goal))
    add("upgrade-check","地形与改造","升级验收 · 隔离服机器人施工","upgrade_check",
        target=dict(sample["goals"][0],view=sample["view"]),observed=sample["after"])
    add("bus-live","地形与改造","现场总线 · 保留接线段","bus",item="iron-gear-wheel",per_min=60,
        anchors={"iron-plate":[0,5]},supply={"iron-plate":160},
        view=dict(surface="nauvis",t=1200,origin=[-3,-20],grid=["."*40]*43,entities=[
            dict(name="transport-belt",type="transport-belt",unit=2000+y,pos=[.5,y+.5],dir=8,
                 **(dict(circuit_wires=dict(red=dict(net=123)))if y==-4 else {}))for y in range(-20,22)]))
    for m,title,opts in [
        ("white","驻留白瓶",dict(drop={"space-science-pack":600})),
        ("inner","内行星运输",dict(start="vulcanus",end="fulgora")),
        ("mining","巡航采矿",dict(start="nauvis",end="gleba",round_trip=True)),
        ("calcite","驻留采集方解石",dict(start="nauvis",drop={"calcite":300})),
        ("cargo","行星间载货",dict(start="gleba",end="fulgora",payload={"iron-plate":1000},drop={"iron-plate":1000})),
        ("supply","雷神星上空投料",dict(ferry_from="nauvis",start="fulgora",drop={"calcite":3000})),
        ("aquilo","玄冥星补给",dict(start="nauvis",end="aquilo")),
        ("edge","太阳系边缘 · 试航",dict(start="nauvis",quality="legendary")),
        ("promethium","钷素科研折返 · 试航",dict(start="nauvis",quality="legendary",turn_km=3000))]:
        add("ship-"+m,"太空平台",title,"flight",mission=m,**opts)
    for select,label in (("drive","推进优先"),("shared","平均分流")):
        add("edge-"+select,"太空平台","远航供料 · "+label,"flight",mission="edge",template="fd3dc7d7",
            quality="legendary",feed_priority=select)
    add("ship-edge-reference","太空平台","远航对照 · 外圈受损记录","flight",mission="edge",template="e66d9d38")
    add("ship-roundtrip","太空平台","玄冥星 · 经雷神星往返","flight",mission="aquilo",start="nauvis",
        via=["fulgora"],end="aquilo",round_trip=True)
    add("ship-station","太空平台","雷神星 · 窄体驻留投料","flight",mission="supply",
        ferry_from="nauvis",start="fulgora",template="35c01058",drop={"calcite":4000},
        quality="legendary",solar_quality="legendary",solar_columns=0)
    snapshots=json.loads(Path(__file__).with_name("data").joinpath("commission_samples.json").read_text(encoding="utf8"))
    for name,desc,snapshot in zip(("drive","transit"),("等待出发 · 推进液分配","航行中 · 分段进度"),snapshots):
        cases.append(dict(id="ship-"+name,group="太空平台",label=desc+" · 隔离服快照",request=snapshot))
    cases.append(dict(id="fusion-drive",group="太空平台",label="远航聚变供电 · 起点实测",
                      request=json.loads(Path(__file__).with_name('data').joinpath('edge_sample.json').read_text(encoding='utf8'))))
    baseline=next(v for v in cases if v["id"]=="freight")
    cases.append(dict(id="freight-clear",group=baseline["group"],label="跨星运输 · 方解石分流卸货",
                      request=dict(baseline["request"],offload={"calcite":3000})))
    cases.append(dict(id="freight-hours",group=baseline["group"],label="跨星运输 · 按方向预留航时",
                      request=dict(baseline["request"],timing="observed_floor",warmup_seconds=1800,
                                   offload={"calcite":3000})))
    docs=json.loads(Path(__file__).with_name('data').joinpath('dock_samples.json').read_text(encoding='utf8'))
    for key,title,snapshot in zip(('delivery','inactive','growth'),('跨星运输 · 途中实测','请求组停用 · 故障演练','返航空位下降 · 实测'),docs):
        cases.append(dict(id="dock-"+key,group="太空平台",label=title,request=snapshot))
    add("metered-chip","行星生产","句芒星 · 单线实收复核","line",planet="gleba",item="processing-unit",per_min=15)
    for short,metal,qty in (("cu","copper",1),("fe","iron",5),("cu","copper",75),("fe","iron",90)):
        title=("铜板" if short=="cu"else "铁板")+str(qty)+" / 分"
        add(f"take-{short}-{qty}","发电与生产","句芒星 · 按需取货 "+title,"powered",planet="gleba",item=metal+"-plate",per_min=qty)
    for short,metal,qty,slots in (("fe","iron",60,1),("cu","copper",120,1),("fe","iron",120,8),("cu","copper",150,9)):
        title=("铜板" if short=="cu"else "铁板")+str(qty)+f" / 分 · {slots} 格成品箱"
        add(f"take-{short}-{qty}","发电与生产","句芒星 · "+title,"powered",planet="gleba",item=metal+"-plate",per_min=qty,pickup_slots=slots)
    add("powered-copper","发电与生产","句芒星 · 低流量铜板与果实发电","powered",planet="gleba",item="copper-plate",per_min=30)
    base={c["id"]:c["request"] for c in cases}
    for key,title,job,initial,carry,lag,at,count,period,times in [
        ("li","玄冥星 · 预热后分五批交锂","powered-li",10,0,90,1800,100,1200,5),
        ("em","雷神星 · 废料线每十分钟交货","sea-em",65,25,0,600,50,600,12),
        ("single","句芒星 · 单条处理器线分批交货","metered-chip",0,0,30,1200,180,900,7),
        ("chip","句芒星 · 并联处理器线合并发货","pair-up",0,0,0,900,540,900,8),
        ("field","现场 · 从独立收货箱核算","measure",0,0,5,60,80,60,3),
    ]:
        add("dispatch-"+key,"交货排期",title,"dispatch",source=base[job],stock=initial,reserve=carry,
            transit_s=lag,orders=[dict(at_s=at,count=count,every_s=period,repeat=times)])
    for suffix,title,job,item,at,count,interval,n in [
        ("zone-nauvis","新地星 · 限供发射区交铁板","zone-nauvis","iron-plate",1050,1000,200,35),
        ("zone-vulcanus","祝融星 · 限供发射区交铁板","zone-vulcanus","iron-plate",750,1000,200,35),
        ("zone-fulgora","雷神星 · 限供发射区交铁板","zone-fulgora","iron-plate",810,1000,667,12),
        ("zone-gleba","句芒星 · 发射区原配比核对","zone-gleba","iron-plate",1050,1000,200,35),
        ("gleba-boost","句芒星 · 燃料 21 限供排期","gleba-zone-boost","iron-plate",1050,1000,200,35),
        ("gleba-local","句芒星 · 本地设备限供排期","gleba-zone-local","iron-plate",1050,1000,200,35),
        ("orbital","雷神星 · 轨道平台收取铁板","island-launch","iron-plate",780,1000,660,5),
        ("polar","玄冥星 · 轨道平台收取低温包","polar-science","cryogenic-science-pack",900,1000,210,12),
        ("quantum","玄冥星 · 量子处理器装船","polar-chip","quantum-processor",1200,200,240,8),
    ]:
        add("dispatch-"+suffix,"交货排期",title,"dispatch",source=base[job],cargo_item=item,
            orders=[dict(at_s=at,count=count,every_s=interval,repeat=n)])
    import source_cases,outpost_cases
    actual=Path(__file__).with_name("data")/"greenfield.json.gz"
    working=json.loads(gzip.decompress(actual.with_name("active_mines.json.gz").read_bytes()))
    joint=json.loads(gzip.decompress(actual.with_name("parallel_mines.json.gz").read_bytes()))
    for key,r in json.loads(gzip.decompress(actual.read_bytes())).items():
        label="自采煤铁与湖水发电" if key=="steam"else "天然铜铁矿制绿电路"
        cases.append(dict(id="native-"+key,group="从矿床到成品",label="新地星 · 实地图 "+label,request=r))
        add("watch-"+key,"现场验收","运行中矿区 · "+label,"diagnose",target=r,observed=working[key])
        add("orders-"+key,"交货排期","天然矿区 · "+("铁板"if key=="steam"else"绿电路")+"每分钟 45 件",
            "dispatch",source=r,orders=[dict(at_s=60,count=45,every_s=60,repeat=60)])
        mined="iron-ore"if key=="steam"else"copper-ore"
        add("reserve-"+key,"现场验收","现场矿量不足 · "+("接替铁矿"if key=="steam"else"接替铜矿"),
            "reinforce",target=r,observed=working[key],item=mined,horizon_min=60)
        add("dual-"+key,"现场验收","合并接替 · "+("铁矿和煤矿"if key=="steam"else"铜矿和铁矿"),
            "reinforce",target=r,observed=joint[key]["initial"],horizon_min=60)
    previous=json.loads(gzip.decompress(actual.with_name("accepted_mines.json.gz").read_bytes()))
    for key,rec in previous.items():
        old=next(c["request"]for c in cases if c["id"]=="dual-"+key)
        text="原有支线余量足够"if key=="circuit"else"再次补铁，保留原接替支线"
        cases.append(dict(id="again-"+key,group="现场验收",label="新地星 · "+text,
            request=dict(old,observed=rec["latest"],installed=[rec["installed"]])))
        add("monitor-"+key,"现场验收","已接通支线 · "+("仅铁矿需再次接替"if key=="steam"else"绿板线按期复查"),
            "diagnose",target=old["target"],observed=rec["latest"],installed=[rec["installed"]])
    saved=json.loads(gzip.decompress(actual.with_name("field_change.json.gz").read_bytes()))
    cases.append(dict(id="reserve-water",group="现场验收",label="雷神星 · 废料挖空后补接矿带",
                      request=dict(saved["request"],observed=saved["before"])))
    more=json.loads(gzip.decompress(actual.with_name("extended_sites.json.gz").read_bytes()))
    first=next(c["request"]for c in cases if c["id"]=="monitor-steam")
    add("monitor-restored","现场验收","新地星 · 两次接替后核查全厂","diagnose",target=first["target"],
        observed=more["restored"],installed=[*first["installed"],more["second"]])
    task=saved["request"]
    add("monitor-water","现场验收","雷神星 · 远处水厂复查移位矿带","diagnose",target=task["target"],
        observed=more["later"],shift=task["shift"],installed=[dict(more["branch"],observed=saved["before"])])
    import rail_cases
    trials=rail_cases.cases()
    labels={"feed":"雷神星 · 600 废料发车直送","small":"雷神星 · 600 废料发车制水","full":"雷神星 · 满车废料发车制水",
            "pair":"雷神星 · 两车厢两条制水线","double":"雷神星 · 双车厢跨海直送",
            "gear":"新地星 · 铁矿过湖制齿轮","brick":"句芒星 · 石矿过湖制砖"}
    for key,r in trials.items():
        cases.append(dict(id="train-"+key,group="矿区跨岛联运",label=labels[key],request=r))
    for key,r in rail_cases.shorelines().items():
        title={"delta":"雷神星 · 沿岸平移并后退","lake":"新地星 · 湖岸错位","lagoon":"句芒星 · 双站避开岩石"}[key]
        cases.append(dict(id="crossing-"+key,group="矿区跨岛联运",label=title,request=r))
    native=json.loads(gzip.decompress(actual.with_name("fulgora_crossing.json.gz").read_bytes()))
    for key,title,remove in (("storm","预定两端 · 移动装车站避让遗迹",()),
                             ("one","固定卸车站 · 向矿区反推站位",("search","start","dock_layout")),
                             ("free","两岸自动选站 · 只给矿区和订单",("search","start","end","dock_layout"))):
        cases.append(dict(id="coast-"+key,group="矿区跨岛联运",label="雷神星原生岛屿 · "+title,
                          request={k:v for k,v in native.items()if k not in remove}))
    recovery=json.loads(gzip.decompress(actual.with_name("fulgora_recovery.json.gz").read_bytes()))
    cases.append(dict(id="coast-return",group="矿区跨岛联运",label="雷神星原生岛屿 · 用回收燃料给两头机车续航",request=recovery))
    fast=rail_cases.alternate()
    for key,title,first,second,amount,at in (
        ("early","满车或 600 件发车",trials["full"],trials["small"],300,240),
        ("layout","同一车站 · 双车厢布局",trials["pair"],fast["pairauto"],600,420)):
        add("orders-rail-"+key,"交货排期","跨岛制水 · "+title,"dispatch",source=first,alternatives=[second],
            orders=[dict(at_s=at,count=amount,every_s=60,repeat=90)])
    for key,r in fast.items():
        label={"smallauto":"单车厢紧凑制水","pairauto":"双车厢紧凑制水","doubleauto":"双车厢紧凑直送"}[key]
        cases.append(dict(id="train-"+key,group="矿区跨岛联运",label="自动选站台侧 · "+label,request=r))
    trip=json.loads(gzip.decompress(actual.with_name("train_trip.json.gz").read_bytes()))
    for key,idx,label in (("load",1,"装车未满"),("transfer",2,"600 件在途"),("unload",3,"到站卸车"),("return",4,"空车返回")):
        add("trip-"+key,"矿区跨岛联运","现场巡检 · "+label,"railcheck",target=trials["small"],
            observed=trip[idx],history=trip[:idx])
    import polar_cases
    polar_titles=dict(ammonia="氨海制氨",ice="氨海制冰",water="分离冰再融水",lithium="锂盐水井与制锂",plate="井区与锂板",
                      light="原油与氨海制轻油",fuel="原油与氨海制火箭燃料",fluor="四路采集制冷氟酮",
                      tower="锂矿区与供热塔电站",fission="锂矿区与裂变电站")
    for key,r in polar_cases.polar_cases().items():
        cases.append(dict(id="well-"+key,group="玄冥星井区",request=r,label="玄冥星 · "+polar_titles[key]))
    for mode,label in (("tower","供热塔"),("fission","裂变站")):
        cases.append(dict(id="ice-"+mode,group="玄冥星井区",request=polar_cases.melt_power(mode),
                          label="玄冥星 · 氨海融冰给"+label+"供水"))
    observations=json.loads(gzip.decompress(actual.with_name("start_temperatures.json.gz").read_bytes()))
    for key,label in (("thaw","换热器有水，外围仍冻结"),("melt","融冰机和管网升温"),
                      ("branches","部分机组有汽，继续升温"),
                      ("tower","氨海融冰与供热塔 · 试运行前"),
                      ("fission","氨海融冰与裂变站 · 试运行前"),
                      ("load","供热塔汽轮机连续带载"),("base","裂变站汽轮机连续带载")):
        cases.append(dict(id="warm-"+key,group="玄冥星井区",label="现场预热 · "+label,request=observations[key]))
    for key,r in outpost_cases.cases().items():
        title=dict(gear="铁矿制齿轮",steam="煤矿取水发电与铁板",circuit="铜铁矿制绿电路",water="矿区废料制水",hot="钨矿与岩浆制钨板",brick="石矿制石砖")[key]
        cases.append(dict(id="field-"+key,group="从矿床到成品",request=r,label=I.resources.NAMES[r["planet"]]+" · "+title))
    water=outpost_cases.cases()["water"]
    add("orders-water","交货排期","废料制水 · 首小时每分钟交货 300","dispatch",source=water,
        orders=[dict(at_s=60,count=300,every_s=60,repeat=60)])
    add("compare-water","交货排期","雷神星 · 储罐与直供逐单对比","dispatch",source=water,
        alternatives=[dict(water,plant=dict(water["plant"],outlet_tanks=False))],
        orders=[dict(at_s=60,count=300,every_s=60,repeat=60)])
    for n in (60,300,600):
        r=dict(water,plant=dict(water["plant"],per_min=n,outlet_tanks=False))
        cases.append(dict(id="direct-water-"+str(n),group="从矿床到成品",request=r,label=f"雷神星 · 管道直供水 {n}/分"))
    for n,h,policy in ((60,120,"conservative"),(60,180,"conservative"),(60,300,"conservative"),
                       (300,300,"conservative"),(600,120,"conservative"),(600,240,"conservative"),
                       (600,300,"expected"),(600,400,"expected"),(600,480,"expected"),(300,480,"expected")):
        r=dict(water,horizon_min=h,reserve_policy=policy,plant=dict(water["plant"],per_min=n,outlet_tanks=False))
        title="按平均消耗"if policy=="expected"else"按满消耗"
        cases.append(dict(id=f"long-water-{n}-{h}",group="从矿床到成品",request=r,label=f"雷神星 · {n} 水/分 × {h} 分钟 · {title}"))
    labels={"water":"水","iron-ore":"铁矿","copper-ore":"铜矿","uranium-ore":"铀矿和硫酸入口","coal":"煤矿",
            "stone":"石矿","calcite":"方解石","crude-oil":"原油井","scrap":"废料","heavy-oil":"重油海",
            "tungsten-ore":"钨矿","sulfuric-acid":"硫酸喷口","lava":"岩浆","fluorine":"氟气喷口",
            "lithium-brine":"锂盐水井","ammoniacal-solution":"氨海"}
    for key,r in source_cases.cases().items():
        cases.append(dict(id="mine-"+key.replace("_","-"),group="原料采集",request=r,
                     label=I.resources.NAMES[r["planet"]]+" · "+labels[r["item"]]))
    return cases


def visual(req,q):
    """Only trusted, locally generated blueprints are decoded here."""
    view={}
    d=q.get("design") or {}
    area=q.get("area") or req.get('area')
    if area:
        a=survey.normalize(area)
        view['area']=dict(origin=a["origin"],rows=a["rows"])
    if not area and req.get("view"):
        view['area']=survey.site(req["view"],**req.get("survey_options",{}))
    if q.get("kind")in ("extract","outpost","reinforce","railworks"):
        import foreman,resource_site
        if not area:
            area=resource_site.site(req.get("observed")or req.get("view")or foreman._view(req["state"]),**req.get("survey_options",{}))
            view["area"]=dict(origin=area["origin"],rows=area["rows"])
        blocks=d.get("source_sites")or [d.get("source_site",{})]
        inside={tuple(p[:2])for b in blocks for p in b.get("deposits",[])}
        view["field_links"]=[v["route_end"]for v in q.get("connections",[])]
        view["resources"]=[[x,y,n,r["name"],(x,y)in inside]for r in area.get("resources",[])for x,y,n in r["tiles"]]
        view["unidentified"]=area.get("unknown_resources",[])
    rows=[]
    def append(name,x,y,direction=0,recipe="",mode=""):
        code=I.DIR.get(direction,direction)
        w,h=geo.size(name,code)
        rows.append([x,y,w,h,code,name,recipe or "",geo.etype(name) or "",mode])
    for e in d.get("place",[]):
        append(e["item"],e["x"],e["y"],e.get("direction",0),e.get("recipe"),"tap"if e.get("replaces")else "")
    if q.get("kind")=="reinforce":
        import foreman
        _,visible=survey.capture(req.get("observed")or req.get("view")or foreman._view(req["state"]))
        marks={s["merge"]["unit"] for s in q["branches"] if s.get("merge")}
        view["field_links"]=[s["merge"]["branch"]for s in q["branches"] if s.get("merge")]
        for e in visible.get("entities",[]):
            if not e.get("pos")or not e.get("name"):continue
            append(e.get("ghost")or e["name"],*e["pos"],e.get("dir",0),e.get("recipe"),
                   "tap"if e.get("unit")in marks else "old")
    if q.get("kind")=="reconcile":
        for e in q.get("retained",{}).get("place",[]):
            append(e["item"],e["x"],e["y"],e.get("direction",0),e.get("recipe"),"old")
    if q.get("kind")in ("diagnose","preheat","railcheck","upgrade_check") and "stage" in q:
        import foreman
        source=req.get("observed")or req.get("view")or foreman._view(req["state"])
        view["area"],observed=survey.capture(source)
        if q.get("mineral_readings"):
            import resource_site
            spatial=resource_site.site(source)
            inside={t for a in q["mineral_readings"]for b in [a,*a.get("branches",[])]for v in b.get("drills",[])
                    for t in resource_site.square(v["tile"],resource_site.MACHINES[b["machine"]].get("radius",0))}
            view["resources"]=[[x,y,n,r["name"],(x,y)in inside]for r in spatial["resources"]for x,y,n in r["tiles"]]
            view["unidentified"]=spatial["unknown_resources"]
        fault={tuple(v["at"])for row in q.get("findings",[])for v in row["examples"]}
        fault.update(tuple(v["at"])for v in q.get("conflicts",[]))
        if q.get("kind")=="railcheck":
            fault.update(map(tuple,q["latest"].get("examples",[])))
        if q.get("kind")=="preheat":
            latest=q["latest"]
            fault.update(map(tuple,latest["cold_examples"]+latest["unfilled"]))
            if q["stage"]=="thaw":fault.add(tuple(latest["coldest"]))
        for e in observed.get("entities",[]):
            if not e.get("pos")or not e.get("name"):continue
            append(e.get("ghost")or e["name"],*e["pos"],e.get("dir",0),e.get("recipe"),
                   "fault"if tuple(e["pos"])in fault else "old")
    if q.get("validation",{}).get('ok'):
        for e in q.get("train",[]):
            append(e["item"],*e['position'],e["direction"])
    if q.get("kind")=="flight" and q.get("blueprint"):
        bp=yard.decode(q["blueprint"])
        for e in bp["entities"]:
            append(e["name"],e["position"]["x"],e["position"]["y"],e.get("direction",0),e.get("recipe"))
        view['floor']=[[t["position"]["x"],t["position"]["y"]]for t in bp.get("tiles",[])]
    if q.get("before_sha256")and q.get("kind")in ("patch","bus","extend","ring")and (req.get('existing')or req.get('view')or req.get('state')):
        import retrofit,foreman
        existing=req.get("existing")
        if not existing:
            area,existing=retrofit.from_observation(req.get("view")or foreman._view(req["state"]),q["kind"],req.get("survey_options"))
            view["area"]=area
        delta={tuple(e["tile"]):e for e in q.get('changes',[])if e.get("tile")}
        changes={tuple(e["position"]):e for e in q.get("changes",[])if e.get("position")}
        for e in retrofit.normalize(existing)["place"]:
            pt=(e["x"],e["y"])
            u=delta.get(tuple(map(math.floor,pt)))or changes.get(pt)
            append(u['new']if u else e["item"],*pt,e.get("direction",0),e.get("recipe"),"tap" if u else "old")
    view["entities"]=rows
    view["ports"]=d.get("ports",[])
    return view


def run(req):
    if isinstance(req,dict)and req.get("kind")=="next":
        raise ValueError("分步建议请在 /api/project 获取。")
    q=projects.call(req)
    if q.get("error"):return dict(result=q,view={})
    return dict(result=q,view=visual(req,q))
