"""A second unloading station should draw from an idle belt, not duplicate a mine."""
from unittest import TestCase
from unittest.mock import patch

from faiThink.core.registry import slot_key
from faiThink.plan import rail_reserve
from faiThink.planners import fields
from faiThink.planners.bus_blocks import Block
from faiThink.skills.base import part
from faiThink.tests.offline.test_long_run import board,build,install


def district():
    w=board()
    w.frames["research"]["researched"]=["railway"]
    bus=w.mem["factory_bus"]
    bus["stages"]["low-density-structure"]=[]
    ore="copper-ore"
    w.registry.projects["trunk"]=dict(id="trunk",kind="rail-network",surface=w.surface,owner="self",
        inlet=[280,-60],outlet=[50,-60],produced_tick=w.tick,status="running",product="crude-oil")
    for i in range(2):
        name=("bus-mine-"+ore,"bus-second-"+ore)[i]
        rows=[part(fields.DRILL,-50+j*4,8+4*i) for j in range(6)]
        rows.append(part("transport-belt",-52.5,9.5+4*i,section=ore,material=ore))
        build(w,name,rows,kind="belt-mine")
        for j in range(6):
            install(w,name,fields.DRILL,[-50+j*4,8+4*i],110+10*i+j,
                    status="working" if not i or j==1 else "no_minable_resources")
        q=install(w,name,"transport-belt",[-52.5,9.5+4*i],142+i,dir=0)
    name="bus-second-copper-plate"
    rows=[part("stone-furnace",-50+j*3,26,section="copper-plate") for j in range(9)]
    build(w,name,rows,kind="belt-smelt",product="copper-plate")
    for j in range(9):
        install(w,name,"stone-furnace",[-50+j*3,26],200+j,status="working" if j==0 else "no_ingredients")
    key="reserve-copper-ore-1"
    spare=key+"#ore-2"
    rows=[part(fields.DRILL,340+4*j,-170,ore_outlet=spare) for j in range(12)]
    rows.append(part("transport-belt",337.5,-173.5,"west",ore_outlet=spare,material=ore))
    build(w,"bus-"+key,rows,kind="belt-mine",resource=ore)
    for j in range(12):
        install(w,"bus-"+key,fields.DRILL,[340+4*j,-170],300+j,status="waiting_for_space_in_destination")
    install(w,"bus-"+key,"transport-belt",[337.5,-173.5],333)
    bus["spares"]=[dict(block=spare,kind="output",item=ore,flow="west",belt=[337.5,-173.5],
                         feed_from=[336.5,-173.5],feed_per_min=360,ore_bank=key)]
    return w


class RailReserve(TestCase):
    def test_distinct_ores_can_share_track_and_still_need_independent_stations(self):
        w=district()
        order=rail_reserve.demand(w)
        self.assertEqual((order["parent"],order["ore"],order["index"]),("trunk","copper-ore",1))
        w.registry.projects["trunk"]["switch_hold"]=dict(tick=w.tick)
        self.assertIsNone(rail_reserve.demand(w))

    def test_other_bank_damage_is_not_a_license_to_cut_an_unverified_outlet(self):
        w=district()
        w.registry.owned.pop(slot_key(w.surface,[337.5,-173.5]))
        self.assertIsNone(rail_reserve.demand(w))
        w=district()
        for e in w.registry.local(w.surface,"stone-furnace"):
            e["status"]="no_fuel"
        self.assertIsNone(rail_reserve.demand(w))

    def test_reuse_has_one_receipt_and_no_fallback_belt_across_entire_map(self):
        w=district()
        sh=rail_reserve.demand(w)
        port,providers=next(fields.outlets(w,sh["ore"],300))
        free={(336,-174),(335,-174),(-52,13)}
        key="reserve-copper-ore-2"
        args=(w,None,[],free,port,providers,sh["ore"],1)
        with patch("faiThink.planners.rail_haul.haul",return_value=None) as dry:
            self.assertIsNone(fields.reuse(*args,key=key,shared=sh))
            self.assertEqual(dry.call_args.kwargs["shared_with"],"trunk")
        block=Block(key)
        with patch("faiThink.planners.rail_haul.haul",return_value=(
                [block],[dict(source=key,item=sh["ore"],rail_project=dict(shared_with="trunk"))])):
            blocks,edges=fields.reuse(*args,key=key,shared=sh)
        receipt={}
        fields.connect_receipt(receipt,edges)
        self.assertEqual(receipt["source_projects"],["bus-reserve-copper-ore-1"])
        self.assertEqual(receipt["ore_source"],port["block"])
        self.assertEqual(len(list(fields.split_rows(w,receipt))),12)
        fields.save_outlets(w.mem["factory_bus"],blocks,edges)
        self.assertFalse(w.mem["factory_bus"]["spares"])
