"""Reserve the export science return before the next rocket workshops are routed."""
import base64
import json
import zlib
from unittest import TestCase

from faiThink.core.registry import position
from faiThink.io.faibuild import FaiBuild
from faiThink.planners import pack_loop as loop
from faiThink.planners.branches import research_row
from faiThink.planners.bus_blocks import tile
from faiThink.planners.site_select import Site
from faiThink.skills.base import DELTAS,footprint
from faiThink.tests.offline.test_long_run import board,build


def campus(turns):
    w=board()
    block=research_row(12,expand=True).move(turns,0,0)
    pad=[row for row in block.rows if row.get("reserve_pad")]
    build(w,loop.LABS,[row for row in block.rows if row not in pad])
    landing=build(w,loop.PAD,pad,outlet=position(pad[-1]))
    landing["status"]="reserved"
    return w,block


class PackReturn(TestCase):
    def test_reservation_keeps_all_required_lab_inlets(self):
        for i in range(4):
            w,b=campus(i)
            plan=loop.proposal(w)
            self.assertIsNotNone(plan)
            free=plan["reserve"]
            self.assertFalse(free & set().union(*(footprint(r) for r in b.rows)))
            self.assertFalse(free & {tile(q["feed_from"]) for q in b.ports})
            self.assertLessEqual(free,Site(w).busy)
            start=next(iter(plan["belt"]))
            path=set()
            cell=start
            while cell not in path:
                path.add(cell)
                u,v=DELTAS[plan["belt"][cell]]
                cell=cell[0]+u,cell[1]+v
            self.assertEqual(cell,start)
            self.assertEqual(path,set(plan["belt"]))
            self.assertEqual(len(plan["existing"]),36)
            origin=footprint(w.registry.projects[loop.PAD]["parts"][-1])
            for (x,y),spec in plan["arms"].items():
                u,v=DELTAS[spec["direction"]]
                self.assertIn((x+u,y+v),origin)
                self.assertEqual((x-u,y-v),spec["reader"])
                self.assertIn(spec["reader"],path)
                self.assertTrue(any(max(abs(x-a),abs(y-b))<=2 for a,b in plan["poles"]))

    def test_independent_filters_and_full_belt_readers(self):
        w,_=campus(1)
        plan=loop.proposal(w)
        code=FaiBuild()._call("pack_loop","gates",plan)
        bp=json.loads(zlib.decompress(base64.b64decode(code[1:])))["blueprint"]
        self.assertEqual(len(bp["wires"]),5)
        self.assertEqual(len(bp["entities"]),10)
        self.assertEqual(len({v for a,_,b,_ in bp["wires"] for v in (a,b)}),10)
        for a,_,b,_ in bp["wires"]:
            arm,reader=[bp["entities"][j-1] for j in (a,b)]
            signal=arm["control_behavior"]["circuit_condition"]
            self.assertEqual(signal["first_signal"]["name"],arm["filters"][0]["name"])
            self.assertEqual(signal["constant"],24)
            self.assertEqual(reader["control_behavior"]["circuit_contents_read_mode"],2)
        with self.assertRaises(ValueError):
            FaiBuild()._call("pack_loop","gates",plan,1000)

    def test_no_extra_tiles_in_unrelated_districts(self):
        w,_=campus(0)
        w.registry.projects[loop.PAD]["outlet"][0]+=1
        self.assertFalse(loop.reserved(w))
        self.assertFalse(loop.reserved(board()))


class CommissionLoop(TestCase):
    def site(self,orientation=0):
        from unittest.mock import Mock,patch
        from faiThink.skills.base import direction
        w,_=campus(orientation)
        self.enterContext(patch.object(w,"fresh",return_value=True))
        w.frames["research"]["researched"]=["circuit-network","fast-inserter"]
        w.mem["goal"]="auto"
        lab=w.registry.projects[loop.LABS]
        tail=loop.proposal(w)["tail"]
        end=next(r for r in lab["parts"] if tile(position(r))==tail)
        e=dict(name=end["item"],unit=101,pos=position(end),dir=direction(end["direction"]))
        w.registry.installed(w.surface,e,loop.LABS,w.tick)
        w.by_pos[tuple(e["pos"])]=[e]
        draft=loop.expansion(w)
        self.assertIsNotNone(draft)
        from faiThink.skills.pack_loop import prepare
        end,face=loop.divider(w,draft[0])
        q=position(end)
        row=dict(name=end["item"],unit=102,pos=q,dir=direction(end["direction"]))
        w.registry.installed(w.surface,row,loop.LABS,w.tick)
        w.by_pos[tuple(q)]=[row]
        ready,step=prepare(w,Mock())
        self.assertFalse(ready)
        self.assertEqual((step.name,step.args),("rotate",dict(entity=102)))
        self.assertEqual(step.expect["value"],direction(face))
        self.assertNotIn(loop.PID,w.registry.projects)
        self.assertNotEqual(end["direction"],face)
        row["dir"]=direction(face)
        self.assertEqual(prepare(w,Mock()),(False,None))
        self.assertEqual(end["direction"],face)
        p=w.registry.projects[loop.PID]
        self.assertEqual(len(p["parts"]),84)
        self.assertFalse(loop.expansion(w))
        self.assertIsNotNone(loop.proposal(w))
        self.assertFalse(any(r["item"]=="inserter" for r in w.registry.projects[loop.PAD]["parts"]))
        for unit,r in enumerate(p["parts"],200):
            row=dict(name=r["item"],unit=unit,pos=position(r),dir=direction(r["direction"]),
                     wires_checked=True,use_filters=False)
            w.registry.installed(w.surface,row,loop.PID,w.tick)
            w.by_pos[tuple(row["pos"])]=[row]
            w.view["entities"].append(row)
            w.view["entities_total"]=len(w.view["entities"])
        p["status"]="installed"
        return w,p,e

    def test_complete_loop_in_each_rotation_before_turning_tail(self):
        from faiThink.skills import pack_loop as gates
        from faiThink.skills.base import direction
        for turn in range(4):
            w,p,e=self.site(turn)
            plan=loop.proposal(w)
            ready,move=gates.inspect(w)
            self.assertFalse(ready)
            self.assertEqual(move.name,"rotate")
            self.assertEqual(move.args["entity"],101)
            self.assertEqual(move.expect["value"],(e["dir"]+4)%16)
            for arm in p["parts"][-5:]:
                spec=plan["arms"][tile(position(arm))]
                self.assertEqual((direction(arm["direction"])-direction(spec["direction"]))%16,
                                 0 if arm["accepts"]==loop.WHITE else 4)

    def test_five_distinct_gates_then_release_only_the_counted_shipment(self):
        from faiThink.skills import pack_loop as gates
        from faiThink.exec.executor import observed
        from faiThink.social.ownership import check
        from faiThink.planners.orbit import decode
        from copy import deepcopy
        w,p,end=self.site(1)
        end["dir"]=(end["dir"]+4)%16
        w.me["pos"]=position(p["parts"][-3])
        for arm in p["parts"][-5:]:
            item=arm["accepts"]
            ready,load=gates.inspect(w)
            self.assertFalse(ready)
            self.assertEqual(load.name,"import_blueprint")
            self.assertIsNone(check(w,load))
            bp=decode(load.args["string"])
            self.assertEqual(len(bp["entities"]),2)
            self.assertEqual(bp["entities"][1]["filters"][0]["name"],item)
            gates.dispatched(w,load)
            w.frames["inv"]["cursor_bp"]=dict(label=load.expect["label"],entity_count=2)
            _,paste=gates.inspect(w)
            self.assertEqual(paste.name,"place_blueprint")
            self.assertIsNone(check(w,paste))
            shifted=deepcopy(paste)
            shifted.args["x"]+=1
            self.assertIsNotNone(check(w,shifted))
            gates.dispatched(w,paste)
            self.assertFalse(observed(w,paste))
            a=w.at(position(arm))
            b=w.at(arm["reader"])
            a.update(use_filters=True,filters=[item],filter_mode="whitelist",stack_override=1,
                     circuit_wires={"red":{"wires":[{"unit":b["unit"]}]}},
                     circuit=dict(enable_disable=True,condition=dict(first=["item",item],cmp="<",constant=24)))
            b.update(circuit_wires={"red":{"wires":[{"unit":a["unit"]}]}},
                     circuit=dict(read_contents=True,read_contents_mode=2))
            self.assertTrue(observed(w,paste))
            a["stack_override"]=3
            self.assertFalse(observed(w,paste))
            a["stack_override"]=1
            _,stow=gates.inspect(w)
            self.assertEqual(stow.name,"stow_hand")
            w.frames["inv"].pop("cursor_bp")
        self.assertEqual(gates.inspect(w),(True,None))
        pad=w.registry.projects[loop.PAD]
        depot=dict(name="cargo-landing-pad",pos=pad["outlet"],unit=999)
        w.registry.installed(w.surface,depot,loop.PAD,w.tick)
        w.by_pos[tuple(depot["pos"])]=[depot]
        arm=p["parts"][-4]
        item=arm["accepts"]
        manifest=dict(kind="export",planet="nauvis",kit={item:100},pad_unit=999)
        self.assertEqual(gates.release(w,manifest),(False,None))
        manifest.update(received=w.tick,receipt={item:100})
        ready,move=gates.release(w,manifest)
        self.assertFalse(ready)
        self.assertTrue(move.args["reverse"])
        self.assertIsNone(check(w,move))
        self.assertNotIn(item,p["received"])
        w.at(position(arm))["dir"]=move.expect["value"]
        self.assertEqual(gates.release(w,manifest),(True,None))
        self.assertEqual(gates.retained(w,manifest,999),{})
        later=dict(manifest,kit={"metallurgic-science-pack":100})
        self.assertEqual(gates.retained(w,later,999),{item:100})
        self.assertEqual(gates.retained(w,later,888),{})
        self.assertEqual(gates.inspect(w),(True,None))
