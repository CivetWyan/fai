"""Boundary between the authoritative game autosave and controller receipts."""
import copy
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from faiThink.core.registry import slot_key
from faiThink.core.rewind import checkpoint, match_factory, resume_directory
from faiThink.core.store import Store, latest, save_base, save_dir
from faiThink.skills.base import part
from faiThink.tests.offline.test_long_run import board, build
from faiThink.tests.offline.test_science_stall import install


def factory():
    w=board()
    w.status.update(server_tick=20200,mirror_tick=20200,map_tick=20000)
    w.mem.update(tick=19000,goal="auto",research=sorted(w.done))
    w.frames["world"]={"players":[]}
    kinds=["transport-belt","small-electric-pole","inserter"]
    parts=[part(kinds[i%3],i+.5,10.5) for i in range(32)]
    build(w,"bus-test",parts)
    for i,r in enumerate(parts[:30]):
        install(w,"bus-test",r["item"],[i+.5,10.5],777+i)
    for e in w.registry.owned.values():
        e.update(first=18000,last=19000)
    return w


class LocalRollback(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        temp=TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root=Path(temp.name)
        self.w=factory()
        self.server=dict(name="Test",port=34210,host="127.0.0.1")
        self.w.cfg=dict(self.w.cfg,server=self.server)
        self.path=save_dir(self.server,19000,root=self.root)

    def save(self):
        w=self.w
        with Store(self.path) as s:
            s.commit(19000,"snapshot",{},w.mem)
            w.mem.update(tick=19990,pending=dict(step="walk"))
            s.commit(19990,"intent",{},w.mem)
            w.mem.pop("pending")
            w.mem.update(tick=20600)
            for i in (30,31):
                install(w,"bus-test",("transport-belt" if i==30 else "small-electric-pole"),[i+.5,10.5],777+i)
            s.commit(20600,"result",{},w.mem)
        # The first piece was saved in game. The second was placed later.
        w.by_pos.pop((31.5,10.5))

    async def test_new_generation_reconciles_only_the_visible_half_of_a_run(self):
        self.save()
        w=self.w
        async def start(perception):
            perception.wm.__dict__.update(w.__dict__)
        with patch("faiThink.core.rewind.Perception.start",start):
            path=await resume_directory(w.cfg,None,w.status,None,root=self.root)
        self.assertNotEqual(path,self.path)
        self.assertEqual(latest(save_base(self.server,root=self.root)),path)
        with Store(path) as s:
            saved=s.load()
            self.assertNotIn("pending",saved)
            self.assertEqual(saved["tick"],20200)
            self.assertEqual(len(saved["owned"]),31)
            self.assertNotIn(slot_key(w.surface,[31.5,10.5]),saved["owned"])
            self.assertEqual(s.recent("autosave_recovery",1)[0]["checkpoint"],19000)
        with Store(self.path) as s:
            self.assertEqual(len(s.load()["owned"]),32)

    def test_rejects_another_world_multiplayer_and_older_science(self):
        self.save()
        pair=checkpoint(self.path/"world.sqlite",self.w.status)
        self.assertIsNotNone(pair)
        state,last=pair
        state["research"].append("unknown-tech")
        self.assertIsNone(match_factory(self.w,state,last))
        state["research"].pop()
        self.w.frames["world"]["players"]=[dict(name="Another",connected=True)]
        self.assertIsNone(match_factory(self.w,state,last))
        self.w.frames["world"]["players"].clear()
        for e in self.w.view["entities"]:
            e["unit"]+=100
        self.assertIsNone(match_factory(self.w,state,last))

    def test_ring_is_bounded_and_ignores_bad_or_stale_data(self):
        state=copy.deepcopy(self.w.mem)
        with Store(self.path) as store:
            for tick in range(19000,109000,900):
                state["tick"]=tick
                store.commit(tick,"snapshot",{},state)
            self.assertEqual(store.db.execute("SELECT count(*) FROM recovery").fetchone()[0],64)
            with store.db:
                store.db.execute("UPDATE recovery SET state=?",(b"not an archive",))
        self.assertIsNone(checkpoint(self.path/"world.sqlite",self.w.status))
        self.assertIsNone(checkpoint(self.path/"world.sqlite",dict(map_tick=102000,server_tick=102300)))

    async def test_unrelated_map_never_imports_receipts(self):
        self.save()
        w=self.w
        async def start(perception):
            perception.wm.status.update(w.status)
        with patch("faiThink.core.rewind.Perception.start",start):
            path=await resume_directory(w.cfg,None,w.status,None,root=self.root)
        with Store(path) as s:
            self.assertFalse(s.load())
