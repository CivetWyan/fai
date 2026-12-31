import sys,os
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "faiDo", "client"))
import rcon_admin
x0,y0,x1,y1=map(int,sys.argv[1:5]); surf=sys.argv[5] if len(sys.argv)>5 else "1"
S="game.surfaces[%s]"%(surf if surf.isdigit() else "'%s'"%surf)
print(rcon_admin.cmd('/sc local A={["transport-belt"]="v",["inserter"]="i",["fast-inserter"]="f",["long-handed-inserter"]="l",["small-electric-pole"]="+",["medium-electric-pole"]="+",["infinity-chest"]="C",["steel-chest"]="S",["electric-energy-interface"]="E",["underground-belt"]="u",["splitter"]="s",["pipe"]="=",["pipe-to-ground"]="o",["infinity-pipe"]="I"} local B={[0]="^",[4]=">",[8]="v",[12]="<"} local s=%s for y=%d,%d do local l="" for x=%d,%d do local e=s.find_entities_filtered{area={{x+0.1,y+0.1},{x+0.9,y+0.9}}}[1] local c="." if e then c=A[e.name] or "#" if e.type=="transport-belt" then c=B[e.direction] end end l=l..c end rcon.print(string.format("%%4d ",y)..l) end' % (S,y0,y1,x0,x1)))
