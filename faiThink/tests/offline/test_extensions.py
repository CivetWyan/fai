"""Regression gates on the actual factory interfaces and craft counters."""
from unittest import TestCase
from unittest.mock import Mock, patch
from faiThink.planners.branches import BLUE, IRON, fork, junction, oil_block, research_row
from faiThink.skills.base import part
from faiThink.skills.bus_meter import sample
from faiThink.plan.district import fuel
from faiThink.tests.offline.helpers import world


class Extensions(TestCase):
    def test_real_branches_and_lab_access(self):
        for b in (fork("fuel","coal",120),junction("iron",IRON),oil_block(),research_row()):
            for i in range(4):
                rotated=b.move(i,-10,16)
                self.assertEqual(len(rotated.cells()),len(b.cells()))
                self.assertFalse(any(r["item"].endswith("-chest") for r in rotated.rows))
        self.assertEqual({p["item"] for p in oil_block().ports},{"coal","sulfur","plastic-bar"})
        self.assertEqual({p["item"] for p in research_row().ports},{"packs",BLUE})

    def test_extension_keeps_unconnected_belt_ends_clear(self):
        from faiThink.planners.branches import outlets_to_protect,terminal
        from faiThink.planners.bus_blocks import Block
        b=Block("base")
        b.add("transport-belt",27,-15,"north")
        b.add("transport-belt",29,-15,"north")
        port=terminal(b.rows[-1],"supply",IRON,100)
        self.assertEqual(outlets_to_protect(b,[port]),{(27,-16)})

    def test_blue_uses_two_packs_per_finished_craft(self):
        w=world()
        pos=[2.5,3.5]
        row=dict(name="assembling-machine-2",unit=923423,pos=pos,recipe=BLUE,products_finished=10)
        w.by_pos[tuple(pos)]=[row]
        p=w.registry.register("blue",w.surface,w.tick,"belt-science",[part(row["name"],*pos)],
                              product=BLUE,meters=[pos],target=15,transport="belt")
        p.update(status="commissioning")
        w.registry.installed(w.surface,row,"blue",w.tick)
        with patch.object(w.registry,"sample") as counter:
            sample(w,p)
            self.assertEqual(counter.call_args.args[3],20)
            row["unit"]+=1
            w.view["t"]+=1
            sample(w,p)
            self.assertNotIn("meter_counts",p)

    def test_power_recovery_only_services_starter(self):
        w=world()
        w.registry.projects["bus-power"]={"status":"running"}
        w.registry.local=Mock(return_value=[dict(project="bus-power",status="no_fuel",last=w.tick)])
        with patch("faiThink.plan.district.maintenance") as repair:
            self.assertIs(fuel(w),repair.return_value)
            repair.assert_called_once_with(w,boilers_only=True)
