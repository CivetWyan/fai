"""Guard the mirror against lazily allocating force statistics (Factorio 2.1.26)."""
import unittest
from pathlib import Path


class MirrorProductionTest(unittest.TestCase):
    def test_does_not_allocate_item_stats(self):
        source = (Path(__file__).resolve().parents[2] / "faiDo/client/perception.lua").read_text()
        # Even calling the getter without reading a count changed the CRC at t+1.
        self.assertNotIn("get_item_production_statistics", source)
        self.assertIn('out("production",', source)
