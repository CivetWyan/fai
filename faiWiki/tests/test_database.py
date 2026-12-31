"""Offline tests for the optional release installer."""
from contextlib import closing
import gzip
import io
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from faiWiki import database


class InstallDatabase(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name)
        source = root / "fixture.sqlite"
        self.archive = root / "fixture.gz"
        self.output = root / "my data" / "wiki.sqlite"
        with closing(sqlite3.connect(source)) as db:
            db.execute("CREATE TABLE pages(title TEXT)")
        self.archive.write_bytes(gzip.compress(source.read_bytes(), mtime=0))
        self.enterContext(patch.multiple(
            database, ARCHIVE_SHA256=database.checksum(self.archive),
            DATABASE_SHA256=database.checksum(source),
        ))

    def test_local_install_and_repeat_without_network(self):
        self.assertTrue(database.install(self.output, self.archive))
        with patch.object(database, "urlopen") as fetch:
            self.assertFalse(database.install(self.output))
            fetch.assert_not_called()
        self.assertEqual(database.checksum(self.output), database.DATABASE_SHA256)

    def test_download(self):
        with patch.object(database, "urlopen", return_value=io.BytesIO(self.archive.read_bytes())) as fetch:
            self.assertTrue(database.install(self.output))
            fetch.assert_called_once_with(database.URL, timeout=90)
        self.assertEqual(list(self.output.parent.iterdir()), [self.output])

    def test_corrupt_download_leaves_no_database(self):
        self.archive.write_bytes(b"broken")
        with self.assertRaisesRegex(ValueError, "SHA-256"):
            database.install(self.output, self.archive)
        self.assertEqual(list(self.output.parent.iterdir()), [])

    def test_incorrect_database_digest(self):
        with patch.object(database, "DATABASE_SHA256", "invalid"), self.assertRaises(ValueError):
            database.install(self.output, self.archive)
        self.assertFalse(self.output.exists())

    def test_never_replace_an_existing_file(self):
        self.output.parent.mkdir()
        self.output.write_bytes(b"existing data")
        with self.assertRaises(FileExistsError):
            database.install(self.output, self.archive)
        self.assertEqual(self.output.read_bytes(), b"existing data")
