"""Confine territory to visible cells and replay real cliff placement checks."""
import gzip
import json
from pathlib import Path
import unittest
import fieldmap
import foreman
import geo
import survey
import territory


class Territory(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        root=Path(__file__).resolve().parents[1]
        cls.frames=json.loads(gzip.decompress((root/"data/volcanic-observation.json.gz").read_bytes()))
        cls.game=json.loads((root/"data/volcanic-belt-check.json").read_text(encoding="utf8"))

    def test_safe_land(self):
        area=survey.from_view(self.frames["kept"])
        self.assertTrue(area["territory_checked"])
        rows=area['rows']
        self.assertGreater(sum(line.count('.') for line in rows),24000)
        self.assertGreater(sum(line.count('^') for line in rows),500)
        for i,(surveyed,game) in enumerate(zip(rows,self.game["rows"],strict=True)):
            self.assertFalse([x for x,c in enumerate(surveyed)if c=='.' and game[x]!='.'],i)
        self.assertEqual(geo.size("cliff-vulcanus"),(2,1))

    def test_lost(self):
        a=survey.from_view(self.frames['lost'])
        self.assertEqual(len(a['territory']),24)
        self.assertEqual(survey.analyze(a)['dangerous'],24*1024)

    def test_chart(self):
        v=dict(surface="vulcanus",t=100,chunks=[[-1,0],[0,0]],grid=['?...'],origin=[-2,0],entities=[])
        self.assertTrue(survey.from_view(v)['truncated'])
        state={"self":{"surface":"vulcanus"},"inv":[],"view":v}
        self.assertEqual(foreman.advance(dict(kind="line"),state)["stage"],"observe")
        chart=dict(t=100,surface="vulcanus",territory=[[-1,0,"territory"]],chunks=v["chunks"])
        full=territory.include_chart(v,chart)
        self.assertEqual(survey.from_view(full)["rows"],['?!..'])
        self.assertFalse(territory.verified(territory.include_chart(v,dict(chart,t=90))))
        self.assertFalse(territory.verified(territory.include_chart(v,dict(chart,chunks=[[-1,0]]))))
        self.assertTrue(territory.verified(territory.include_chart(v,dict(chart,territory={}))))
        safe=dict(v,territory_checked=True,territory=[])
        self.assertEqual(fieldmap.merge([full,safe])["rows"],["?!.."])
        self.assertEqual(fieldmap.merge([full,dict(safe,t=102)])["rows"],["?..."])

    def test_boundaries(self):
        self.assertIn((2286,3039),survey.cliff_tiles(2286,3042.5,[2285.12890625,3040.69140625,2289.37109375,3042.80859375,.125]))
        with self.assertRaises(ValueError):survey.cliff_tiles(1,2,[0,0,1e6,3,0])
        with self.assertRaises(ValueError):territory.overlay([list('..')],0,0,dict(surface='vulcanus',territory=[[False,0]]))
