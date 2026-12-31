"""Check the bundled data and public interfaces without a Wiki archive."""
import json
from pathlib import Path
import subprocess
import sys
import unittest
from urllib.parse import urlencode
import xml.etree.ElementTree as ET

from faiWiki.graph.server import EDGES, GRAPH, NODES, query, response_for
from faiWiki.graph.snapshot import read_graph

ROOT = Path(__file__).resolve().parents[2]


class PortableWiki(unittest.TestCase):
    def test_names_evidence_and_references(self):
        nodes, edges, aliases = read_graph()
        self.assertEqual(aliases["铁板"], aliases["iron plate"])
        self.assertTrue(all(name in nodes for name in aliases.values()))
        self.assertTrue(all(edge["source"] in nodes and edge["target"] in nodes for edge in edges))
        for n in nodes.values():
            self.assertNotIn("icon", n)
            self.assertTrue(n["source"].startswith(("https://wiki.factorio.com/", "https://github.com/wube/")))

    def test_badges_work_without_local_media(self):
        for path in GRAPH.badges:
            status, body, kind = response_for(path)
            self.assertEqual((status, kind), (200, "image/svg+xml"))
            self.assertTrue(ET.fromstring(body).tag.endswith("svg"))
        for path in ("/media/file.png", "/../../README.md", "/badges/../index.html", "/data/wiki.sqlite"):
            self.assertEqual(response_for(path)[0], 404)

    def test_lookup_and_bounds(self):
        path = "/api/query?" + urlencode(dict(q="铁板", direction="out", kind="生产设备"))
        data = json.loads(response_for(path)[1])
        self.assertEqual(data, query("Iron plate", direction="out", kind="生产设备"))
        self.assertEqual({n["label"] for n in data["nodes"]}, {"铁板", "石炉", "钢炉", "电炉"})
        self.assertIn("suggestions", query("missing-entity"))
        self.assertEqual(response_for("/api/query?hops=invalid")[0], 400)
        limited = query("铁板", hops=7, limit=10)
        self.assertEqual(limited["hops"], 4)
        self.assertTrue(limited["truncated"])
        self.assertEqual(len(limited["nodes"]), 10)
        self.assertEqual(limited["totalEdges"], len(EDGES))
        self.assertEqual(limited["totalNodes"], len(NODES))

    def test_build_can_read_packaged_graph(self):
        raw = subprocess.check_output([sys.executable, "-S", "faiBuild/build_reference.py",
                                       "--kb", "faiWiki", "--check-wiki"], cwd=ROOT)
        result = json.loads(raw)
        self.assertEqual(result["nodes"], len(NODES))
        self.assertGreater(result["mapped"], 0)
