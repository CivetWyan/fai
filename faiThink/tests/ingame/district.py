"""Independent T2 throughput rig. Only for the private 'works' fixture, never for play."""
import json
import sys
import time

from faiThink.tests.ingame.server import PROFILES, ROOT, docker
from faiThink.skills.base import DELTAS, direction, footprint


def command():
    profile = "works"
    info = json.loads(docker("inspect","fai-think-"+profile).stdout)[0]
    port = PROFILES[profile][1]
    if (info["Config"]["Labels"].get("faiThink.local") != profile or
            info["NetworkSettings"]["Ports"]["27015/tcp"] !=
            [{"HostIp":"127.0.0.1","HostPort":str(port)}]):
        raise ValueError("需要隔离的 works 测试服")
    sys.path.insert(0,str(ROOT.parent/"faiDo"/"client"))
    import rcon_admin
    pw = (ROOT/"run/tests/works/config/rconpw").read_text().strip()

    def call(script):
        spec = 'if #game.connected_players>0 then error("fixture in use") end '
        reply = rcon_admin.cmd("/sc "+spec+" ".join(script.splitlines()),port=port,pw=pw)
        if "error" in reply.lower() or "cannot" in reply.lower():
            raise ValueError(reply[:450])
        return reply.strip()
    return call


def deploy(blocks, extra=None, speed=5):
    run = command()
    label = "factory-" + str(time.time_ns())
    techs = ["steam-power","electronics","automation-science-pack","automation","logistics",
             "electric-mining-drill","fast-inserter","logistic-science-pack"]
    print(label,flush=True)
    res = run(f"""
        local s=game.create_surface('{label}',{{width=512,height=512,peaceful_mode=true}})
        s.request_to_generate_chunks({{0,0}},6) s.force_generate_chunk_requests()
        for _,e in pairs(s.find_entities()) do if e.valid then e.destroy() end end
        local t={{}}
        for x=-180,179 do for y=-180,179 do t[#t+1]={{name='grass-1',position={{x,y}}}} end end
        s.set_tiles(t,true)
        local f=game.create_force('{label}')
        for _,n in ipairs({{{','.join(map(repr,techs))}}}) do f.technologies[n].researched=true end
        storage.works={{id='{label}',start=game.tick}}
        rcon.print(s.name)
    """)
    if res != label:
        raise RuntimeError("fixture did not confirm new surface "+res)
    rows=[r for b in blocks for r in b.rows]
    water=[]
    ore=[]
    for r in rows:
        if r["item"]=="offshore-pump":
            dx,dy=DELTAS[r["direction"]]
            x,y=next(iter(footprint(r)))
            for i in range(1,4):
                for j in range(-1,2):
                    water.append([x+dx*i+dy*j,y+dy*i-dx*j])
        if r["item"]=="electric-mining-drill":
            for x,y in footprint(r):
                ore.append([r["section"],x+.5,y+.5])
    prefix=f"local s=game.surfaces['{label}'] local f=game.forces['{label}'] "
    def lua(obj):
        return json.dumps(obj,separators=(',',':')).replace('[','{').replace(']','}')
    run(prefix+f"local t={{}} for _,p in ipairs({lua(water)}) do t[#t+1]={{name='water',position=p}} end s.set_tiles(t,true)")
    for start in range(0,len(ore),60):
        run(prefix+f"for _,p in ipairs({lua(ore[start:start+60])}) do s.create_entity{{name=p[1],position={{p[2],p[3]}},amount=4000}} end")
    specs=[[r['item'],r['x'],r['y'],direction(r["direction"]),r.get("type",""),r.get("recipe","")] for r in rows]
    for start in range(0,len(specs),40):
        batch=specs[start:start+40]
        reply=run(prefix+f"""
            local c=0
            for _,a in ipairs({lua(batch)}) do
              local q={{name=a[1],position={{a[2],a[3]}},direction=a[4],force=f}}
              if a[5]~='' then q.type=a[5] end
              local e=s.create_entity(q)
              if not e then error('failed '..a[1]..' '..a[2]..','..a[3]) end
              if a[6]~='' then e.set_recipe(a[6]) end
              c=c+1
            end rcon.print(c)""")
        if reply != str(len(batch)):
            raise ValueError((start,reply))
    if extra:
        run(prefix+extra)
    print(run(prefix+f"""
        local b=s.find_entities_filtered{{name='boiler'}}[1]
        b.insert{{name='coal',count=50}}
        for _,n in ipairs({{'automation-2','steel-processing','steel-axe','engine','fluid-handling',
                           'oil-gathering','electric-energy-distribution-1','logistics-2'}}) do
           f.add_research(n)
        end
        storage.works.start=game.tick
        game.speed={speed}
        rcon.print(#s.find_entities_filtered{{force=f}}..' entities, start='..game.tick)"""))
    return label


STATUS = """
local id=storage.works.id local s=game.surfaces[id] local f=game.forces[id]
local st={} for name,num in pairs(defines.entity_status) do st[num]=name end
local report={} local produced={}
for _,e in pairs(s.find_entities_filtered{force=f,type={'assembling-machine','mining-drill','furnace','boiler','lab','generator'}}) do
 local t=e.type local k=e.name
 if t=='assembling-machine' or t=='furnace' then
  local r=e.get_recipe() if r then k=r.name end
  produced[k]=(produced[k] or 0)+e.products_finished
 end
 local x=report[k] or {} report[k]=x local z=st[e.status] or 'unknown' x[z]=(x[z] or 0)+1
end
rcon.print(helpers.table_to_json{tick=game.tick,seconds=(game.tick-storage.works.start)/60,
 research=f.current_research and f.current_research.name, progress=f.research_progress,report=report,counts=produced})
"""


if __name__=="__main__":
    import argparse
    p=argparse.ArgumentParser()
    p.add_argument("--deploy",action="store_true")
    p.add_argument("--status",action="store_true")
    args=p.parse_args()
    if args.deploy:
        from faiThink.bus_preview import preview_world
        from faiThink.planners.bus_layout import plan
        w,_=preview_world(ROOT/"tests/fixtures/red.json.gz")
        blocks,_=plan(w)
        deploy(blocks)
    if args.status:
        print(command()(STATUS))
