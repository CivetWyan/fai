"""Offline regression checks for snapshot completeness and resume behavior."""
import contextlib
import hashlib
import importlib.util
import io
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock


SPEC = importlib.util.spec_from_file_location(
    "sync_wiki", Path(__file__).resolve().parents[1] / "scripts/sync_wiki.py"
)
sync = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(sync)


def page(pageid=1, title="Iron plate", ns=0, revision=101, **extra):
    return {"pageid": pageid, "title": title, "ns": ns, "lastrevid": revision, **extra}


def source(p, text="An iron plate."):
    return {
        **p,
        "revisions": [{"revid": p["lastrevid"],
                       "sha1": hashlib.sha1(text.encode()).hexdigest(),
                       "slots": {"main": {"content": text, "contentmodel": "wikitext"}}}],
    }


class SyncTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        (self.root / "raw/meta").mkdir(parents=True)
        self.client = Mock(root=self.root)
        self.client.root = self.root
        self.silence = contextlib.redirect_stdout(io.StringIO())
        self.silence.__enter__()
        self.addCleanup(self.silence.__exit__, None, None, None)

    def write_inventory_setup(self, namespaces):
        sync.atomic_json(self.root / "raw/meta/siteinfo.json", {
            "query": {"namespaces": [{"id": ns} for ns in namespaces]}
        })
        (self.root / "raw/meta/robots.txt").write_text("User-agent: *\nDisallow:\n")

    def test_language_filter_keeps_both_chinese_variants_and_english_subpages(self):
        cases = {
            "Iron plate": "en", "Iron plate/zh": "zh", "Iron plate/zh-tw": "zh-tw",
            "Main Page/Latest versions": "en", "Main Page/New content/fr": "fr",
            "Tutorial:Train signals/zh": "zh", "Archive:Rocket control unit/zh": "zh",
        }
        for title, language in cases.items():
            with self.subTest(title=title):
                self.assertEqual(sync.locale(title), language)
        self.assertTrue(sync.reader_page(page(title="Iron plate/zh-tw")))
        self.assertFalse(sync.reader_page(page(title="Iron plate/de")))
        self.assertFalse(sync.reader_page(page(redirect=True)))
        self.assertFalse(sync.reader_page(page(ns=2, title="User:Example")))
        self.assertTrue(sync.reader_page(page(ns=3004, title="Archive:Oil/zh")))

    def test_inventory_exhausts_continuation_before_checkpointing(self):
        self.write_inventory_setup([-1, 0])
        self.client.api.side_effect = [
            {"query": {"pages": [page()]}, "continue": {"gapcontinue": "Steel", "continue": "gapcontinue||"}},
            {"query": {"pages": [page(2, "Steel plate", revision=202)]}},
        ]
        rows = sync.inventory(self.client)
        self.assertEqual({p["pageid"] for p in rows}, {1, 2})
        self.assertEqual(self.client.api.call_count, 2)
        self.assertEqual(self.client.api.call_args.kwargs["gapcontinue"], "Steel")
        cached = sync.read_json(self.root / "raw/meta/namespaces/0.json")
        self.assertTrue(cached["complete"])
        self.assertEqual(len(cached["pages"]), 2)

    def test_failed_inventory_never_creates_complete_namespace_cache(self):
        self.write_inventory_setup([0])
        self.client.api.side_effect = [
            {"query": {"pages": [page()]}, "continue": {"gapcontinue": "Steel"}},
            RuntimeError("interrupted"),
        ]
        with self.assertRaisesRegex(RuntimeError, "interrupted"):
            sync.inventory(self.client)
        self.assertFalse((self.root / "raw/meta/namespaces/0.json").exists())

    def test_inventory_resume_reuses_complete_namespaces_and_deduplicates_moves(self):
        self.write_inventory_setup([0, 3004])
        old = page()
        moved = page(ns=3004, title="Archive:Iron plate")
        sync.atomic_json(self.root / "raw/meta/namespaces/0.json", {"complete": True, "pages": [old]})
        self.client.api.return_value = {"query": {"pages": [moved]}}
        rows = sync.inventory(self.client)
        self.assertEqual(rows, [moved])
        self.assertEqual(self.client.api.call_count, 1)

    def test_source_resume_requires_expected_revision_and_content(self):
        p = page()
        target = self.root / "raw/pages/1.json"
        self.assertFalse(sync.source_good(self.root, p))
        sync.atomic_json(target, source(p))
        self.assertTrue(sync.source_good(self.root, p))
        self.assertFalse(sync.source_good(self.root, page(revision=102)))
        hidden = source(p)
        hidden["revisions"][0]["slots"]["main"] = {"texthidden": True}
        sync.atomic_json(target, hidden)
        self.assertFalse(sync.source_good(self.root, p))

    def test_source_checksum_detects_same_size_tampering(self):
        p = page()
        cached = source(p, "Iron plate")
        target = self.root / "raw/pages/1.json"
        sync.atomic_json(target, cached)
        self.assertTrue(sync.source_good(self.root, p))
        cached["revisions"][0]["slots"]["main"]["content"] = "x" * len("Iron plate")
        sync.atomic_json(target, cached)
        self.assertFalse(sync.source_good(self.root, p))

    def test_sources_use_pinned_revision_ids_and_skip_completed_files(self):
        done, pending = page(), page(2, "Steel plate", revision=202)
        sync.atomic_json(self.root / "raw/pages/1.json", source(done))
        self.client.api.return_value = {"query": {"pages": [source(pending)]}}
        sync.sources(self.client, [done, pending], workers=1)
        self.assertEqual(self.client.api.call_count, 1)
        request = self.client.api.call_args.kwargs
        self.assertEqual(request["revids"], "202")
        self.assertNotIn("titles", request)
        self.assertTrue(sync.source_good(self.root, pending))
        self.assertEqual(sync.read_json(self.root / "raw/meta/source_errors.json"), [])

    def test_missing_source_response_is_reported_and_not_marked_cached(self):
        self.client.api.return_value = {"query": {"pages": []}}
        sync.sources(self.client, [page()], workers=1)
        self.assertFalse(sync.source_good(self.root, page()))
        self.assertEqual(len(sync.read_json(self.root / "raw/meta/source_errors.json")), 1)

    def test_sources_follow_continuation_and_retain_earlier_pages(self):
        first, second = page(), page(2, "Steel plate", revision=202)
        self.client.api.side_effect = [
            {"query": {"pages": [source(first)]}, "continue": {"rvcontinue": "0|202", "continue": "||"}},
            {"query": {"pages": [source(second)]}},
        ]
        sync.sources(self.client, [first, second], workers=1)
        self.assertTrue(sync.source_good(self.root, first))
        self.assertTrue(sync.source_good(self.root, second))
        self.assertEqual(self.client.api.call_count, 2)
        self.assertEqual(self.client.api.call_args.kwargs["rvcontinue"], "0|202")
        self.assertEqual(sync.read_json(self.root / "raw/meta/source_errors.json"), [])

    def test_truncated_source_batch_retries_only_missing_revision(self):
        first, second = page(), page(2, "Steel plate", revision=202)
        self.client.api.side_effect = [
            {"query": {"pages": [source(first)]}, "warnings": {"result": "truncated"}},
            {"query": {"pages": [source(second)]}},
        ]
        sync.sources(self.client, [first, second], workers=1)
        self.assertTrue(sync.source_good(self.root, first))
        self.assertTrue(sync.source_good(self.root, second))
        self.assertEqual(self.client.api.call_args.kwargs["revids"], "202")
        self.assertEqual(sync.read_json(self.root / "raw/meta/source_errors.json"), [])

    def test_wrong_or_hidden_source_revision_is_rejected(self):
        for result in [source(page(revision=999)), {**page(), "revisions": [{"revid": 101, "slots": {"main": {"texthidden": True}}}]}]:
            with self.subTest(result=result):
                self.client.api.return_value = {"query": {"pages": [result]}}
                sync.sources(self.client, [page()], workers=1)
                self.assertFalse(sync.source_good(self.root, page()))
                self.assertFalse((self.root / "raw/pages/1.json").exists())
                self.assertEqual(len(sync.read_json(self.root / "raw/meta/source_errors.json")), 1)

    def test_render_revision_mismatch_is_not_cached(self):
        self.client.api.return_value = {"parse": {"revid": 999, "text": "<p>wrong revision</p>"}}
        sync.renders(self.client, [page()], workers=1)
        self.assertEqual(self.client.api.call_args.kwargs["oldid"], 101)
        self.assertFalse(sync.render_good(self.root, page()))
        self.assertFalse((self.root / "html/1.html").exists())
        self.assertEqual(len(sync.read_json(self.root / "raw/meta/render_errors.json")), 1)

    def test_render_cache_requires_text_and_expected_revision(self):
        p = page()
        target = self.root / "raw/rendered/1.json"
        sync.atomic_json(target, {"parse": {"revid": 101, "text": "<p>Iron plate</p>"}})
        self.assertTrue(sync.render_good(self.root, p))
        self.assertFalse(sync.render_good(self.root, page(revision=102)))
        sync.atomic_json(target, {"parse": {"revid": 101}})
        self.assertFalse(sync.render_good(self.root, p))

    def test_render_resume_regenerates_missing_html_without_network(self):
        html = "<p>Iron plate</p>"
        sync.atomic_json(self.root / "raw/rendered/1.json", {"parse": {"revid": 101, "text": html}})
        sync.renders(self.client, [page()], workers=1)
        self.client.api.assert_not_called()
        self.assertEqual((self.root / "html/1.html").read_text(), html)

    def test_media_inventory_follows_continuation_and_uses_content_addressed_paths(self):
        first = {"name": "Iron.png", "url": sync.BASE + "/images/Iron.png", "sha1": "a" * 40, "size": 10}
        second = {"name": "Sample.odd-ext", "url": sync.BASE + "/images/Sample.odd-ext", "sha1": "b" * 40, "size": 20}
        self.client.api.side_effect = [
            {"query": {"allimages": [first]}, "continue": {"aicontinue": "Sample.odd-ext"}},
            {"query": {"allimages": [second]}},
        ]
        rows = sync.media_inventory(self.client)
        self.assertEqual(len(rows), 2)
        self.assertEqual(rows[0]["local_path"], "media/aa/" + "a" * 40 + ".png")
        self.assertEqual(rows[1]["local_path"], "media/bb/" + "b" * 40 + ".bin")
        self.assertEqual(self.client.api.call_args.kwargs["aicontinue"], "Sample.odd-ext")

    def test_full_checksum_detects_same_length_corruption(self):
        path = self.root / "asset.bin"
        original = b"image bytes"
        item = {"size": len(original), "sha1": hashlib.sha1(original).hexdigest()}
        path.write_bytes(original)
        self.assertTrue(sync.file_good(path, item, full=True))
        path.write_bytes(b"x" * len(original))
        self.assertFalse(sync.file_good(path, item, full=True))

    def test_invalid_media_response_does_not_replace_verified_target(self):
        original = b"correct image"
        item = {"name": "Iron.png", "url": sync.BASE + "/images/Iron.png",
                "size": len(original), "sha1": hashlib.sha1(original).hexdigest(),
                "local_path": "media/aa/iron.png"}
        self.client.fetch.return_value = b"x" * len(original)
        sync.media(self.client, [item], workers=1)
        self.assertFalse((self.root / item["local_path"]).exists())
        self.assertEqual(len(sync.read_json(self.root / "raw/meta/media_errors.json")), 1)

    def test_identical_media_content_is_downloaded_only_once(self):
        content = b"one shared image"
        digest = hashlib.sha1(content).hexdigest()
        first = {"name": "Iron.png", "url": sync.BASE + "/images/Iron.png",
                 "size": len(content), "sha1": digest, "local_path": "media/aa/shared.png"}
        duplicate = {**first, "name": "Iron_copy.png", "url": sync.BASE + "/images/Iron_copy.png"}
        self.client.fetch.return_value = content
        sync.media(self.client, [first, duplicate], workers=3)
        self.assertEqual(self.client.fetch.call_count, 1)
        self.assertTrue(sync.file_good(self.root / first["local_path"], first, full=True))
        self.assertEqual(sync.read_json(self.root / "raw/meta/media_errors.json"), [])

    def test_audit_reports_missing_content_and_same_size_corruption(self):
        p = page()
        sync.atomic_json(self.root / "raw/meta/inventory.json", [p])
        sync.atomic_json(self.root / "raw/pages/1.json", source(p))
        sync.atomic_json(self.root / "raw/rendered/1.json", {"parse": {"revid": 101, "text": "<p>Iron</p>"}})
        good = b"abc"
        asset = {"name": "Iron.png", "size": 3, "sha1": hashlib.sha1(good).hexdigest(), "local_path": "iron.png"}
        sync.atomic_json(self.root / "raw/meta/media_inventory.json", [asset])
        (self.root / "iron.png").write_bytes(good)
        self.assertTrue(sync.audit(self.root)["complete"])
        (self.root / "iron.png").write_bytes(b"bad")
        (self.root / "raw/pages/1.json").unlink()
        report = sync.audit(self.root)
        self.assertFalse(report["complete"])
        self.assertEqual(report["missing_sources"], [1])
        self.assertEqual(report["missing_or_corrupt_media"], ["Iron.png"])

    def test_empty_archive_cannot_be_a_complete_snapshot(self):
        self.assertFalse(sync.audit(self.root)["complete"])


if __name__ == "__main__":
    unittest.main()
