"""No transfers against a train schedule GUI, a rail under the engine or a moving train."""
from pathlib import Path
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch
import sys


class Charge(TestCase):
    def setUp(self):
        with patch.object(sys,"path",[str(Path(__file__).resolve().parents[3]/"faiDo/client"),*sys.path]):
            import skills as s
        self.s=s
        self.engine=e=dict(unit=401,name="locomotive",pos=[111,-31],speed=0,train_id=45,fuel=[])
        self.train=t=dict(id=45,manual=True,speed=0,front_stock=401)
        self.me=me={}
        self.slots=slots=[[1,"coal",50]]
        self.hp=SimpleNamespace(perc=dict(view=dict(trains=[t],entities=[e]),
                                self=me,inv=dict(main=dict(slots=slots))),mirror_tick=1)
        self.sent=[]
        self.hover="locomotive"
        def pick(hp,item):
            n=slots[0][2]
            slots.clear()
            me["cursor"]=dict(name=item,count=n)
            return me["cursor"]
        def action(hp,*acts,**kw):
            for act in acts:
                if act==s.A.selected_entity_cleared():
                    me.pop("selected",None)
                elif act in (s.A.selected_entity_changed_unit(401),s.A.selected_entity_changed(*e["pos"])):
                    me["selected"]=[self.hover,e["pos"]]
                elif act==s.A.clear_cursor():
                    slots.append([1,"coal",me.pop("cursor")["count"]])
                elif act in (s.A.fast_entity_split(True),s.A.fast_entity_transfer(True)):
                    self.sent.append(act)
                    hand=me.pop("cursor")
                    qty=hand["count"] if act==s.A.fast_entity_transfer(True) else (hand["count"]+1)//2
                    if qty<hand["count"]:
                        me["cursor"]=dict(name="coal",count=hand["count"]-qty)
                    e["fuel"]=[["coal",qty-1]]
                else:
                    self.fail("unexpected GUI action")
        self.enterContext(patch.multiple(s,pick_to_cursor=pick,do=action,wait_fresh=lambda *a:True,
                    approach=lambda *a,**k:None,check_cancel=lambda _:None))

    def test_half_is_read_back_both_sides_and_cannot_be_repeated(self):
        s=self.s
        self.assertEqual(s._stationary_fuel(self.hp,401,"coal",25,45)["inserted"],25)
        self.assertEqual(self.sent,[s.A.fast_entity_split(True)])
        with self.assertRaises(s.SkillError):
            s._stationary_fuel(self.hp,401,"coal",25,45)

    def test_wrong_selection_releases_hand_and_never_clicks(self):
        s=self.s
        self.hover="straight-rail"
        with self.assertRaises(s.SkillError):
            s._stationary_fuel(self.hp,401,"coal",25,45)
        self.assertEqual(self.slots,[[1,"coal",50]])
        self.assertFalse(self.sent)
        self.train["manual"]=False
        with self.assertRaises(s.SkillError):
            s._stationary_fuel(self.hp,401,"coal",25,45)
        self.assertFalse(self.sent)

    def test_whole_starter_stack(self):
        s=self.s
        self.slots[0][2]=20
        self.assertEqual(s._stationary_fuel(self.hp,401,"coal",20,45)["inserted"],20)
        self.assertEqual(self.sent,[s.A.fast_entity_transfer(True)])
