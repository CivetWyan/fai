"""Replay real overlapping views without needing any game client or save."""
import gzip
import json
from pathlib import Path
import unittest

import batch_work
import foreman
import reconcile
import survey


class ObservedFactory(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        p = Path(__file__).resolve().parents[1]/'data'/'observed-factory.json.gz'
        data = json.loads(gzip.decompress(p.read_bytes()))
        cls.factory = data['design']
        cls.frames = data['frames']
        bp, cls.index = reconcile._mapped(cls.factory)
        cls.edges = list(batch_work.links(bp,cls.index))

    def check_view(self, name):
        sample = self.frames[name]
        site = foreman.inspect_site(self.factory,sample)
        self.assertEqual(site['built'],2444)
        self.assertEqual(site['mismatches'],[])
        self.assertEqual(site['conflicts'],0)
        _, obs = survey.capture(sample)
        centers = {(r['name'],*r['pos']):r for r in obs['entities'] if r.get('pos')}
        seen = {i:centers[(s['item'],s['x'],s['y'])] for i,(_,s) in self.index.items()}
        wires = batch_work.audit(self.index,self.edges,seen)
        self.assertEqual(wires['missing']+wires['pending']+wires['disputed'],0)
        return site,wires

    def test_full(self):
        site, wires = self.check_view('spExtra')
        self.assertEqual(site['interface_counts'],{'connected':15})
        self.assertFalse(site['rescan'])
        self.assertEqual(wires['by_kind'],{k:{'confirmed':n}for k,n in
                         [('power',283),('circuit',103),('tunnel',20)]})

    def test_summarized(self):
        for name in ('spDense','spBoundary'):
            site, wires = self.check_view(name)
            self.assertEqual(site['interface_counts'],{'connected':13,'details':2})
            self.assertTrue(site['rescan'])
            self.assertGreater(wires['unknown'],0)
            self.assertTrue(wires['rescan'])

    def test_hidden(self):
        site = foreman.inspect_site(self.factory,self.frames['spBlind'])
        self.assertEqual(site['built'] + site['missing'],0)
        self.assertEqual(site['unknown'],2444)
        self.assertEqual(site['interface_counts'],{'hidden':15})
        self.assertTrue(site['rescan'])
