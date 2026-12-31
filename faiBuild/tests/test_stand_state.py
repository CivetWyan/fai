"""Restoring the test console must never recreate or alter the factory."""
import copy
import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch, Mock
import contextlib

import stand_state as store
import web


class Stand(unittest.TestCase):
    def setUp(self):
        folder=tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root=Path(folder.name)
        self.path=self.root/"__pycache__"/"test-stand-8767.json"
        self.request=dict(item="iron-gear-wheel",per_min=12,supply={"iron-ore":40},teleport=True,
                          unrelated="PRIVATE")
        self.cmd=Mock(return_value=json.dumps(dict(seed=8,x=52,y=191,tick=732,index=1,count=84,surface="nauvis")))
        for p in (patch.dict(web.LAST,ctx=None),patch.dict(web.JOB,id=33,started=461.3),
                  patch.object(web,"RECEIPT",self.path),patch.object(web,"HERE",str(self.root)),
                  patch.object(web.IT.rcon_admin,"cmd",self.cmd)):
            p.start()
            self.addCleanup(p.stop)

    def build(self,q=None):
        q=q or self.request
        c=web.prepare(q)
        item=c["item"]
        self.assertTrue(c["fd"]["validation"]["ok"])
        d=c["d"]
        c.update(area=store._area(c),built=len(d["place"]),dx=0,dy=0,feeds=list(c["pl"]["base_inputs"]),
                 sinks=[item],blocked=[],metered={})
        for n in set(c["pl"]["base_inputs"]) & set(c["pl"]["supply_limits"]):
            ps=[[407.5,403.5]]
            c["metered"][n]=dict(fluid=web.P.is_fluid(n),positions=ps,stations=[dict(positions=ps,share=1)])
        if web.P.is_fluid(item):c["fluid_output"]=[("pipe",408.5,405.5)]
        elif c["world"]!="space":c["sink_chests"]={item:[[408.5,405.5]]}
        c["late_seed"]=[s for s in c["fd"].get("seed",[]) if s.get("after")]
        with patch.object(web.IT,"build",return_value=c),contextlib.redirect_stdout(io.StringIO()):
            web.do_build(dict(q,teleport=False))
        return c

    def test_restores_same_record_no_visit(self):
        c=self.build()
        self.assertNotIn("PRIVATE",self.path.read_text(encoding="utf8"))
        self.assertNotIn("teleport",self.path.read_text(encoding="utf8"))
        self.assertTrue(c["metered"])
        with patch.object(web.IT,"use_surface") as use,patch.object(web.IT,"build") as build:
            web.LAST["ctx"]=None
            self.assertTrue(web.enable_resume(8767))
            use.assert_not_called()
            build.assert_not_called()
        self.assertEqual(web.JOB["id"],33)
        self.assertEqual(web.JOB["result"]["metered_inputs"],["iron-ore"])
        self.assertIsNone(web.JOB["result"]["teleport"])
        for k in ("sink_chests","area","metered","stand_identity","item","per_min"):
            self.assertEqual(web.LAST["ctx"][k],c[k])
        self.assertTrue(all("find_entities_filtered" in p.args[0] and "create" not in p.args[0]
                            and "teleport" not in p.args[0] for p in self.cmd.call_args_list))

    def test_unavailable_after_change_or_rollback(self):
        c=self.build()
        for change in (dict(tick=729),dict(index=3),dict(seed=4),dict(x=53),dict(count=87)):
            with self.subTest(change=change),patch.object(web.IT,"measure")as op,patch.object(web,"teleport") as visit:
                self.cmd.return_value=json.dumps(dict(c["stand_identity"],**change))
                with self.assertRaises(ValueError):web.do_measure({})
                self.assertIn("error",web.visit_last())
                op.assert_not_called()
                visit.assert_not_called()
                with self.assertRaises(ValueError):store.restore(self.path,web.prepare,self.cmd)
        self.cmd.return_value="{}"
        web.LAST["ctx"]=None
        self.assertFalse(web.enable_resume(8767))
        self.assertIn("未恢复",web.visit_last()["error"])

    def test_invalid_records_do_not_reach_game(self):
        self.build()
        row=json.loads(self.path.read_text(encoding="utf8"))
        self.cmd.reset_mock()
        for mode in ("drop","request","sink","station","names","seed","offset","digest"):
            r=copy.deepcopy(row)
            if mode=="drop":del r["runtime"]["sink_chests"]["iron-gear-wheel"]
            if mode=="request":r["request"]["per_min"]=13
            if mode=="sink":r["runtime"]["sink_chests"]["iron-gear-wheel"][0][1]="8)}"
            if mode=="station":r["runtime"]["metered"]["iron-ore"]["positions"][0][0]=-222
            if mode=="names":r["runtime"]["sink_chests"]["x"]=[[400.5,400.5]]
            if mode=="seed":r["runtime"]["late_seed"]=[dict(after="wrong")]
            if mode=="offset":r["runtime"]["dx"]=3
            if mode!="digest":
                r.pop("checksum")
                r["checksum"]=store._digest(r)
            else:r["job_id"]=44
            self.path.write_text(json.dumps(r),encoding="utf8")
            with self.subTest(mode=mode),self.assertRaises(ValueError):
                store.restore(self.path,web.prepare,self.cmd)
        self.cmd.assert_not_called()

    def test_rebuild_and_incomplete_run(self):
        self.build()
        with patch.object(web.IT,"build",side_effect=RuntimeError("interrupted")),self.assertRaises(RuntimeError):
            web.do_build(self.request)
        self.assertIsNone(store.restore(self.path,web.prepare,self.cmd))
        c=self.build(dict(item="agricultural-science-pack",planet="gleba",per_min=10))
        self.assertTrue(c["late_seed"])
        def measure(ctx,*_):
            self.assertIsNone(store.restore(self.path,web.prepare,self.cmd))
            ctx["late_seed"].clear()
            return {},{}
        with patch.object(web.IT,"measure",side_effect=measure):web.do_measure({})
        self.assertFalse(store.restore(self.path,web.prepare,self.cmd)[0]["late_seed"])

    def test_other_destinations(self):
        for item,planet in (("light-oil","fulgora"),("space-science-pack","space-platform")):
            r=self.build(dict(item=item,planet=planet,per_min=15))
            check=store.restore(self.path,web.prepare,self.cmd)
            self.assertEqual(check[0]["item"],r["item"])
            self.assertIn("fb-"+("space" if planet=="space-platform" else planet),self.cmd.call_args.args[0])
        self.cmd.reset_mock()
        self.assertFalse(web.enable_resume(8759))
        self.cmd.assert_not_called()
