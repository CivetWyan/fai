# faiWiki · 异星工厂离线知识图谱

faiWiki 把物品、科技、资源、配方和星球之间的关系整理成可搜索的图谱。你可以从铁板查到生产设备，沿配方追踪原料，也可以从实体详情回到对应的 Wiki 修订版。

随仓库提供的快照包含 **700 个实体、6,849 条关系和 1,837 个检索名称**。常用功能只依赖 Python 3.11+ 标准库，不需要游戏、数据库、Docker 或模型密钥。下文命令均从仓库根目录运行。

## 第一次查询

```bash
python3 -m faiWiki query 铁板 --kind 生产设备
python3 -m faiWiki query "Iron plate" --direction out --kind 生产设备 --json
python3 -m faiWiki serve
```

第一条应列出电炉、钢炉和石炉。第二条输出带来源的 JSON。第三条启动 [本地知识图谱](http://127.0.0.1:8876/)。在网页输入“铁板”或“Iron plate”，切换关系类型、方向和层数，点选节点查看属性。图例可在画布右下角展开，显示当前关系和节点类型。点来源链接时才会访问外部站点。按 Ctrl+C 退出。

若已运行 `python3 start.py`，可直接使用它打印的 Wiki 地址。单独启动时可传 `--port 8877` 改用其他端口，或传 `--port 0` 自动分配。Windows 可将命令中的 `python3` 换成 `py -3`。

## 安装公开数据库

图谱服务和命令行关系查询可以直接使用仓库里的快照。若要搜索正文、用 SQL 做分析或从数据库重建图谱，运行以下两条命令。第一条会联网访问 GitHub，第二条在本机只读搜索，首条结果应为“铁板”。

```bash
python3 -m faiWiki install-db
python3 -m faiWiki.scripts.structure query 铁板 --language zh --limit 5
```

[公开版 v1](https://github.com/CivetWyan/fai/releases/tag/wiki-data-v1) 包含 [wiki.sqlite.gz](https://github.com/CivetWyan/fai/releases/download/wiki-data-v1/wiki.sqlite.gz) 和 [SHA256SUMS](https://github.com/CivetWyan/fai/releases/download/wiki-data-v1/SHA256SUMS)。下载约 41 MB，解压后约 244 MB，请预留 300 MB 空间。安装器按 [database.py](database.py) 中记录的两个 SHA-256 值检查下载和解压结果，完成 SQLite 检查后才写入 `faiWiki/data/wiki.sqlite`。安装相同版本可重复执行。遇到其他数据库会停止，原文件保留。

已自行下载压缩包时，可按以下方式离线安装到独立目录。将文件名换为实际路径。若要换用自有数据库，在下面的查询和重建命令中传入相应目录或文件。

```bash
python3 -m faiWiki install-db --file wiki.sqlite.gz --output faiWiki/local/v1/wiki.sqlite
python3 -m faiWiki.scripts.structure query "Iron plate" --language en --data-dir faiWiki/local/v1
```

### 从数据库继续开发

| 表 | 主要内容 |
| --- | --- |
| `pages`、`chunks`、`page_tables` | 8,102 个页面的索引、正文片段及 6,704 个表格。用 `page_id` 关联，按 `source_url` 和 `revision_id` 回查原文 |
| `pages_fts` | SQLite FTS5 全文索引。命令行查询使用子串匹配，也适合两个汉字的短词 |
| `relations` | 673,178 条页面引用、分类、翻译等关系，目标可能位于公开数据范围之外 |
| `entities`、`entity_attributes`、`recipes` | 589 个结构化实体、6,854 条属性和 325 条配方记录，按 `entity_id` 关联 |
| `translations`、`media`、`metadata` | 2,173 条简繁中文翻译、媒体引用和署名。媒体路径是占位标识，不包含图片 |

数据库中的页面关系包含模板和图片引用。图谱还整合了星球、敌人和星岩等数据，两者的实体和关系数量各有统计口径。下面的 Python 示例以只读方式查询当前中文条目。

```python
from contextlib import closing
from pathlib import Path
import sqlite3

uri = Path("faiWiki/data/wiki.sqlite").resolve().as_uri() + "?mode=ro"
with closing(sqlite3.connect(uri, uri=True)) as db:
    row = db.execute(
        "SELECT display_title, revision_id, source_url FROM pages WHERE title = ?",
        ("Iron plate/zh",),
    ).fetchone()
    print(row)
```

公开版仅保留游戏条目、分类、教程、信息框、历史条目和重建所需的模板。制作时重新建库和生成全文索引，移除了用户页、讨论页、原始档案路径、上传者元数据和正文中的部分链接及敏感字段。仅少数模板保留 `wikitext`。此版本可独立重建随仓库提供的图谱。若需重新抓取原始资料，请使用独立目录，避免覆盖已经安装的索引。

## 查询接口

| 本机路径 | 返回内容 |
| --- | --- |
| [单个实体的关系](http://127.0.0.1:8876/api/query?q=Iron%20plate&hops=1&direction=out) | 起点、节点、关系、查询层数和截断标志 |
| [图谱快照](http://127.0.0.1:8876/api/graph) | 全部节点、关系和检索名称，网页加载一次后在浏览器里查询 |
| [实体列表](http://127.0.0.1:8876/api/entities) | 包含属性和来源的节点数组 |
| [翻译表](http://127.0.0.1:8876/translations.json) | 界面术语、字段及品质名称 |

`/api/query` 的 `q` 接受中英文实体名。`direction` 使用 `in`、`out` 或 `both`，方向按关系的 source 和 target 定义。`kind` 可以限定为“生产设备”或“需要原料”等关系。`variant` 可选 `all`、`space-age` 或 `base-or-unspecified`。默认查 1 层、最多 100 个节点，层数范围为 1 到 4，节点上限范围为 10 到 200。

名称不匹配时查看 `error` 和 `suggestions`。当 `truncated` 为真时，结果只覆盖部分关系。Wiki 是版本化的参考资料，不能证明当前存档已解锁某项科技或机器已经运行。

### 从 Python 调用

```python
from faiWiki.graph.server import query

result = query("铁板", direction="out", kind="生产设备")
for edge in result["edges"]:
    print(edge["target"], edge.get("evidence"))
```

[规划器](../faiBuild/README.md)也能读取此快照。以下命令只检查原型映射，不写入规划表，也不需要原始蓝图。

```bash
python3 faiBuild/build_reference.py --kb faiWiki --check-wiki
```

## 扩展和测试

| 位置 | 用途 |
| --- | --- |
| `graph/server.py` | 关系遍历、查询边界和 HTTP 响应 |
| `graph/index.html`、`graph/badges.py` | 搜索、交互式图谱与本地生成的文字标识 |
| `graph/extract.py`、`graph/variants.py` | 从本地 Wiki 索引提取实体、别名和配方变体 |
| `graph/snapshot.py`、`graph/knowledge.json.gz` | 生成和读取带署名的结构化快照 |
| `database.py` | 公开数据库下载、双重校验与安装 |
| `scripts/`、`tests/` | 可选的归档维护脚本与离线测试 |

修改后运行 `python3 -m unittest discover -s faiWiki/tests`。为新关系同时补充来源、正例和反例，检查中英文别名是否落到同一个节点。

### 可选维护流程

已有本地索引时，可在忽略目录中重建并单独试用快照。导出使用只读方式打开 SQLite，目标文件必须尚不存在。

```bash
python3 -m faiWiki build faiWiki/data/wiki.sqlite faiWiki/local/rebuilt.json.gz
python3 -m faiWiki query 铁板 --snapshot faiWiki/local/rebuilt.json.gz
python3 -m faiWiki serve --port 8877 --snapshot faiWiki/local/rebuilt.json.gz
```

如果需要从头收集资料，以下第一步会访问官方 Wiki 并下载大量页面和媒体，耗时和占用空间取决于当期内容。请先确认网络、空间及站点使用条件。后续步骤根据本机归档建立全文索引并校验来源。上游模板变化时可能需要同步修改提取器。

```bash
python3 -m faiWiki.scripts.sync_wiki all --data-dir faiWiki/local/archive
python3 -m faiWiki.scripts.structure build --data-dir faiWiki/local/archive
python3 -m faiWiki.scripts.verify_archive --data-dir faiWiki/local/archive
python3 -m faiWiki.scripts.structure query 铁板 --language zh --limit 5 --data-dir faiWiki/local/archive
```

`verify_archive` 需要抓取时产生的原始文件。Release 版由安装器校验。三个脚本默认使用 `faiWiki/data/`，也可用 `--data-dir` 指定相同的本地目录。原始页面、媒体、部署配置和 SQLite 数据库都不应提交。更新公开快照前请解压核对来源、字段和隐私，并重跑测试。

## 来源与许可

结构化参考来自 [Official Factorio Wiki](https://wiki.factorio.com/)，由 Wiki 贡献者提供。项目对字段做了归一化、翻译与关系整理，保留节点的 `source` 和关系的 `evidence`。相关改编内容按 [CC BY-NC-SA 3.0](https://creativecommons.org/licenses/by-nc-sa/3.0/) 分发。[Wiki 版权说明](https://wiki.factorio.com/Factorio:Copyrights)将 Wube 所有的游戏图片、美术和游戏资产排除在该授权之外。公开数据库和快照均不含这些原图。部分敌人和星岩关系还引用了 [Wube 的公开原型资料](https://github.com/wube/factorio-data)，具体链接随条目提供。
