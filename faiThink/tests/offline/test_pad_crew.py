from unittest import TestCase
from unittest.mock import Mock,patch

from faiThink.core.registry import slot_key
from faiThink.plan import pad_crew
from faiThink.planners.pack_loop import PAD,PID,LABS,WHITE
from faiThink.skills.base import part
from faiThink.tests.offline.test_launch_window import base
from faiThink.tests.offline.test_long_run import build


class PadCrew(TestCase):
    def setUp(self):
        w,s,_=base()
        e=w.registry.owned[slot_key(w.surface,s["silo"])]
        self.w=w
        self.silo=s
        self.building=e
        s.update(departures=[dict(first=True)])
        e["rocket_observation"]=dict(state="building_rocket",parts=24,tick=w.tick)
        build(w,LABS,[part("transport-belt",5.5,3.5)])
        self.pad=build(w,PAD,[part("cargo-landing-pad",14,14)],kind="landing",transport="belt",outlet=[14,14])
        self.pad["status"]="reserved"
        ship=dict(index=1,location=w.surface,surface="platform-1",hub=dict(unit=555))
        self.line=w.registry.register("orbit-white-1",ship["surface"],w.tick,"orbital",[part("asteroid-collector",3.5,1.5)],
                origin=w.surface,hub=555,index=1,silo_id=s["id"],product=WHITE,plan={"entities":12})
        w.frames["research"]["researched"].extend(("circuit-network","fast-inserter"))
        for name,value in (("platform",ship),("paid_handover",False)):
            mock=patch.object(pad_crew,name,return_value=value)
            mock.start()
            self.addCleanup(mock.stop)

    def run_crew(self):
        return pad_crew.service(self.w,Mock())

    def test_while_a_rocket_is_building_keep_the_only_pad_reserved_until_gates_are_ready(self):
        with patch.object(pad_crew.pack_loop,"prepare",return_value=(False,"turn")):
            self.assertEqual(self.run_crew(),"turn")
            self.line["hub"]=111
            self.assertIsNone(self.run_crew())
            self.line["hub"]=555
            self.silo.update(packing={"remaining":{}})
            self.assertIsNone(self.run_crew())
            del self.silo["packing"]
            self.building["rocket_observation"].update(parts=49)
            self.assertIsNone(self.run_crew())
            self.assertEqual(self.pad["status"],"reserved")

    def test_finish_loop_before_pad_and_never_request_before_commissioning(self):
        w=self.w
        loop=build(w,PID,[part("fast-inserter",6.5,3.5)],transport="belt")
        loop["status"]="building"
        with patch.object(pad_crew,"construct",side_effect=lambda wm,p:p["id"]), \
                patch.object(pad_crew.pack_loop,"prepare",return_value=(True,None)), \
                patch("faiThink.skills.landing.landing",return_value="receive") as recv:
            self.assertEqual(self.run_crew(),PID)
            loop["status"]="installed"
            self.assertEqual(self.run_crew(),PAD)
            self.pad.update(status="installed")
            self.assertIsNone(self.run_crew())
            recv.assert_not_called()
            self.line.update(started=w.tick)
            self.assertEqual(self.run_crew(),"receive")
            recv.assert_called_once_with(w,on_first_batch=True)
            self.pad["received"]=100
            self.assertIsNone(self.run_crew())
