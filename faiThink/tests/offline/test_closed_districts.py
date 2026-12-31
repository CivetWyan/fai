"""District completion needs physical evidence on every side, even after repairs."""
from unittest import TestCase

from faibuild import perimeter as fb
from faiThink.core.registry import position,slot_key
from faiThink.plan import fortification as fort,ring_fire
from faiThink.planners import counter_siege as siege,perimeter,ring_oil as oil
from faiThink.skills.base import part,direction,footprint
from faiThink.tests.offline.test_long_run import board,build,install


class Districts(TestCase):
    def setUp(self):
        self.w=w=board()
        w.mem.update(goal="auto")
        self.z=dict(bounds=[-42,-42,43,43])
        self.bus=w.mem["factory_bus"]
        self.bus.update(enclosures={"main":self.z})

    def source(self):
        w=self.w
        pos=[-10.5,-10.5]
        build(w,"source",[part("pipe",*pos)])
        r=install(w,"source","pipe",pos,412,fluid=[["crude-oil",80]],fluid_net=41,type="pipe")
        w.view.update(fluid_networks=[dict(id=41,fluids=["crude-oil"],extent=[-11,-11,-10,-10])])
        w.registry.refresh(w)
        return r

    def test_verified_corner_precedes_the_first_turret(self):
        w,z=self.w,self.z
        r=self.source()
        tap=oil.best(w,z)
        self.assertEqual(tap["unit"],r["unit"])
        path=oil.design(w,z,tap)
        self.assertEqual(position(path[-1]),tap["corner"])
        self.assertEqual(position(oil.outline(z,tap["corner"])[0]),tap["corner"])
        excluded=set().union(*(footprint(row) for row in perimeter.layout(z,2)["parts"]
                              if position(row)!=tap["corner"]))
        self.assertFalse(excluded & set().union(*map(footprint,path)))
        r.update(fluid=[["water",90]])
        self.assertFalse(oil.design(w,z,tap))
        r.update(fluid=[[oil.OIL,80]])
        self.assertFalse(oil.design(w,z,dict(tap,unit=123)))
        p=build(w,ring_fire.feed_id("main"),path,perimeter="main",outline=z["bounds"],corner=tap["corner"])
        end=install(w,p["id"],"pipe",p["corner"],437,fluid=[])
        w.registry.refresh(w)
        self.assertFalse(ring_fire.feed(w,"main",z))
        self.assertNotIn("primed",p)
        end["fluid"]=[[oil.OIL,25]]
        w.registry.refresh(w)
        self.assertIs(ring_fire.feed(w,"main",z),True)
        self.assertEqual(p["primed"],w.tick)

    def test_a_wall_hole_wrong_gate_empty_tank_or_inward_gun_fails_audit(self):
        w,z=self.w,self.z
        z["rails"]={"west":[-7,-1]}
        parts=perimeter.layout(z,2)["parts"]
        def receipt(row):
            return w.registry.owned[slot_key(w.surface,position(row))]
        build(w,"test",parts)
        for i,row in enumerate(parts):
            install(w,"test",row["item"],position(row),2000+i,dir=direction(row["direction"]),
                    fluid=[[oil.OIL,10]] if row["item"]==fb.TOWER else [])
        w.registry.refresh(w)
        def status():
            fort.survey(w,self.bus,force=True)
            return (z["sealed"],z["covered"],z["complete"])
        self.assertEqual(status(),(True,True,True))
        for item in (fb.WALL,fb.GATE,fb.TOWER):
            row=next(r for r in parts if r["item"]==item and r["layer"]!="teeth")
            e=receipt(row)
            saved=e.copy()
            if item==fb.WALL:
                e.update(deconstruct=True)
            else:
                e.update(dir=(e["dir"]+4)%16)
            self.assertEqual(status(),(item==fb.TOWER,False,False))
            e.clear()
            e.update(saved)
        e.update(fluid=[])
        self.assertEqual(status(),(True,False,False))
        self.assertEqual(z["proven"]["fuel"],z["required"]["gun"]-1)

    def test_ap_rounds_are_upgraded_in_pairs_only_from_available_clips(self):
        w=self.w
        w.frames["inv"]["main"]["slots"]=[[1,"firearm-magazine",12],[2,"steel-plate",6],[3,"copper-plate",20]]
        self.assertFalse(siege.restock(w,5))
        w.frames["research"]["researched"]=["military-2"]
        step=siege.restock(w,5)
        self.assertEqual((step.args["recipe"],step.args["count"],step.expect["amount"]),(siege.AP,3,6))
        step=siege.restock(w,50)
        self.assertEqual(step.expect["amount"],12)
        w.frames["inv"]["main"]["slots"][0][2]=1
        self.assertFalse(siege.restock(w,5))

    def test_fishing_skips_lake_island_and_inaccessible_shore(self):
        w=self.w
        w.view["fish"]=[[16.5,.5]]
        def lake(y):
            return "".join("." if x<4 or (x==13 and y==0) else "w" for x in range(-80,80))
        w.view["grid"]=[lake(y) for y in range(-80,80)]
        self.assertIsNone(siege.healing(w))
        w.view["fish"].append([10.5,.5])
        step=siege.healing(w)
        self.assertEqual(step.name,"walk_to")
        self.assertEqual([step.args["x"],step.args["y"]],[3.5,.5])
        w.local["walk_failures"]=[dict(project="fishing",tick=w.tick,goal=[3.5,.5])]
        self.assertIsNone(siege.healing(w))
        w.me["pos"]=[3.5,.5]
        self.assertEqual(siege.healing(w).name,"catch_fish")

    def test_no_routine_patrol_can_spend_the_sortie_kit(self):
        from unittest.mock import patch
        from faiThink.plan import perimeter as district
        from faiThink.plan.scheduler import Job
        w=self.w
        w.mem["deaths"]=[]
        w.frames["research"]["researched"]=["rocketry","stone-wall"]
        self.bus["oil_connected"]=True
        w.local["nests"]={"a":dict(name="biter-spawner",pos=[72,0])}
        w.local["siege_kit"]=dict(start=w.tick,progress=w.tick,target=[72,0],deaths=0)
        jobs=[Job(name,priority,lambda:None) for name,priority in
              (("guard-power",727),("guard-sector",711),("passing-ammo",725),
               ("guard-breach",731),("power-recovery",725))]
        with patch.object(fort,"assign"):
            district.assign(w,self.bus,jobs)
        self.assertEqual({j.name for j in jobs},{"push-nests","guard-breach","power-recovery"})

    def test_private_water_placement_only_on_exact_active_wall_marks(self):
        from faiThink.skills import paving
        from faiThink.skills.base import Step
        w,z=self.w,self.z
        mark=next(r for r in perimeter.layout(z)["parts"] if r["item"]==fb.WALL)
        project=build(w,"perimeter",[mark],perimeter="main",outline=z["bounds"])
        w.view.update(grid=["w"*160]*160,ground=["a"*160]*160,ground_legend={"a":"water"})
        w.frames["research"]["researched"]=["landfill"]
        w.frames["inv"]["main"]["slots"]=[[1,"landfill",3]]
        step=paving.fill_water(w,project,mark)
        self.assertTrue(paving.permitted(w,step))
        self.assertFalse(paving.observed(w,step))
        step.args.update(size=3)
        self.assertFalse(paving.permitted(w,step))
        step.args.update(size=1)
        neighbor=Step("place_tile",dict(item="landfill",x=.5,y=.5,size=1),dict(kind="floor",pos=[.5,.5]),"perimeter")
        self.assertFalse(paving.permitted(w,neighbor))
        w.mem["shared"]=True
        self.assertFalse(paving.permitted(w,step))
        w.mem["shared"]=False
        w.view.update(grid=["."*160]*160)
        self.assertFalse(paving.observed(w,step))
        w.view["ground_legend"]["a"]="landfill"
        self.assertTrue(paving.observed(w,step))

    def test_small_pickup_waits_for_batch_but_an_immediate_hole_can_be_filled(self):
        w,z=self.w,self.z
        z.update(bounds=[-124,-130,130,124],gaps=dict(north=300))
        w.frames["inv"]["main"]["slots"]=[[1,"stone-wall",11]]
        self.assertFalse(fort.stocked(w,z))
        z.update(gaps=dict(north=3))
        self.assertTrue(fort.stocked(w,z))
        z.update(gaps=dict(north=200))
        w.me["pos"]=[-115.5,50.5]
        self.assertTrue(fort.stocked(w,z))

    def test_committed_walls_beat_new_score_but_do_not_strand_an_expansion(self):
        w,b=self.w,self.bus
        z=perimeter.draft_all(w)["main"]
        outline=list(z["bounds"])
        row=next(r for r in perimeter.layout(z)["parts"] if r["layer"]=="wall")
        key=slot_key(w.surface,position(row))
        build(w,"wall-fence-main-wall-north",[row],kind="wall",perimeter="main",outline=outline,
              confirmed={key:row["item"]})
        moved=list(outline)
        moved[1]-=4
        b.update(fence_check=w.tick,fence_audit=w.tick,rail_previews={},enclosures={"main":dict(z,bounds=moved)})
        fresh=fort.observe(w,b)["main"]
        self.assertEqual(fresh["bounds"],outline)
        self.assertNotIn("fence_audit",b)
        build(w,"new-plant",[part("assembling-machine-2",.5,outline[1]-2.5)])
        self.assertLess(perimeter.draft_all(w)["main"]["bounds"][1],outline[1])

    def test_inner_stance_covers_the_next_twelve_unbuilt_marks(self):
        from faiThink.skills.placement import available
        w,z=self.w,self.z
        w.me["build_distance"]=10
        w.frames["inv"]["main"]["slots"]=[[1,"stone-wall",80]]
        for face,(u,v) in fb.NORMAL.items():
            line=[r for r in perimeter.layout(z,4)["parts"]
                  if r["face"]==face and r["layer"]=="wall" and r["item"]==fb.WALL]
            for rows in (line[10:],line[-10::-1]):
                head=rows[0]
                w.me["pos"]=[0,0]
                x,y=position(head)
                off=fort.stances(w,{"id":"fence"},rows,head)[0]
                w.me["pos"]=[x-u*2.5+off*v,y-v*2.5-off*u]
                self.assertTrue(all(available(w,r) for r in rows[:12]))

    def test_recently_released_remote_gap_does_not_interrupt_approach(self):
        w,z=self.w,self.z
        w.frames["inv"]["main"]["slots"]=[[1,"stone-wall",80]]
        parts=perimeter.layout(z,4)["parts"]
        i=next(i for i,r in enumerate(parts) if r["face"]=="north" and r["item"]==fb.WALL)
        z["destination"]=dict(mark=i,layer="wall",at=w.tick,distance=85)
        w.me["pos"]=[40,25]
        self.assertEqual(fort.section(w,"main",z)[-1],i)
        z["obstacles"]={str(i):w.tick+900}
        self.assertNotEqual(fort.section(w,"main",z)[-1],i)

    def test_charged_worn_shields_can_replace_fish_only_while_charge_holds(self):
        from faiThink.plan import assault_gear as gear
        from faiThink.skills.automation import cells,allowed_cell
        w=self.w
        w.me.update(health=250,max_health=250)
        w.frames["inv"].update(armor=dict(slots=[[1,gear.MODULAR,1]]),
                               armor_grid=dict(w=5,h=5,shield=0,max_shield=200,equipment=[]))
        g=w.frames["inv"]["armor_grid"]
        arg=dict(item=gear.PANEL,x=0,y=0)
        self.assertFalse(allowed_cell(w,arg))
        w.mem.update(equipped_by_ai=gear.MODULAR,issued_suit=gear.MODULAR,modular_order=w.tick)
        positions=set()
        for name,x,y in gear.assault_plan():
            self.assertTrue(allowed_cell(w,dict(item=name,x=x,y=y)))
            g["equipment"].append([name,x,y,100])
            positions.update(cells(name,x,y))
        self.assertEqual(len(positions),25)
        self.assertFalse(allowed_cell(w,arg))
        self.assertFalse(gear.reserve(w,start=True))
        g.update(shield=200)
        self.assertTrue(gear.reserve(w,start=True))
        g.update(shield=110)
        self.assertFalse(gear.reserve(w,start=True))
        self.assertTrue(gear.reserve(w,start=False))
        g.update(shield=71)
        self.assertFalse(gear.reserve(w,start=False))

    def test_threat_outside_old_radius_blocks_a_distant_factory_wall(self):
        w=self.w
        self.z["bounds"]=[-164,-135,164,135]
        build(w,"factory",[part("assembling-machine-2",33.5,.5)])
        build(w,"post",[part("gun-turret",68,0)])
        install(w,"post","gun-turret",[68,0],650,ammo=[[siege.AP,20]])
        w.registry.refresh(w)
        w.local["nests"]={"east":dict(name="biter-spawner",pos=[201.5,.5],tick=w.tick)}
        w.frames["charted"]=dict(t=w.tick,surface=w.surface,pollution=[[6,0,5]])
        front=siege.objective(w)
        self.assertTrue(front["boundary"])
        self.assertTrue(front["polluted"])
        self.assertEqual(front["group"],1)
        w.siege_target=[-177.5,1]
        self.assertIsNone(siege.objective(w))

    def test_lethal_push_never_counts_as_a_kill_or_retries_on_fish(self):
        w=self.w
        w.me.update(health=250,max_health=250)
        q=[33.5,.5]
        w.mem["deaths"]=[w.tick-60]
        w.frames["inv"]["main"]["slots"]=[[1,"raw-fish",30]]
        w.local["raids"]=[dict(push=True,lost=True,target=q,end=w.tick-10)]
        self.assertTrue(siege.underarmored(w,[47.5,-10.5]))
        self.assertFalse(siege.underarmored(w,[-40.5,0]))
        m=dict(shot=q,target=q,deaths=0)
        siege.confirm_hits(w,m)
        self.assertNotIn("cleared",m)
        m["deaths"]=1
        siege.confirm_hits(w,m)
        self.assertEqual(w.tick,m["cleared"])

    def test_strafe_moves_away_in_cover_and_checks_obstacles(self):
        w=self.w
        w.me.update(pos=[.5,.5])
        cover=[dict(pos=[-8,y]) for y in (-5,-2,2,5)]
        q=[33.5,.5]
        self.assertEqual(siege.backstep(w,q,cover)[0],-1)
        self.assertIsNone(siege.backstep(w,q,cover[:2]))
        w.view["enemies"]=[["medium-spitter","unit",-7,0]]
        self.assertIsNone(siege.backstep(w,q,cover))
        w.view.update(grid=["w"*160]*160,enemies=[])
        self.assertIsNone(siege.backstep(w,q,cover))

    def test_red_tunnel_preserves_flow_under_the_wall_and_all_four_teeth(self):
        from faiThink.plan import underwall
        from faiThink.planners.rail_conversion import replace_span
        w=self.w
        w.me.update(health=250,max_health=250)
        w.frames["research"]["researched"]=["logistics","logistics-2"]
        w.frames["inv"]["main"].update(free=6,slots=[[1,"stone-wall",5],[2,underwall.FAST,2]])
        mark=dict(x=.5,y=.5,face="south",layer="wall")
        lane=[[.5,.5+i] for i in range(7,-3,-1)]
        link=build(w,"coal-line",[part("transport-belt",*q,"north",material="coal") for q in lane],transport="belt")
        link.pop("installed")
        for i,q in enumerate(lane):
            install(w,link["id"],"transport-belt",q,100+i,dir=0)
        w.registry.refresh(w)
        z=self.z
        z["crossings"]=underwall.scan(w,"main",dict(parts=[mark]))
        span=z["crossings"][0]
        self.assertEqual(span["marks"],lane[1:-1])
        with self.assertRaises(ValueError):
            replace_span(link["parts"],dict(span,underground=underwall.UNDER))
        def propose():
            return underwall.propose(w,self.bus,"main")
        w.frames["inv"]["main"]["slots"][1][2]=1
        step=propose()
        self.assertFalse(step and step.name=="pickup")
        self.assertFalse(self.bus.get("wall_crossing",{}).get("changing"))
        w.frames["inv"]["main"]["slots"][1][2]=2
        for i,q in enumerate(lane[1:-1],1):
            step=propose()
            self.assertEqual(step.args["entity"],100+i)
            row=w.at(q)
            w.view["entities"].remove(row)
            w.by_pos.pop(tuple(q))
            w.registry.refresh(w)
        for j,q in enumerate((lane[1],lane[-2])):
            step=propose()
            self.assertEqual(step.args["item"],underwall.FAST)
            self.assertEqual(step.args["direction"],("north","south")[j])
            install(w,link["id"],underwall.FAST,q,200+j,dir=0,io=("input","output")[j],
                    pair=dict(pos=lane[1] if j else lane[-2]))
            w.registry.refresh(w)
        self.assertFalse(propose())
        self.assertFalse(self.bus.get("wall_crossing"))
        self.assertEqual(len(link["parts"]),4)
        self.assertEqual(link["parts"][1]["partner"],lane[-2])
        self.assertFalse(link.get("missing_units"))
        self.assertEqual(z["passages"][-1]["pos"],[.5,.5])

    def test_copper_relay_cannot_be_removed_before_both_bypass_wires_are_read(self):
        from faiThink.plan import wall_relay as turn
        from faiThink.social.ownership import check
        from faiThink.exec.executor import observed
        w=self.w
        w.me.update(health=250,max_health=250,reach=9)
        w.mem["power"]=dict(network=3)
        w.frames["inv"]["main"].update(free=20,slots=[[1,"stone-wall",3],[2,turn.POLE,5]])
        z=self.z
        z["bounds"]=[-85,-42,0,43]
        z.update(posts=[[.5,.5]])
        pts=[[-6.5,.5],[.5,.5],[7.5,.5]]
        p=build(w,"rail-outpost",[part(turn.POLE,*pt) for pt in pts])
        def add(pt,unit):
            return install(w,p["id"],turn.POLE,pt,unit,electric_net=3,wires_checked=True,supply=2.5,
                           type="electric-pole",wires=[],wire_reach=7.5)
        def wire(a,b):
            a["wires"].append(dict(unit=b["unit"],pos=b["pos"]))
            b["wires"].append(dict(unit=a["unit"],pos=a["pos"]))
        a,old,b=[add(q,i+1) for i,q in enumerate(pts)]
        wire(old,a)
        wire(old,b)
        old["circuit_wires"]={"green":1}
        self.assertFalse(turn.propose(w,self.bus,"main"))
        old.pop("circuit_wires")
        count=0
        wires=[]
        for i in range(8):
            step=turn.propose(w,self.bus,"main")
            self.assertIsNotNone(step)
            if step.name=="place":
                self.assertNotEqual(step.expect["pos"][0],.5)
                add(step.expect["pos"],100+i)
                count+=1
            elif step.name=="link_poles":
                self.assertIsNone(check(w,step))
                self.assertFalse(observed(w,step))
                wire(*[w.find(u) for u in step.expect["units"]])
                wires.append(step)
                self.assertTrue(observed(w,step))
                self.assertTrue(check(w,step))
            else:
                break
        self.assertEqual(count,2)
        self.assertEqual(len(wires),3)
        self.assertEqual(step.name,"pickup")
        self.assertIsNone(check(w,step))
        a["wires"].pop()
        self.assertTrue(check(w,step))
        wire(a,w.find(wires[0].args["target"]))
        self.assertIsNone(check(w,step))
        turn.acknowledge(w,step)
        self.assertEqual(len(p["parts"]),4)
        self.assertNotIn([.5,.5],[position(r) for r in p["parts"]])

    def test_only_a_fresh_survived_contact_can_unlock_a_second_pass(self):
        w=self.w
        w.me.update(health=250,max_health=250)
        w.mem.update(deaths=[])
        target=[32.5,.5]
        w.view.update(enemies=[["biter-spawner","unit-spawner",*target,430.8]])
        m=dict(start_hp=1192,shot=target,target=target,deaths=0,aiming=w.tick-140,push=True)
        siege.confirm_hits(w,m)
        self.assertFalse(m.get("cleared"))
        w.local["raids"]=[m]
        self.assertIsNone(siege.damage(w,target))
        m.update(returned=True)
        self.assertEqual(siege.damage(w,target),(1192,431))
        w.view["enemies"][0][-1]=1180
        self.assertIsNone(siege.damage(w,target))
        w.view.update(enemies=[])
        self.assertIsNone(siege.damage(w,[31.5,.5]))
        m.update(lost=True)
        self.assertIsNone(siege.damage(w,target))
        m.update(lost=False)
        m["wound"]["at"]=w.tick-7200
        self.assertIsNone(siege.damage(w,target))

    def test_empty_assault_posts_are_reused_only_with_a_fresh_identity(self):
        from faiThink.planners import sortie
        from faiThink.social.ownership import check
        w=self.w
        m=dict(target=[60,0],home=[0,0],guns=6,pid="fresh")
        pid=sortie.FIELD+"previous"
        points=[[14,0],[15,3],[16,-4],[10,1],[9,5],[6,-2]]
        p=build(w,pid,[part(siege.TOWER,*q) for q in points],kind="field-guns",push=True)
        for i,q in enumerate(points):
            install(w,pid,siege.TOWER,q,1000+i,ammo=[])
        w.me.update(pos=[9,.5])
        w.frames["inv"]["main"]["slots"]=[[1,siege.AP,84]]
        w.registry.refresh(w)
        m["reload"]=siege.salvage(w,m)
        self.assertEqual(len(m["reload"]),6)
        step=siege.prime_existing(w,m)
        self.assertEqual(step.name,"insert")
        self.assertEqual(step.args["item"],siege.AP)
        self.assertEqual(step.project,pid)
        self.assertIsNone(check(w,step))
        wrong=dict(m,reload=[dict(r,unit=-1) for r in m["reload"]])
        self.assertIsNone(siege.prime_existing(w,wrong))
        w.view["enemies"]=[["medium-biter","unit",14,0]]
        self.assertIsNone(siege.prime_existing(w,m))
        p["owner"]="other"
        self.assertFalse(siege.salvage(w,m))
        p["owner"]="self"
        for e in w.registry.local(w.surface,siege.TOWER):
            e["ammo"]=[[siege.AP,14]]
        self.assertEqual(siege.carry(w,m),0)
        for e in w.registry.local(w.surface,siege.TOWER):
            e["last"]=w.tick-18001
        self.assertGreater(siege.carry(w,m),0)
