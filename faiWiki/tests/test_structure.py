import contextlib
import importlib.util
import io
import json
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path

MODULE_PATH = Path(__file__).resolve().parents[1] / "scripts" / "structure.py"
SPEC = importlib.util.spec_from_file_location("structure", MODULE_PATH)
structure = importlib.util.module_from_spec(SPEC)
sys.modules[SPEC.name] = structure
SPEC.loader.exec_module(structure)


class WikiSyntaxTests(unittest.TestCase):
    def test_infobox_nested_quality_and_duplicate_fields_are_lossless(self):
        raw = """{{Infobox
|health={{Quality|200|260|320|380|500}}
|recipe=Time, 1 + [[Iron plate|iron]], 2
|extra=<nowiki>a|b=c</nowiki>
|health=<!-- explanation | = -->300
}}"""
        fields = structure.infobox_fields(raw)
        self.assertEqual([p["key"] for p in fields], ["health", "recipe", "extra", "health"])
        self.assertEqual(fields[0]["value"], "{{Quality|200|260|320|380|500}}")
        self.assertEqual(fields[2]["value"], "<nowiki>a|b=c</nowiki>")
        self.assertEqual(fields[3]["value"], "<!-- explanation | = -->300")

    def test_glossary_aliases_nested_values_and_comments(self):
        raw = """<includeonly>{{#switch:{{{1|}}}
<!-- a section | ignored=ignored -->
| Iron plate = 铁板
| Alias | Real name = {{Translation|x=y|fallback}}
| #default={{{1}}}
}}</includeonly>"""
        records = structure.translation_entries(raw)
        self.assertEqual([r["key"] for r in records], ["Iron plate", "Alias", "Real name"])
        self.assertEqual(records[-1]["value_raw"], "{{Translation|x=y|fallback}}")

    def test_recipe_explicit_equation_and_unknowns(self):
        result = structure.parse_recipe("Time, 0.5 + Wood, 4 = Wooden chest, 1", "recipe")
        self.assertEqual(result["parse_status"], "explicit_equation")
        self.assertEqual(result["outputs"][0]["name"], "Wooden chest")
        self.assertEqual(result["inputs"][0]["amount"], 0.5)
        unknown = structure.parse_recipe("Time, {{Quality|1|2}} + Iron, 2", "space-age-recipe")
        self.assertEqual(unknown["parse_status"], "unparsed")
        self.assertEqual(unknown["raw"], "Time, {{Quality|1|2}} + Iron, 2")
        simple = structure.parse_recipe("Iron plate, 0.25", "recycling-results")
        self.assertNotIn("outputs", simple)
        self.assertEqual(simple["components"][0]["amount"], 0.25)

    def test_language_only_uses_known_suffixes(self):
        self.assertEqual(structure.language_title("Iron plate/zh"), ("zh", "Iron plate"))
        self.assertEqual(structure.language_title("Iron plate/zh-tw"), ("zh-tw", "Iron plate"))
        self.assertEqual(structure.language_title("Tutorial:Modding tutorial/Gangsir"), ("en", "Tutorial:Modding tutorial/Gangsir"))
        self.assertEqual(structure.language_title("Archive:Iron plate/fr"), ("fr", "Archive:Iron plate"))

    def test_icon_only_links_keep_ingredients_and_table_structure(self):
        raw = """<h2 id="Recipe">生产配方</h2><table><caption>材料</caption>
<tr><th rowspan="2">输入</th><td><a href="/Iron_ore/zh" title="Iron ore/zh"><img src="/images/Iron_ore.png"></a><span>2</span></td></tr>
<tr><td colspan="2">{{text}}</td></tr></table><script>bad()</script>"""
        plain, tables = structure.parse_html(raw, {"Iron ore": "铁矿"})
        self.assertIn("铁矿2", plain)
        self.assertNotIn("bad()", plain)
        self.assertEqual(tables[0]["rows"][0][0]["rowspan"], "2")
        self.assertEqual(tables[0]["rows"][1][0]["colspan"], "2")
        self.assertEqual(tables[0]["rows"][0][1]["links"][0]["title"], "Iron ore/zh")
        self.assertEqual(tables[0]["rows"][0][1]["images"][0]["src"], "/images/Iron_ore.png")

    def test_chunks_are_bounded_and_keep_tail(self):
        text = "# Title\n\n" + "甲" * 7001 + "\n\n## Details\nLast fact."
        chunks = list(structure.chunk_text(text, max_chars=1000, overlap=100))
        self.assertTrue(chunks)
        self.assertTrue(all(len(chunk) <= 1000 for _, chunk in chunks))
        self.assertIn("Last fact.", chunks[-1][1])
        self.assertEqual(chunks[-1][0], "Title / Details")
        self.assertTrue(all(len(chunk) > 100 for _, chunk in chunks[:-1]))

    def test_tab_context_follows_each_base_and_expansion_table(self):
        raw = '<div><ul class="tabber"><li class="tab-head tab-head-1" data-name="Base game">Base game</li><li class="tab-head tab-head-2" data-name="Space Age">Space Age</li></ul><table class="tab tab-1"><tr><td>base value</td></tr></table><table class="tab tab-2"><tr><td>expansion value</td></tr></table></div>'
        plain, tables = structure.parse_html(raw)
        self.assertEqual([table["context"] for table in tables], ["Base game", "Space Age"])
        self.assertIn("## Base game\n\nbase value", plain)
        self.assertIn("## Space Age\n\nexpansion value", plain)


def page(pageid, title, ns, content, revid=None):
    return {"pageid": pageid, "title": title, "ns": ns, "revisions": [{"revid": revid or pageid * 10, "timestamp": "2026-11-14T00:00:00Z", "slots": {"main": {"content": content, "contentmodel": "wikitext"}}}]}


class BuildTests(unittest.TestCase):
    def test_build_provenance_current_inventory_recipes_and_chinese_search(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            for relative in ("raw/pages", "raw/meta", "raw/rendered"):
                (root / relative).mkdir(parents=True)
            pages = [
                page(1, "Iron plate", 0, "{{:Infobox:Iron plate}}\nIron plate source."),
                page(2, "Iron plate/zh", 0, "{{Translation verification|revisionID=10}}\n铁板来源。"),
                page(3, "Infobox:Iron plate", 3002, "{{Infobox|internal-name=iron-plate|prototype-type=item|recipe=Time, 3.2 + Iron ore, 1|stack-size=100|health={{Quality|1|2}}}}"),
                page(4, "Template:Translation/zh", 10, "{{#switch:{{{1|}}}|Iron plate=铁板|Iron ore=铁矿|Iron plate=incorrect duplicate|#default={{{1}}}}}"),
                page(5, "Deleted page", 0, "not in snapshot"),
                page(6, "Outdated download", 0, "old source", 60),
                page(7, "Stale rendered page", 0, "current source [[iron plate]] {{:Infobox:iron plate}}", 70),
                page(8, "Alias", 0, "#REDIRECT [[Iron plate]]"),
                page(9, "Infobox:Iron axe", 3002, "{{Infobox|internal-name=iron-axe|prototype-type=tool}}"),
                page(10, "Archive:Iron axe", 3004, "Historical Iron axe."),
                page(11, "Iron axe", 0, "#REDIRECT [[Archive:Iron axe]]"),
                page(12, "Infobox:Someone/workbench", 3002, "{{Infobox|internal-name=fictional-item}}"),
            ]
            for record in pages:
                (root / "raw/pages" / f"{record['pageid']}.json").write_text(json.dumps(record))
            inventory = [{"pageid": p["pageid"], "title": p["title"], "ns": p["ns"], "lastrevid": 61 if p["pageid"] == 6 else p["revisions"][0]["revid"]} for p in pages if p["pageid"] != 5]
            (root / "raw/meta/inventory.json").write_text(json.dumps(inventory))
            for pageid, revid, text in ((1, 10, "<h2>Iron plate</h2><p>Iron plate rendered.</p>"), (2, 20, '<h2>铁板</h2><a title="Iron ore/zh"><img></a>'), (7, 69, "<p>wrong old rendered content</p>")):
                rendered = {"parse": {"pageid": pageid, "revid": revid, "text": text, "categories": [{"category": "Materials"}], "links": [{"title": "Iron plate", "ns": 0}]}}
                (root / "raw/rendered" / f"{pageid}.json").write_text(json.dumps(rendered))
            with contextlib.redirect_stdout(io.StringIO()):
                report = structure.build(root)
            self.assertEqual(report["counts"]["pages"], 10)
            self.assertEqual(report["counts"]["retained_raw_files_outside_inventory"], 1)
            self.assertEqual(report["stale_source_revisions"][0]["page_id"], 6)
            self.assertEqual(report["inventory_missing_page_ids"], [6])
            self.assertEqual(report["counts"]["render_revision_mismatches"], 1)
            connection = sqlite3.connect(root / "wiki.sqlite")
            self.assertEqual(connection.execute("PRAGMA integrity_check").fetchone()[0], "ok")
            self.assertEqual(connection.execute("SELECT text,text_source FROM pages WHERE page_id=7").fetchone(), ("current source [[iron plate]] {{:Infobox:iron plate}}", "wikitext_fallback"))
            self.assertEqual(connection.execute("SELECT text FROM pages WHERE page_id=2").fetchone()[0], "## 铁板\n\n铁矿")
            self.assertEqual(connection.execute("SELECT name_zh FROM entities").fetchone()[0], "铁板")
            self.assertEqual(connection.execute("SELECT value FROM entity_attributes WHERE key='health'").fetchone()[0], "{{Quality|1|2}}")
            self.assertEqual(connection.execute("SELECT COUNT(*) FROM chunks WHERE page_id=8").fetchone()[0], 0)
            self.assertEqual(connection.execute("SELECT is_archive FROM entities WHERE internal_name='iron-axe'").fetchone()[0], 1)
            self.assertEqual(connection.execute("SELECT COUNT(*) FROM entities WHERE internal_name='fictional-item'").fetchone()[0], 0)
            self.assertEqual(report["counts"]["auxiliary_infobox_records"], 1)
            self.assertEqual(connection.execute("SELECT target_page_id FROM relations WHERE source_page_id=7 AND relation_type='template'").fetchone()[0], 3)
            self.assertEqual(connection.execute("SELECT target_page_id FROM relations WHERE source_page_id=7 AND relation_type='link'").fetchone()[0], 1)
            connection.close()
            output = io.StringIO()
            with contextlib.redirect_stdout(output):
                structure.query(root, "铁板", "zh")
            hits = json.loads(output.getvalue())
            self.assertEqual(hits[0]["page_id"], 2)
            output = io.StringIO()
            with contextlib.redirect_stdout(output):
                structure.query(root, "Iron axe")
            self.assertEqual(json.loads(output.getvalue()), [])
            output = io.StringIO()
            with contextlib.redirect_stdout(output):
                structure.query(root, "Iron axe", include_archive=True)
            self.assertEqual(json.loads(output.getvalue())[0]["page_id"], 10)
            exported = [json.loads(line) for line in (root / "exports/pages.jsonl").read_text().splitlines()]
            self.assertTrue(all(row["revision_id"] and row["source_url"] for row in exported))


if __name__ == "__main__":
    unittest.main()
