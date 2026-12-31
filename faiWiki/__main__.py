"""Run a local reference server, query the graph or rebuild a portable snapshot."""
import argparse
import json
from pathlib import Path


def main(argv=None):
    parser = argparse.ArgumentParser(description="faiWiki 离线知识图谱")
    sub = parser.add_subparsers(dest="command")
    serve = sub.add_parser("serve", help="启动本机查询服务")
    serve.add_argument("--port", type=int, default=8876)
    query = sub.add_parser("query", help="按中英文实体名查询")
    for command in (query, serve):
        command.add_argument("--snapshot", type=Path, help="指定本地重建的图谱 .json.gz")
    query.add_argument("name")
    query.add_argument("--hops", type=int, choices=range(1, 5), default=1)
    query.add_argument("--direction", choices=["in", "out", "both"], default="both")
    query.add_argument("--kind", default="all", help="关系类型，如 生产设备")
    query.add_argument("--limit", type=int, default=100)
    query.add_argument("--json", action="store_true", help="输出完整 JSON")
    build = sub.add_parser("build", help="从本地 Wiki 索引生成新快照")
    build.add_argument("database", type=Path)
    build.add_argument("output", type=Path)
    install = sub.add_parser("install-db", help="从 GitHub 下载并校验公开 Wiki 数据库")
    install.add_argument("--file", type=Path, help="使用已经下载的 wiki.sqlite.gz")
    install.add_argument("--output", type=Path, help="目标文件，默认 faiWiki/data/wiki.sqlite")
    args = parser.parse_args(argv)

    if args.command == "install-db":
        import sqlite3
        from . import database
        output = args.output or database.DEFAULT
        try:
            created = database.install(output, args.file)
        except (OSError, EOFError, ValueError, sqlite3.Error) as exc:
            parser.error(str(exc))
        print("已校验并安装" if created else "已安装相同版本", output)
        return

    if args.command == "build":
        from .graph.snapshot import write_graph
        import sqlite3
        try:
            nodes, edges = write_graph(args.database, args.output)
        except (OSError, ValueError, sqlite3.Error) as exc:
            parser.error(str(exc))
        print(f"已导出 {nodes} 个实体和 {edges} 条关系。")
        return

    from .graph import server
    try:
        graph = server.WikiGraph(args.snapshot) if getattr(args, "snapshot", None) else server.GRAPH
    except (OSError, ValueError, KeyError, TypeError, EOFError) as exc:
        parser.error(f"快照不可用。{exc}")
    if args.command == "query":
        result = graph.query(args.name, args.hops, args.direction, args.kind, limit=args.limit)
        if args.json:
            print(json.dumps(result, ensure_ascii=False))
        elif "error" in result:
            print(result["error"], "、".join(result["suggestions"]))
        else:
            seed = result["seed"]
            nodes = result["nodes"]
            print(f"{graph.nodes[seed]['label']} ({seed}) · {len(nodes)} 个实体 · {len(result['edges'])} 条关系")
            print("、".join(n["label"] for n in nodes if n["id"] != seed))
            print(graph.nodes[seed]["source"])
        return int("error" in result)

    port = getattr(args, "port", 8876)
    if not 0 <= port <= 65535:
        parser.error("端口应在 0 到 65535 之间")
    try:
        server.serve(port, graph)
    except OSError as exc:
        parser.error(f"无法启动知识图谱，请检查端口 {port}。{exc}")
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    raise SystemExit(main())
