"""Save the public graph without the archive, file names or proprietary images."""
from __future__ import annotations

import gzip
import json
from pathlib import Path

DEFAULT = Path(__file__).with_name("knowledge.json.gz")
CREDIT = {
    "source": "Official Factorio Wiki contributors",
    "url": "https://wiki.factorio.com/Factorio:Copyrights",
    "license": "CC BY-NC-SA 3.0",
    "changes": "Normalized fields, translated labels, derived relationships and local identifiers.",
}


def write_graph(database: Path, output: Path) -> tuple[int, int]:
    from .extract import load

    nodes, edges, names = load(database)
    # Deliberately exclude the archive's paths and media metadata.
    for node in nodes.values():
        node.pop("icon", None)
    graph = dict(credit=CREDIT, nodes=nodes, edges=edges, names=names)
    raw = json.dumps(graph, ensure_ascii=False, separators=(",", ":")).encode()
    if not output.name.endswith(".json.gz"):
        raise ValueError("输出文件名必须以 .json.gz 结尾")
    output.parent.mkdir(parents=True, exist_ok=True)
    with output.open("xb") as stream:
        stream.write(gzip.compress(raw, mtime=0))
    return len(nodes), len(edges)


def read_graph(path: Path = DEFAULT):
    with gzip.open(path, "rt", encoding="utf-8") as stream:
        graph = json.load(stream)
    return graph["nodes"], graph["edges"], graph["names"]
