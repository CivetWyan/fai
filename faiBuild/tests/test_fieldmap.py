"""Only current, visible, non-conflicting ground may be used for planning."""
from pathlib import Path
import sys
import unittest
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))

import fieldmap
import projects
import project_web
import survey
import terrain
import yard


def view(t=10,x=0,y=0,grid=(".....",".....","....."),**opts):
    return dict(t=t,origin=[x,y],grid=list(grid),surface="nauvis",**opts)


class Fieldmap(unittest.TestCase):
    def test_merge_sample(self):
        req=next(x['request']for x in project_web.examples()if x['id']=='mosaic')
        q=project_web.run(req)
        r=q['result']
        a=q['view']['area']
        self.assertTrue(r['validation']['ok'],r['validation'])
        self.assertIn('resurvey',r['requires'])
        self.assertEqual(r['per_min'],300)
        self.assertEqual(r['observations']['pending'],96)
        self.assertEqual(r['observations']['overlap'],96)
        self.assertEqual(r["service_routes"][0]['width'],3)
        for e in r['design']['place']:
            self.assertTrue(all(terrain.zone(a,t)=='.'for t in yard.tiles(e)))
        self.assertEqual(terrain.zone(a,(-22,0)),'A')
        self.assertEqual(terrain.zone(a,(9,0)),'R')
        self.assertEqual(terrain.zone(a,(-19,-7)),'!')
        self.assertEqual(terrain.zone(a,(-15,0)),'~')

    def test_visibility(self):
        a=view(t=11,x=-2,grid=["?...."])
        b=view(t=12,x=-2,grid=[".w?##"])
        self.assertEqual(fieldmap.merge([b,a])['rows'],['.~.##'])
        self.assertEqual(fieldmap.merge([b,a],max_age=0)['rows'],['.~?##'])
        self.assertEqual(fieldmap.merge([a,b],bounds=[-1,-1,2,2])['rows'],['???','~.#','???'])
        with self.assertRaises(ValueError):fieldmap.merge([a,b],at_tick=10)
        with self.assertRaises(ValueError):fieldmap.merge([a,b],at_tick=22,max_age=5)

    def test_overlap_conflict(self):
        old=view(t=11,x=-2,grid=[".w.w."])
        now=view(t=11,x=-2,grid=[".##.."])
        self.assertEqual(fieldmap.merge([now,old])['rows'],['.##~.'])
        self.assertEqual(fieldmap.merge([old,now])['rows'],['.##~.'])
        now.update(t=16)
        self.assertEqual(fieldmap.merge([now,old])['rows'],['.##..'])
        now.update(t=20,entities_total=100)
        out=fieldmap.merge([now,old])
        self.assertEqual(out['rows'],['?????'])
        self.assertEqual(out["observations"]["clipped"],1)
        old.update(t=21)
        self.assertEqual(fieldmap.merge([now,old])['rows'],['.~.~.'])

    def test_invalid(self):
        for a in ([view(),dict(view(),surface="vulcanus")],[],[view(None)], [view(),view(x=900000)]):
            self.assertEqual(projects.call(kind_request(a))['status'],'blocked')
        with self.assertRaises(ValueError):survey.normalize(dict(views=[view()],rows=['...']))

    def test_clipped_resources(self):
        v=view(resources=[dict(name="iron-ore",count=6,tiles=[[1,1,22]])])
        self.assertTrue(survey.from_view(v)['truncated'])
        v["resource_grid"]=[".RR..",".R..R",".R..R"]
        a=survey.from_view(v)
        self.assertEqual(a["resource_coverage"],"grid")
        self.assertEqual(a["snapshot_tick"],10)
        self.assertEqual(survey.analyze(a)["free_tiles"],9)
        self.assertEqual(survey.analyze(fieldmap.merge([v]))["free_tiles"],9)
        self.assertEqual(survey.analyze(fieldmap.merge([v],keep_resources=False))["free_tiles"],15)
        v["entities_total"]=10
        self.assertTrue(survey.from_view(v)['truncated'])
        v['resource_grid']=["R"]
        with self.assertRaises(ValueError):survey.from_view(v)

    def test_retained_observations(self):
        a=view(20,x=0,enemies=[["moving","unit",4,1]])
        b=view(30,x=5)
        area=fieldmap.merge([a,b],clearance=2)
        self.assertEqual(terrain.zone(area,(6,1)),'!')
        self.assertEqual(terrain.zone(area,(7,1)),'.')
        area=fieldmap.merge([a,b],clearance=2,max_age=9)
        self.assertEqual(terrain.zone(area,(6,1)),'.')
        self.assertEqual(terrain.zone(area,(4,1)),'?')
        self.assertEqual(area["observations"]["expired"],1)

    def test_maintenance_access(self):
        s=dict(start=[-3,0],end=[3,0])
        a=dict(origin=[-4,-1],rows=['.........','....~....','.........'],access=[s])
        x=survey.normalize(a)
        self.assertEqual(x,survey.normalize(x))
        self.assertEqual(x['access_tiles'],9)
        self.assertEqual(survey.analyze(x)['free_tiles'],17)
        with self.assertRaises(ValueError):survey.normalize(dict(a,access=[dict(s,radius=1)]))
        with self.assertRaises(ValueError):survey.normalize(dict(a,inputs=[dict(item='ice',tile=[-3,0])]))

    def test_pad_seen(self):
        v=view(entities=[dict(type='cargo-landing-pad',pos=[1,1],name='cargo-landing-pad')])
        self.assertTrue(fieldmap.merge([v])['pad_seen'])
        q=projects.call(dict(kind='landing',area=dict(views=[v]),requests={'iron-plate':1000}))
        self.assertEqual(q["status"],"blocked")
        self.assertIn("existing_slots",q["error"])


def kind_request(views):
    return dict(kind='survey',area=dict(views=views))


if __name__=="__main__":unittest.main()
