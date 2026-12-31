"""In-memory graph queries and a read-only HTTP service for local use."""
import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from .badges import install
from .snapshot import DEFAULT, read_graph

ROOT = Path(__file__).resolve().parent
JSON = "application/json; charset=utf-8"
TEXT = "text/plain; charset=utf-8"


def encoded(obj):
    return json.dumps(obj, ensure_ascii=False, separators=(",", ":")).encode()


class WikiGraph:
    def __init__(self, path=DEFAULT):
        self.nodes, self.edges, self.names = read_graph(path)
        translations = json.loads((ROOT / "translations.json").read_text(encoding="utf-8"))
        self.badges = install(self.nodes, translations)
        self.translations = encoded(translations)
        self.payload = encoded(dict(nodes=list(self.nodes.values()), edges=self.edges, names=self.names))

    def query(self, q, hops=1, direction="both", kind="all", variant="all", limit=100):
        term = q.strip().casefold()
        seed = self.names.get(term)
        if not seed:
            suggestions = [n["label"] for n in self.nodes.values()
                           if term in n["label"].casefold() or term in n["id"].casefold()]
            return {"error": "没有识别到实体，请输入中英文实体名称。", "suggestions": suggestions[:15]}
        if direction not in ("in", "out", "both"):
            raise ValueError("方向只能是 in、out 或 both")
        hops = max(1, min(4, hops))
        limit = max(10, min(200, limit))
        allowed = [(i, e) for i, e in enumerate(self.edges)
                   if (kind == "all" or e["type"] == kind)
                   and (variant == "all" or e["variant"] == variant)]
        visited, frontier, chosen = {seed}, {seed}, {}
        truncated = False
        for _ in range(hops):
            following = set()
            for i, edge in allowed:
                targets = []
                if direction != "in" and edge["source"] in frontier:
                    targets.append(edge["target"])
                if direction != "out" and edge["target"] in frontier:
                    targets.append(edge["source"])
                for target in targets:
                    if target not in visited:
                        if len(visited) >= limit:
                            truncated = True
                            continue
                        following.add(target)
                        visited.add(target)
                    chosen[i] = edge
            frontier = following
            if not frontier:
                break
        return dict(nodes=[self.nodes[key] for key in sorted(visited)], edges=list(chosen.values()),
                    seed=seed, hops=hops, truncated=truncated,
                    totalNodes=len(self.nodes), totalEdges=len(self.edges))

    def response_for(self, target):
        url = urlparse(target)
        if url.path == "/api/query":
            try:
                params = parse_qs(url.query, max_num_fields=12)

                def value(key, default):
                    return params.get(key, [default])[0]

                output = self.query(value("q", "铁板"), int(value("hops", "1")),
                                    value("direction", "both"), value("kind", "all"),
                                    value("variant", "all"), int(value("limit", "100")))
            except ValueError:
                return 400, b"Invalid query parameters", TEXT
            return 200, encoded(output), JSON
        if url.path == "/api/graph":
            return 200, self.payload, JSON
        if url.path == "/api/entities":
            return 200, encoded(list(self.nodes.values())), JSON
        if url.path == "/translations.json":
            return 200, self.translations, JSON
        if url.path in self.badges:
            return 200, self.badges[url.path], "image/svg+xml"
        if url.path in ("/", "/index.html"):
            return 200, (ROOT / "index.html").read_bytes(), "text/html; charset=utf-8"
        return 404, b"Not found", TEXT


# Retain the module-level API used by the planner and existing analysis scripts.
GRAPH = WikiGraph()
NODES, EDGES, NAMES = GRAPH.nodes, GRAPH.edges, GRAPH.names
query, response_for = GRAPH.query, GRAPH.response_for


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        # Query text is local. Do not mirror it to a persistent access log.
        pass

    def do_HEAD(self):
        self.do_GET()

    def do_GET(self):
        status, body, mime = self.server.graph.response_for(self.path)
        self.send_response(status)
        self.send_header("Content-Type", mime)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)


def serve(port=8876, graph=GRAPH):
    with ThreadingHTTPServer(("127.0.0.1", port), Handler) as httpd:
        httpd.graph = graph
        print(f"faiWiki  http://127.0.0.1:{httpd.server_port}/  "
              f"({len(graph.nodes)} 个实体，{len(graph.edges)} 条关系)", flush=True)
        httpd.serve_forever()
