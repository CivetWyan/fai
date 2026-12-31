"""Offline coverage for the test console's automatic and manual visits."""
import contextlib
import io
import json
import unittest
from unittest.mock import patch

import web


EM = dict(planet="fulgora", item="electromagnetic-science-pack", per_min="20",
          layout="rows", orient="south-east", teleport=True)


class VisitTests(unittest.TestCase):
    def setUp(self):
        self.ctx = web.prepare(EM)
        self.ctx.update(built=len(self.ctx["d"]["place"]), feeds=[], sinks=[EM["item"]])
        last = patch.dict(web.LAST, ctx=None)
        last.start()
        self.addCleanup(last.stop)
        cmd = patch.object(web.IT.rcon_admin, "cmd")
        self.cmd = cmd.start()
        self.addCleanup(cmd.stop)

    def build(self, **options):
        with patch.object(web.IT, "build", return_value=self.ctx), contextlib.redirect_stdout(io.StringIO()):
            return web.do_build(dict(EM, **options))

    def test_fulgora_uses_product_end_with_offset_for_both_buttons(self):
        self.ctx.update(dx=3, dy=-2)
        goal = web.visit_point(self.ctx)
        self.assertIn(goal, [(e["x"] + 3, e["y"] - 2) for e in self.ctx["d"]["place"]
                             if e.get("recipe") == EM["item"]])
        self.assertGreater(goal[1] - web.centre(self.ctx)[1], 40)
        self.cmd.return_value = json.dumps(dict(surface="fb-fulgora", target=goal, players=[
            dict(name="online", status="moved", surface="fb-fulgora", x=goal[0], y=goal[1]-2)]))
        with patch.object(web.IT, "SURFACE", "game.surfaces['fb-gleba']"):
            result = self.build()
            self.assertEqual(web.visit_last(), result["teleport"])
            self.assertEqual(web.IT.SURFACE, "game.surfaces['fb-gleba']")
        self.assertEqual(result["teleport"]["moved"], 1)
        self.assertEqual(result["teleport"]["status"], "ok")
        first, second = self.cmd.call_args_list
        self.assertEqual(first, second)
        self.assertIn("game.surfaces['fb-fulgora']", first.args[0])
        self.assertNotIn("create_surface", first.args[0])

    def test_manual_visit_after_opt_out_and_empty_server(self):
        result = self.build(teleport=False)
        self.assertEqual(result["teleport"]["status"], "off")
        self.cmd.assert_not_called()
        self.cmd.return_value = '{"surface":"fb-fulgora","players":{}}'
        visit = web.visit_last()
        self.assertEqual((visit["status"], visit["moved"], visit["players"]), ("empty", 0, []))

    def test_failed_or_view_only_is_never_counted_as_moved(self):
        statuses = ["moved", "already", "failed", "view"]
        self.cmd.return_value = json.dumps(dict(surface="fb-fulgora", players=[
            dict(name=str(i), status=status) for i, status in enumerate(statuses)]))
        visit = self.build()["teleport"]
        self.assertEqual((visit["status"], visit["moved"]), ("failed", 1))

    def test_unconfirmed_visit_does_not_lose_the_line(self):
        for response in (TimeoutError("timeout"), "Cannot execute command", '{"error":"missing surface"}'):
            self.cmd.side_effect = [response]
            result = self.build()
            self.assertEqual(result["built"], self.ctx["built"])
            self.assertEqual(result["teleport"]["status"], "failed")
            self.assertTrue(result["teleport"]["error"])
            self.assertIs(web.LAST["ctx"], self.ctx)

    def test_no_visit_during_rebuild(self):
        web.LAST["ctx"] = self.ctx
        with web.SCENE:
            self.assertIn("error", web.visit_last())
        self.cmd.assert_not_called()

    def test_output_port_and_centre_fallbacks(self):
        c = dict(self.ctx, item="water", dx=5, dy=-9,
                 d=dict(place=[dict(x=4, y=6)], ports=[dict(item="water", kind="output", belt_tile=[8, 12])]))
        self.assertEqual(web.visit_point(c), (13.5, 3.5))
        c["d"]["ports"] = []
        self.assertEqual(web.visit_point(c), (9, -3))

    def test_surface_selection_is_independent_of_previews(self):
        for planet, surface in (("nauvis", "game.surfaces[1]"), ("space-platform", "p.name=='fb-space'"),
                                ("vulcanus", "'fb-vulcanus'"), ("gleba", "'fb-gleba'"), ("aquilo", "'fb-aquilo'")):
            self.assertIn(surface, web.visit_script(dict(self.ctx, o={"planet": planet})))
        with self.assertRaises(ValueError):
            web.visit_script(dict(self.ctx, o={"planet": "other"}))


if __name__ == "__main__":
    unittest.main()
