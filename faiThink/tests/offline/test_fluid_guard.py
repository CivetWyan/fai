from unittest import TestCase

from faiThink.core.registry import position,slot_key
from faiThink.plan import fluid_repair
from faiThink.planners.fluid_guard import check_contacts,redundant
from faiThink.skills.base import part
from faiThink.skills.district import survey
from faiThink.social.ownership import check
from faiThink.tests.offline.test_long_run import board,build,install


def header():
    w=board()
    w.mem["goal"]="auto"
    w.frames["inv"]["main"]["free"]=4
    pipes=[part("pipe",i+.5,2.5) for i in range(6)]
    pipes[0].update(fluid="water",interface="input")
    machine=part("assembling-machine-2",3.5,.5,"south",recipe="concrete")
    plant=build(w,"bus-concrete",pipes+[machine],kind="belt-line",district="concrete")
    feed=build(w,"bus-fluid-concrete",[part("pipe-to-ground",.5,3.5,"north",fluid="water")])
    oil=build(w,"defence",[part("pipe",4.5,3.5,fluid="crude-oil")])
    for project in (plant,feed,oil):
        for r in project["parts"]:
            attrs=(dict(dir=0,recipe="concrete") if r is machine else dict(fluid=[["crude-oil",100]]))
            install(w,project["id"],r["item"],position(r),100+len(w.view["entities"]),**attrs)
    # The last two straight pipes are beyond the planned south-facing port.
    def ref(e):
        return {k:e[k] for k in ("name","unit","pos")}
    w.at([4.5,2.5])["links"]=dict(S=ref(w.at([4.5,3.5])))
    w.registry.refresh(w)
    return w,plant,feed


class Header(TestCase):
    def test_facing_machine_keeps_its_pipe_and_discards_a_dead_end(self):
        w,plant,feed=header()
        rows=plant["parts"]
        self.assertEqual({r["x"] for r in redundant(rows)},{5.5,4.5})
        self.assertEqual(survey(w,plant)[1].name,"rotate")
        w.at([3.5,.5])["dir"]=8
        self.assertIsNone(survey(w,plant)[1])
        rows[0]["interface"]="output"
        self.assertFalse(redundant(rows))

    def test_single_open_side_and_direct_contact(self):
        w=board()
        line=build(w,"oil",[part("pipe-to-ground",.5,.5,"east",fluid="crude-oil")])
        pipe=part("pipe",1.5,.5,fluid="water")
        with self.assertRaises(ValueError):
            check_contacts(w,[pipe])
        line["parts"][0]["direction"]="north"
        check_contacts(w,[pipe])
        line["parts"][0]["item"]="pipe"
        with self.assertRaises(ValueError):
            check_contacts(w,[pipe])
        pipe["fluid"]="crude-oil"
        check_contacts(w,[pipe])

    def test_cut_first_never_remove_the_shared_oil_source(self):
        w,plant,feed=header()
        count=w.mem["factory_bus"]["count"]
        steps=[]
        for i in range(8):
            step=fluid_repair.propose(w)
            if step is None:
                break
            self.assertEqual(step.name,"pickup")
            self.assertIsNone(check(w,step))
            steps.append(step.expect["pos"])
            w.mem.update(step.effects)
            e=w.find(step.args["entity"])
            w.view["entities"].remove(e)
            w.by_pos.pop(tuple(e["pos"]))
            w.registry.owned.pop(slot_key(w.surface,e["pos"]))
        self.assertEqual(steps[0],[4.5,2.5])
        self.assertEqual(len(steps),7)
        self.assertTrue(w.registry.owns(w.surface,w.at([4.5,3.5])))
        self.assertEqual(len(plant["parts"]),5)
        self.assertEqual((plant["remaining"],feed["remaining"]),(4,1))
        self.assertEqual(w.mem["factory_bus"]["count"],count-2)
        self.assertNotIn(fluid_repair.KEY,w.mem)

    def test_refuse_foreign_joints_and_changed_units(self):
        w,p,f=header()
        w.mem["shared"]=True
        self.assertIsNone(fluid_repair.propose(w))
        w.mem["shared"]=False
        w.at([4.5,3.5])["unit"]+=1
        self.assertIsNone(fluid_repair.propose(w))
        self.assertEqual(len(p["parts"]),7)
