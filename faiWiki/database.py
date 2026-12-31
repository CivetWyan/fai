"""Install the versioned public index without touching an existing local archive."""
from __future__ import annotations

import gzip
import hashlib
import os
from pathlib import Path
import shutil
import sqlite3
from tempfile import TemporaryDirectory
from urllib.request import urlopen

DEFAULT = Path(__file__).resolve().parent / "data" / "wiki.sqlite"
URL = "https://github.com/CivetWyan/fai/releases/download/wiki-data-v1/wiki.sqlite.gz"
ARCHIVE_SHA256 = "03a3a436dfcdc8989e6946b1fea2e59a7a8e80b59fb308660ebf47a3819ee96a"
DATABASE_SHA256 = "e46b38279ae6e74abae6dd3093b759503fe29bad94f5d03ae6b178180d1d0945"


def checksum(path: Path) -> str:
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def install(output: Path = DEFAULT, archive: Path | None = None) -> bool:
    """Return False if this version is installed. Never replace a different file."""
    if output.is_file() and not output.is_symlink() and checksum(output) == DATABASE_SHA256:
        return False
    if output.exists() or output.is_symlink():
        raise FileExistsError(f"{output} 已存在，保留原文件。可用 --output 指定新路径。")
    output.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=output.parent) as tmp:
        compressed = Path(tmp) / "wiki.sqlite.gz"
        source = archive.open("rb") if archive is not None else urlopen(URL, timeout=90)
        with source, compressed.open("xb") as target:
            shutil.copyfileobj(source, target, 1024 * 1024)
        if checksum(compressed) != ARCHIVE_SHA256:
            raise ValueError("压缩包 SHA-256 校验失败，请重新下载对应版本。")

        prepared = Path(tmp) / "wiki.sqlite"
        with gzip.open(compressed, "rb") as source, prepared.open("xb") as target:
            shutil.copyfileobj(source, target, 1024 * 1024)
        if checksum(prepared) != DATABASE_SHA256:
            raise ValueError("解压后的数据库 SHA-256 校验失败。")
        db = sqlite3.connect(prepared.resolve().as_uri() + "?mode=ro", uri=True)
        try:
            if db.execute("PRAGMA quick_check").fetchone() != ("ok",):
                raise ValueError("SQLite 完整性检查失败。")
        finally:
            db.close()
        # Publish only a complete, verified file. A concurrent install must not overwrite it.
        os.link(prepared, output)
    return True
