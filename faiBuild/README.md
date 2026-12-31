# faiBuild · 产线与工程规划

给定物品、每分钟产量、可用科技和供料条件，faiBuild 计算配方链和机器数，也能生成布局、蓝图与施工清单。规划结果用于检查和执行前评估，实际产量需要在游戏里验证。

## 算一条齿轮线

以下命令从仓库根目录运行，不连接游戏或模型。

```bash
python3 faiBuild/fb.py plan iron-gear-wheel 60
python3 faiBuild/fb.py plan iron-gear-wheel 60 --base iron-plate
python3 faiBuild/fb.py design iron-gear-wheel 60 --base iron-plate
python3 faiBuild/web.py --preview 8768
```

第一条输出 JSON，`target` 是齿轮，`per_min` 是 60。按 `stages` 查看各阶段的配方、机器、台数和输入。第二条把铁板当作外部输入，适合已有冶炼区的场景。第三条生成可检查的布局。第四条启动[只读规划页](http://127.0.0.1:8768/)，可在[工程页](http://127.0.0.1:8768/projects)查看请求示例。保留 `--preview`，普通测试模式还包含游戏操作接口。

## 接口与数据

- `fb.py` 是命令行入口，`plan.py` 计算配方、产量和供料，`layout.py` 与 `router.py` 处理位置和路线。
- `projects.py` 的 `call(request)` 接受工程请求。调用方先看 `status` 和 `validation`，遇到 `blocked` 时检查错误或缺失条件。控制器通过 [FaiBuild 适配器](../faiThink/io/faibuild.py)串行访问规划器。
- `data/` 提供原型、规划参考、索引和测试样本。`project_assets.py` 校验 `data/templates/` 中的工程模板。模板保留实体、接线和模块配置，移除了原始说明等自由文本。参考数据归属见 [NOTICE](../NOTICE.md)。
- `corpus.py`、`mine.py`、`build_reference.py` 等用于离线再生成资料，需要另备原始语料或知识图谱。日常规划和回归使用随附数据，无需运行这些脚本。完整原始蓝图合集不在仓库中。

## 核对 Wiki 数据

从仓库根目录运行 `python3 faiBuild/build_reference.py --kb faiWiki --check-wiki`，可验证随附的 [faiWiki](../faiWiki/README.md) 图谱能否映射到规划器里的游戏原型。这个检查会返回实体数、关系数和映射数量，不会修改规划参考表。检查自建快照时将 `--kb` 的值换成对应的 `.json.gz` 路径。

## 开发与验证

在已激活的开发环境运行 `(cd faiBuild && python -m unittest discover -s tests)`。新增配方或布局时，至少覆盖一个正常请求、一种资源不足和一处空间冲突。默认可使用 Python 路由，可选的原生加速由 `route_accel.py` 管理。根目录 `faibuild.py` 用于兼容区分大小写的文件系统上的历史导入。
