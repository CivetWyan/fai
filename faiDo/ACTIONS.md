# faiDo 动作与感知手册

本目录只放"AI 和游戏世界交互"的代码：连接服务器、发真人客户端的操作、读取真人可见的画面。
**不包含**任何决策、规划、校验、自动玩游戏的流程。

所有命令都通过守护进程执行，用法：
```
cd faiDo/client
export HP_CTL=47891 PYTHONUTF8=1        # 控制端口，每个角色一个
python hp.py <命令> [参数]              # 命令行
# 或在 Python 里: import hp; hp.call("<命令>", **参数)
```
`hp.py` 把命令以一行 JSON 发到 `127.0.0.1:$HP_CTL`，由 `hpd.py` 里的 `dispatch()` 处理。

---
## 1. 分层

| 层 | 文件 | 作用 |
|---|---|---|
| 网络 | `fnet.py` | 自己写的 UDP 客户端：握手、下载地图、心跳、tick closure、延迟调整；行为和官方客户端一致 |
| 守护进程 | `hpd.py` | 保持在线；把操作排进心跳；用本地 headless 引擎重放服务器数据（"镜像"），从镜像读画面；记住见过的区块；断线自动重连 |
| 镜像 | `mirror.py` `replaysave.py` `protoids.py` `../re/emu.py` `../re/factorio-2.1.26-win64.exe` `../mirror/replaypipe.so` | 用随目录附带的 factorio.exe（2.1.26 Windows 版）自带的反序列化代码（在 unicorn 模拟器里运行）解析服务器心跳，生成重放给 docker 里的 headless 引擎；`replaypipe.so` 是镜像容器里的 LD_PRELOAD 小垫片（源码 `replaypipe.c`，`mirror/build.sh` 可重编） |
| 感知 | `perception.lua` | 只在本地镜像里运行，只读，只输出真人能看到的内容（视野、雷达覆盖、已探索区块） |
| 底层操作 | `actions_core.py` `actions_adv.py` | 约 190 种 InputAction 的编码器，就是真人客户端会发的网络包 |
| 原子动作 | `skills.py` `skills_ext.py` | 一个人手上的一个动作（走过去、放下、ctrl 点击……），等待结果并检查是否成功。**只做调用者指定的那件事**：不自己选位置、不自己选数量、不自动手搓、不自动找东西 |
| 工具 | `nowin.py` | Windows 上子进程不弹窗；`rcon_admin.py` 只用于**测试服**的场景准备和核对 |

---
## 2. 进入/离开服务器

| 动作 | 触发 | 实现 |
|---|---|---|
| 进入服务器 | `python hp.py start <host> <port> <名字>` | 后台启动 `hpd.py`；`fnet` 握手（版本、mod、checksum）→ 下载地图 → 进入游戏 → 启动镜像容器；约 15 秒；有超时 |
| 状态 | `hp.py status` / `call("status")` | 连接、服务器 tick、镜像 tick、延迟、desync 次数 |
| 网络统计 | `call("netstat")` | 延迟、输入延迟（发出到执行的 tick 差）、跳过的 tick |
| 重连 | `hp.py resync` | 退出 → 重新下载地图 → 新镜像。服务器静默、镜像死、输入延迟异常时会**自动**触发 |
| 离开 | `hp.py stop` | 发离开包，关镜像，保存记忆后退出 |
| 跳过开场动画 | `do skip_cutscene` | 新地图第一次进入时按 TAB |
| 看门狗 | `hp.Watchdog(log, host, port, name).ok()` | 控制端口连续 20 秒以上无应答，按原地址重启守护进程 |

---
## 3. 写操作（改变世界）

### 3.1 直接操作
| 动作 | 触发 | 说明 |
|---|---|---|
| 走路 | `hp.py walk x y [tol] [timeout]` / `call("walk",x=,y=)` | 守护进程在感知网格上做 A* 寻路，按 8 个方向发开始/停止走路；会自动纠偏、确认真的停下 |
| 停止走路 | `call("stop_walk")` | |
| 只看路线 | `hp.py path x y` | 不走 |
| 说话 | `hp.py chat 文字` / `call("chat", text=)` | 发游戏内聊天 |
| 发一个底层操作 | `hp.py act <编码器名> '<json参数>'` | 调 `actions_core` / `actions_adv` 里的函数，例如 `act start_research '{"tech":"automation"}'` |
| 发原始包 | `hp.py raw <type_id> [hex]` | 调试用 |
| 取消正在跑的技能 | `hp.py cancel` | 从另一个连接打断 |

### 3.1.1 火车时刻表 / 中断 / 远程驾驶（`hp.py act <名字> '<json>'`，均已在用户服实测）
在游戏里按 T 打开列车总览，就能随时在任何距离操作所有火车，所以这里不要求火车在视野内。列车编号、时刻表、中断和全部站名见 `state world` 的 `trains` / `station_names`。所有序号都**从 0 开始**（`state world` 里的 `current` 从 1 开始）。`kind` 固定为 0（火车），`ident` 是列车编号。
| 操作 | 命令 | 说明 |
|---|---|---|
| 末尾加一站 | `add_train_station {"kind":0,"ident":10,"station":"名字"}` | 新加的站没有等待条件 |
| 删除一站 | `remove_train_station {"kind":0,"ident":10,"record":2}` | |
| 改某站的站名 | `change_train_station {"kind":0,"ident":10,"record":2,"name":"名字"}` | |
| 调整站的顺序 | `drag_train_schedule {"kind":0,"ident":10,"record":2,"to":0}` | 把第 3 站移到最前 |
| 立刻去某站（行驶中途也可以） | `go_to_station {"kind":0,"ident":10,"record":1}` | 立即改目标 |
| 加等待条件 | `change_train_wait_condition {"kind":0,"ident":10,"op":0,"wtype":"full","record":2}` | `op`：0 加、1 删（配 `cond_index`）、2 切换 和/或；新加的"时间"条件默认 1800 tick |
| 改等待条件 | `train_set_wait_condition {"train":10,"record":2,"index":0,"type":"time","ticks":600}` | 可选 `compare_or`，`station`（用于在某站/不在某站/指定站满不满这几类条件） |
| 调整等待条件顺序 | `drag_train_wait_condition {"kind":0,"ident":10,"record":1,"frm":1,"to":0}` | `to` 是移动后的位置（0 到 条数-1，超出范围不生效）；中断里的目标站加 `"interrupt":序号`。主时刻表和中断里都已实测 |
| 自动 / 手动 | `set_schedule_stopped {"kind":0,"ident":10,"stopped":true}` | true = 手动 |
| 加中断 | `add_train_interrupt {"kind":0,"ident":10,"name":"名字"}` | 先加一个空中断，再用下一行设置内容 |
| 设置中断 | `train_set_interrupt {"train":10,"index":0,"name":"名字","conditions":[{"type":"time","ticks":36000}],"targets":[{"station":"站","wait":[{"type":"time","ticks":120}],"temporary":false,"allows_unloading":true}],"inside_interrupt":false}` | 一次写入整个中断，等于在编辑窗口里点确认 |
| 改中断名 | `rename_interrupt {"kind":0,"ident":10,"old":"旧","new":"新"}` | |
| 立即触发中断 | `activate_interrupt {"kind":0,"ident":10,"index":0}` | 会把目标站作为临时站插进时刻表 |
| 删除中断 / 调整中断顺序 | `remove_train_interrupt {...,"index":0}` / `drag_train_schedule_interrupt {...,"frm":0,"to":1}` | 已实测：0→1、1→0 都对 |
| 远程驾驶 | ① `remote_view_entity {"unit_number":机车单位号}` ② `selected_entity_changed {"x":机车x,"y":机车y}` + `open_gui {}` ③ `toggle_driving {}`（自己的 `vehicle` 变成这台机车）④ `set_schedule_stopped ... true`（必须先切成手动）⑤ `update_player_settings {"heading_riding":false}` ⑥ `change_riding_state {"acceleration":1}`（0 不动、1 加速、2 刹车、3 倒车；`direction` 0 左、1 直、2 右：经过道岔时按住的方向决定走哪条，已实测 (101,29) 道岔：直行停在 (136,29)，左转走上斜线支线停在 (139.5,15)；(113,1) 道岔右转进南边支线停在 (127.7,9.7)）| 结束时：`toggle_driving` 离开驾驶位 → 切回自动 → `close_gui` → `do close_remote_view`。实测：0.3 秒加速后跑到 32 km/h，刹车后停下。**前进/后退是相对车头朝向的**，不是地图方向：先轻踩一下看位置往哪变，再决定用 1 还是 3 |
| 加燃料 | `do fuel` | 要走到旁边、够得着才行，和真人一样 |

**注意**：手动开进支线后，切回自动可能 `no_path`（实测 (139,15)、(102,29) 处都找不到回站的路），要手动开回主线再切自动；停车时车头越过了目标站，也会 `no_path`，改发往另一站即可。时刻表里加了一个火车开得过去、但开不回来的站（比如死胡同支线，或者单向车头），火车到了那里会停在 `no_path`。实测时加了 Notaßot 这一站，火车就被困过一次，后来用 `go_to_station` 发回 Reyu Zenfold 才恢复。

### 3.2 技能（`hp.py do <技能> '<json参数>'`，阻塞到完成，返回 `{ok, ...}` 或 `{ok:false, error}`）
返回的 error 是写给 AI 看的原因，通常带建议（例如"被 transport-belt 挡住，最近的空位 x=..y=.."）。

**全部原子动作（共 70 个，没有组合技能）**

| 动作 | 参数 | 真人做的事 | 说明 |
|---|---|---|---|
| walk_to | x, y, tol, timeout | 走到某点 | 目标格被挡住时走到它旁边最近的可达格 |
| approach | target, reach, kind | 走到够得着某个东西 | 站位取离自己最近的可达格 |
| mine | target, count, timeout | 手挖资源、树、石头，或 `[x,y]` 处的东西 | 按名字时挖**视野里**最近的；视野里没有就报错，不会自己去找 |
| place | item, x, y, direction | 放一个建筑（按游戏规则对齐网格） | 背包里没有就报错（不手搓）；会走到够得着；预检查被挡住/在液体上/矿机下面没矿 |
| pickup | entity | **拆除**建筑/车辆、捡地上的物品（回背包） | 不能手拆的（如俘获虫巢）直接报错，只能用 shoot 摧毁 |
| rotate | entity, times, reverse | 旋转（R 键） | |
| insert | entity, item, count | 往建筑里放物品 | |
| take | entity, item, count | 从建筑里取物品 | |
| fuel | entity, **item**, count | 加燃料 | 燃料必须指定 |
| set_recipe | entity, recipe | 设组装机配方 | |
| research | tech | 开始/排队研究 | 前置未完成会报错 |
| craft / craft_wait | recipe, count, wait / timeout | 手搓 / 等手搓队列完成 | 中间产物由游戏自己合成（和真人一样） |
| equip | item | 枪、子弹装进角色栏（护甲转给 equip_armor） | 背包里没有就报错 |
| equip_armor | item | 穿护甲 | |
| put_equipment | item, **x, y** | 往护甲网格的 (x,y) 格放模块 | 位置必须指定 |
| shoot | **target** | 用当前选中的枪打：`[x,y]`/敌人名字 → 最近的敌人；单位号或 `{name,pos}` → 就打这个实体（也能打自己的，比如不能手拆的俘获虫巢） | 目标必须指定；没装枪/弹药会报错，不会自己去装；目标原地变成别的东西（俘获虫巢挨打会变成**敌对**虫巢）时报错并给出 `replaced_by` |
| select_gun | **slot** | 按 Tab 切到第 1/2/3 格的枪 | 该格没枪或没对应弹药时报错 |
| move_items | **src, dst**, count | 在自己的格子之间挪东西（main/guns/ammo/trash，格子号从 1 开始，同 `state inv`），写法 `"ammo:2"` 或 `{"inv":"main","slot":40}`。打开背包（E），左键拿起源格整叠；不给 count：左键点目标格（放下/合并/交换，换出来的放回源格）；给 count：右键点目标格 count 次（每次放 1 个），剩下的左键放回源格；关背包 | 给 count 时目标格必须空或是同一种物品；**主背包会自动排序**，目标是 main 时格子号只作参考：被别的物品占了就改放到同物品未满的一叠或第一个空格，返回实际落在哪；弹药格放不进（和同列的枪不匹配）会报错 |
| place_tile | item, x, y, size | 铺地砖（石砖、混凝土、平台地基等） | |
| use_capsule | item, target | 扔手雷、吃鱼等 | |
| display_text | entity, text | 给显示面板写字 | |
| enter_vehicle / leave_vehicle | **vehicle** / - | 上下车 | 车必须指定 |
| open_gui / close_gui | **entity** / - | 走过去点开建筑/车辆的界面 / 按 E 关掉 | 返回界面内容（物品栏、装备网格、物流请求、蜘蛛自动驾驶等），界面开着时 `state inv` 的 `opened` 也有；点击位置自动避开压在一起的别的实体（例如蜘蛛站在管子上时点它的身体） |
| set_request | **entity, section, slot, item, count**, quality, max, min_delivery, import_from | 设置物流请求的一格：请求箱/缓存箱/物流接驳站/平台枢纽（走过去打开界面，界面已开着就直接用；`"opened"` = 当前开着的界面，例如远程视图里打开的枢纽），或 `"self"` = 自己的物流请求（会先关掉开着的实体界面）。section/slot 是感知里的编号（从 1 开始）。界面保持打开 | 品质只能是一个确定的品质（normal…legendary）：“任意品质”或 ≥/≤ 之类，游戏只允许数量为 0（纯上限），所以不提供；同一分组里同一物品同一品质只能有一格（提前报错）；`count:0` + `max` = 只设上限（自己的请求里用来清理多余物品）；返回所有分组 |
| clear_request | **entity, section, slot** | 清空请求格（右键清除） | 已经空的格子直接报错 |
| add_request_section / remove_request_section | **entity** / **entity, section** | 加一个空分组（加在最后）/ 删除分组 | |
| set_request_section_active | **entity, section, active** | 勾选/取消分组前面的复选框（取消后这一组不再请求） | |
| set_trash_unrequested | **entity, on** | “清除未请求的物品”复选框（请求箱、缓存箱、接驳站、自己） | |
| set_request_from_buffers | **entity, on** | 请求箱的“从缓存箱请求”复选框 | 只有请求箱有 |
| set_request_section_group | **entity, section**, group, multiplier | 分组的改名对话框：组名（`""` = 不属于任何组）和/或请求倍率，没给的保持原样 | 只改这个箱子的这个分组。组在 2.x 里是全局共享的：改成已有的组名，就加入那个组，格子内容也跟着变成那个组的 |
| set_requests_enabled | **entity, on** | “物流请求”总开关：`"self"` = 自己的个人物流，或蜘蛛机器人的物流页 | 游戏里是“按一下切换”，所以只在状态不同时才按 |
| set_logistics_while_moving | **entity, on** | 蜘蛛机器人物流页的“移动时也进行物流”复选框 | 只有蜘蛛有；同样只在状态不同时才按 |
| set_silo_auto_send | **entity, on** | 火箭发射井界面的“自动发送到轨道”复选框 | **游戏规则**：自动模式只在火箭**装满**（格子满或剩余载重放不下待装物品）时才发射，平台请求按整枚火箭送（请求 50 铁板，送上去 1000）；暂停的平台不会要货 |
| set_storage_filter | **entity**, item, quality | 黄箱（存储箱）的过滤格；不给 item = 清空 | 只有存储箱有 |
| put_into_slot | **entity, item, count, inventory_index, slot**, quality | 把背包里的东西放进建筑某个物品栏的指定格子（例如物流箱的回收区 = inventory 2）：打开界面，整叠拿到手上，右键一次放一个（整手都要放就左键），剩下的放回背包 | 格子里有别的东西会报错；放完重新打开界面核对数量 |
| remote_view / close_remote_view | planet 或 platform, x, y | 打开/关闭远程视图 | |
| take_tool | **tool** | 点快捷栏按钮拿一个新工具到手上：`blueprint`（Alt+B）、`deconstruction-planner`（Alt+D）、`upgrade-planner`（Alt+U）、`blueprint-book`（新的空蓝图簿）、`copy`（Ctrl+C）、`cut`（Ctrl+X） | 新拿的工具清空手（Q）就消失，要留着得先 `stow_hand slot=N` 放进背包 |
| hold | **slot** | 打开背包，把主背包第 slot 格（从 1 开始）整叠拿到手上 | 用来拿背包里的蓝图/规划器 |
| stow_hand | slot | 手上的东西放回背包：给 slot = 打开背包点那个空格（新工具这样才能保存）；不给 = 按 Q（真物品回背包，新工具/剪贴板蓝图消失） | **主背包会自动排序**，返回实际所在格子 |
| select_area | **x1, y1, x2, y2**, alt | 拿着工具拖一个矩形（地图视图里一样能拖，不要求在手边）。alt = 按住 Shift 拖。拆除规划器：标记拆除（alt 取消标记）；升级规划器：按映射标记升级（alt 取消）；copy/cut：区域变成手上的蓝图（cut 同时把原物标记拆除）；空蓝图：打开蓝图设置窗口 | 返回区域内看到的拆除/升级标记和虚影数量；视野外的部分数不到（会提示） |
| confirm_blueprint | label, description, icons | 蓝图设置窗口的“创建蓝图”按钮，新蓝图到手上 | icons 最多 4 个物品名，不给 = 窗口自动填的（数量最多的建筑） |
| paste | - | Ctrl+V：上一次复制/剪切的内容作为蓝图回到手上 | 还没复制过会报错 |
| place_blueprint | **x, y**, direction, flip, mode, parameters | 拿着蓝图在 (x,y) 点一下（预览中心放在那里）。direction 旋转（R），flip `h`（F 左右）/`v`（G 上下）/`hv`；mode `normal` / `force`（Shift：挡路的树、石头、冲突的建筑一起标记拆除）/ `superforce`（Ctrl+Shift）。参数化蓝图要给 parameters = {参数 id 或名字: 值}（物品/配方/流体名或数字），就是游戏放置时弹出的填参数窗口 | 放的是虚影，建设机器人（或自己手放物品）来建；蓝图留在手上；被挡住什么都没放会报错并提示 force |
| undo / redo | - | Ctrl+Z / Ctrl+Y | 能撤销放蓝图、拆除/升级标记、剪切、手动建造/拆除等；没有可撤销的会报错 |
| import_blueprint | **string** | 快捷栏“导入字符串”，粘贴，导入 → 蓝图/蓝图书/规划器到手上 | 本地先解码检查，坏字符串直接报错；长字符串按真客户端分段发送（15KB 约 4 秒） |
| export_blueprint | **slot** | 打开背包第 slot 格的蓝图/蓝图书/规划器，点“导出字符串” | 手上的蓝图要先 `stow_hand slot=N` |
| book_page | **page** | 手上拿着蓝图簿时滚鼠标滚轮，直到第 page 页成为当前页 | 滚轮只翻**最内层**的当前簿（当前页是子簿时，翻的是子簿里面），page 是那本簿 `pages` 里的编号；返回翻的是哪本 `book` |
| book_take | **slot, page** | 打开背包第 slot 格的蓝图簿，左键点第 page 页：这一页（蓝图/规划器/子簿）被**拿出簿子**到手上 | 和游戏一样会从簿里取走；用完 `book_put` 放回。要用另一本子簿，就这样先把它拿出来 |
| book_put | **slot**, page | 手上的蓝图/规划器/簿放进背包第 slot 格的蓝图簿的第 page 页（空页），不给 = 第一个空页 | |
| drag_blueprint | **points**, direction, flip, mode, parameters | 拿着蓝图按住左键拖：points = [[x,y],...] 拖过的位置，每个位置放一份（和真拖动一样，挡住的那份游戏会跳过） | 间隔一般用蓝图的 `size`（建筑实际占的格子） |
| edit_blueprint | **slot**, label, description, icons, snap_to_grid, absolute, grid_offset | 打开背包第 slot 格的蓝图改设置：名字、描述、图标（1–4 个物品/流体/虚拟信号名，如 `signal-A`）、网格对齐 snap_to_grid [宽,高]（false = 关）、absolute（对齐到地图网格）、grid_offset [x,y]。只改给了的，内容不变 | 网格设置是游戏窗口随“重新选择内容”一起发的：发完马上把选择工具丢掉 = 不重选 |
| reassign_blueprint | **slot, x1, y1, x2, y2** | 背包第 slot 格蓝图窗口的“选择新内容”，再拖这个矩形：同一张蓝图换成这片区域的建筑（名字/图标/描述/网格保留） | 区域里没有自己的建筑 = 蓝图不变，会报错 |
| parametrise_blueprint | **slot, parameters** | 背包第 slot 格蓝图的“参数化”窗口，parameters = 整个新参数列表：`{"id": 现在用的物品/配方/流体/信号名, "parameter": "parameter-0".."parameter-9", "name": 显示名, quality?, comparator?, "ingredient-of"/"product-of": 配方?}` 或数字 `{"number": 7, "name":…, "variable": "x"?, "formula": "x*2"?, "parametrise": false?}` | 放的时候用 place_blueprint / drag_blueprint 的 parameters 填值 |
| delete_item | **slot** | 打开背包第 slot 格的蓝图/蓝图簿/规划器，按垃圾桶（删除）按钮 | 删掉就没了 |
| library_save / library_list / library_take / library_delete | slot, name | 个人蓝图库（B）：存入背包某格的蓝图/簿/规划器（物品留在背包）、列出、取一份到手上、删除 | 库存在本机 `run/<名字>/blueprint_library.json`（真客户端的个人库也是本地文件）；取出 = 客户端导入字符串，不是游戏的库同步协议 |
| set_upgrade_mapping | **slot, row**, old, new, old_quality, comparator, new_quality | 打开背包第 slot 格的升级规划器，设置第 row 行（从 1 开始）：old → new。建筑（如 transport-belt → fast-transport-belt），或插件（如 speed-module → speed-module-2：机器里的插件被换掉）；old_quality + comparator（= < > <= >= !=）限定旧的品质（不给 = 任意品质），new_quality = 换成的品质（如 assembling-machine-2 普通 → 罕见）；不给 old/new = 清空这一侧 | 只能映射同一类、同样大小的建筑，插件只能换插件（游戏界面只给这些选项） |
| set_decon_options | **slot**, entity_mode, tile_mode, trees_and_rocks_only, tile_selection | 背包第 slot 格拆除规划器窗口里的开关：entity_mode / tile_mode = `whitelist`（只拆列出的）/ `blacklist`（列出的不拆）；trees_and_rocks_only 只拆树和石头；tile_selection = `normal` / `always` / `never` / `only`（地砖拆不拆）。只改给了的 | 游戏规则：“只拆树和石头”＋黑名单时，会标记除树以外的所有东西（游戏自己就这样） |
| set_decon_filter | **slot, row**, entity, tile, quality, comparator | 拆除规划器的第 row 个过滤格（从 1 开始）：entity = 建筑/树/石头名（可带品质条件），或 tile = 地砖名；都不给 = 清空这格建筑过滤（tile="" 清空地砖格） | 白名单/黑名单用 set_decon_options 切 |
| skip_cutscene | - | 新地图开场按 TAB | |
| status | - | 位置、血量、手上、手搓队列、背包、研究 | 只读 |
| cancel | - | 打断正在跑的动作 | |

实体参数（entity/target）写法：`{"name":"stone-furnace","pos":[x,y]}`、`[x,y]`、单位号或名字。

其余所有游戏操作（传送带过滤、电路条件、物流请求、火箭发射、平台调度……）没有封装成动作，
直接用底层编码器：`hp.py act <编码器名> '<json>'`，编码器清单见 `docs/ACTIONS_core.md`、`docs/ACTIONS_adv.md`。
完整列表：`python hp.py skills`。

---
## 4. 读操作（真人可见范围）

感知由镜像里的 `perception.lua` 定时输出，守护进程保存最新一份。

| 想知道 | 触发 | 返回内容 / 刷新间隔 |
|---|---|---|
| 看一眼（人能读的小结） | `hp.py look` | 位置、血量、背包、研究、视野内建筑统计 |
| 自己 | `state self` | 位置、血量、地表、是否在走/挖/开车、手上拿的、打开的界面、选中的实体、操作距离、手搓队列、自己的物流请求 `requests`（格式见下）+ `requests_enabled`（个人物流开关）+ `trash_not_requested`（每 10 tick） |
| 手上/背包里的蓝图、规划器 | 主背包的 `labels`（格子号 → 蓝图/簿/规划器的名字，鼠标悬停看到的那个；没名字的不列）；`state self` 的 `cursor` 也带 `label`；`state inv` 的 `cursor_bp`（手上的蓝图：`label`、`entities` 按名字计数、`entity_count`、`size` 宽高、`list`（≤60 个时）`[名字, 相对中心 x, y, 方向?, "mirror"?]`、`tiles`/`tile_counts`、`icons`、`snap_to_grid`、`absolute_snapping`、`grid_offset`、`description`、参数化蓝图的 `parameters`；`size` = 建筑实际占的宽高）、`blueprint_to_setup`（蓝图设置窗口开着时的内容）、蓝图簿：`label`、`active` 当前页、`pages`（每页 `slot`、`name`、`label`、蓝图的 `entity_count` / 子簿的 `count`）、当前页是蓝图时 `active_bp`、是子簿时 `active_book`（同样结构，可以多层）；`opened`（打开的蓝图/规划器：`blueprint`；升级规划器的 `mappers`（含 `from_quality`/`from_comparator`/`to_quality`，插件映射 `kind: "module"`）；拆除规划器的 `decon`：`entity_mode`、`tile_mode`、`trees_and_rocks_only`、`tile_selection`、`entity_filters` [{slot,name,quality?,comparator?}]、`tile_filters`）；导出字符串在打开满 1 秒后单独发一次，`state bp_export`（大簿子导出要几秒）；`state self` 的 `undo_steps`/`redo_steps`（还能撤销/重做几步）、`cursor_record`（从蓝图库拿的蓝图） | 每 10/30 tick |
| 拆除/升级标记 | `state view` 实体行的 `deconstruct: true`、`upgrade_to`（+`upgrade_quality`）、虚影 `ghost`；被标记拆除的树/石头在顶层 `marked_for_deconstruction: [[名字,x,y]]` | 每 60 tick |
| 背包 | `state inv` | 主背包、枪、子弹、护甲、垃圾栏、打开的箱子（每 30 tick）。打开的是物流箱/接驳站/枢纽时 `opened` 里有 `requests`：`[{index, active, manual, group, filters:[{slot, name, min, quality?(非普通才有), max?, min_delivery?, import_from?(只有枢纽)}]}]`，空格不列但 `slot` 保留原编号；另有 `logistic_mode`、`request_from_buffers`（请求箱）、`trash_not_requested`、`requests_enabled` |
| 研究进度 | `state research`（完整列表：`research_full`） | 当前研究、进度、队列、已完成、可研究（每 120 tick） |
| 视野里有什么建筑 | `state view` | **能看清的范围**内（以自己为中心 5×5 个区块、按区块对齐，约 160×160 格，再并上屏幕框；其中游戏判为实时可见的区块全部给细节，不可见的格子为 `?`。角色本身就让周围 5×5 区块实时可见，真人在地图上这一块也是彩色的）：每个实体的名字、位置、方向、品质（非普通才有 `quality`）、状态（working/no_fuel/...）、配方、输入/输出/燃料、传送带两条道上的物品（`belt.left/right`）、机械臂取放位置（`pickup/drop`）、地下传送带入口/出口与配对（`io/pair`）、地下管道配对（`pair/above`）、传送带连接：`belt_in`（从哪几节来，侧面汇入标 `side: left_lane/right_lane`）、`belt_out`（往哪节去）、`shape`（straight/left/right 转弯）、`lane_in: {left:[{from, lanes}], right:[..]}`（本节左道/右道——顺着传送带方向看——各由哪节喂进来、来自对方的哪条道：直接接/转弯 left→left、right→right；侧面汇入 `lanes: both` = 对方两条道都挤进本侧这一条道；地下带入口侧面汇入同样处理）、分流器优先级/过滤 `input_priority/output_priority/filter`、所属传送线 `belt_line`（顶层 `belt_lines`：成员数、`starts` 没东西喂进来的起点、`ends` 送不出去的终点、`off_screen` 伸出屏幕处；地下带配对算连通；只按屏幕内算）；电路网络：`circuit_wires`（每个接线口 red/green，组合器分 input_red/input_green/output_red/output_green：红绿线连到哪个实体的哪个口、网络号 `net`、这根线上当前的信号 `signals`；连到屏幕外写 off_view）和 `circuit`（电路设置：启用/禁用条件、读取模式、算术/判断/选择器组合器的运算、条件、输出及各信号从红/绿哪根线读 `first_nets/nets`、常量组合器的分组和信号）；顶层 `circuit_networks`（网络号、颜色、屏幕内成员、信号）；液体接口（`ports`）、普通管道四个方向接了谁（`links: {N/E/S/W: {name,pos,unit}}`）、液体网络编号 `fluid_net`（顶层 `fluid_networks`：成员数、液体种类、混液 `mixed`；只按屏幕内的连接算）、热力接口（`heat_ports`、热管 `heat_links`）、电线杆接线范围/供电范围/铜线（`wire_reach/supply/wires`）、物流箱种类 `logistic_mode`（active-provider/passive-provider/storage/buffer/requester）和物流箱/接驳站当前生效的请求 `requests: [[物品, 数量, 品质?]]`（悬停/Alt 模式能看到的请求图标）、机器人指令平台（`logistic_radius/construction_radius` 物流/建设范围、`robots_in` 平台里停着的机器人（按名字+品质计数）、`repair_in` 修理包、`charging/waiting_to_charge` 正在充电/排队充电数、`cell_links` 范围相接的相邻平台、`logistic_net` 所属物流网络号，没电/不在网络里为 false、`status`）；顶层 `logistic_networks`（视野内平台所在的每个网络：`id`、物流/建设机器人 `available/total`、`robots_by_kind`（全网按类型+品质：停着的+飞行中的）、`flying`、成员平台 `roboports`（全网，含视野外的；角色身上的个人平台标 `mobile`））、炮台射程/盲区/扇区/射速/加成（`attack`）、车辆/蜘蛛的名字/颜色/血量/驾驶员/身体选择框（`label/color/health/driver/sel`）；铁路：每段轨道两端（front/back）左/直/右各连着哪段轨道（`links`，单位号；连到屏幕外写 `off_view`）、所属信号分段 `seg`、高架 `layer`；信号灯颜色 `signal`（open/closed/reserved…）、连锁信号 `chain`、挂在哪段轨道 `rails`、管哪个方向 `controls: {from_segment, to_segment}`；车站名 `station`、颜色、列车上限 `trains_limit`、正在来的车数 `trains_count`、停车轨道 `rail` + 方向 `rail_dir`、停着的车 `stopped_train`；车厢朝向 `orientation`（0=北，0.25=东）+ `facing`（N/SSE…）、带符号速度、车头名字 `label`、`moves`（和列车前进方向同向/反向）；顶层 `rail_segments`（被信号灯/车站切开的段：轨道列表、长度、两端的进/出信号灯、车站、另一边接哪些段 `to_segments`、所属闭塞区 `block`）和 `rail_blocks`（闭塞区由哪些段组成、有没有车占着 `occupied`）；`trains` 里加了车厢顺序、前后车头数、列车前/后端所在轨道、等哪个信号灯；地面地块（`ground` + `ground_legend`）；树、石头、敌人、资源、走路网格（`.` 可走 `#` 挡住 `w` 水 `?` 看不见）（每 60 tick） |
| 攻击报警、其他玩家、平台 | `state world` | `alerts`（游戏警报：建筑受攻击、被摧毁、缺弹药等，带位置；可编程扬声器发的自定义警报 `type=custom`，带 `message` 文字和 `icon`；最多 40 条）、在线玩家（只给可见区域内的位置；是角色实际所在位置，不是对方地图/远程视图的镜头，开着远程视图标 `in_remote_view`）、太空平台（每 120 tick） |
| 扬声器、显示器 | `state view` 实体行 | 扬声器接了线时 `circuit` 里有 `condition`、`speaker_alert`（show_alert / show_on_map / icon / message）、`speaker_params`（音量、模式等）、`speaker_circuit`；显示器有 `display`（text / icon / always_show / show_in_chart），接了线时 `circuit.messages`（每条 text / icon / condition） |
| 实时视野（雷达等） | `state radar` | `chunks`：游戏当前给本阵营实时显示的**所有**区块（直接问游戏 `is_chunk_visible`，不管视野来自谁：雷达、物流接驳站、蜘蛛机器人、队友……），离自己近的优先，最多 400 个，`live_chunks` 是总数；每个区块的建筑数量、敌人、资源（按实体位置计数，大实体只算一次，蜘蛛腿不算）。`sources`：提供视野的自家东西（雷达 3 区块半径、接驳站 4、蜘蛛机器人标 `kind: vehicle`，实测没人开时周围 5×5 区块可见；雷达没电标 `status`；只列已探索区块里的）；`other_surfaces`：其他星球和自家太空平台上同样格式的数据（合计最多 300 个区块）（每 300 tick） |
| 已探索地图 | `state charted`（`other_surfaces` = 其他星球/自家平台）；`hp.py memory [半径 [x y]] [--surface S]`；`hp.py map [x y r] [--surface S]`；`hp.py recall [x y [r]] [--surface S]` | 已探索区块、虫子领地；守护进程的记忆。`map` 给两张同样大小的图：`rows` 是地上有什么，看得见和看不见用**同一套符号**（`.` 空地 `#` 挡路 `w` 水 `B` 能走过的建筑：铁轨/传送带/管道；`?` 地图上探索过但 AI 从没近看过，内容未知；空格 = 黑雾）；`sight` 标出这一格现在在不在视野里（`o` 在视野内，`x` 视野外，按记忆画出，东西默认还在；空格 = 没见过）。CLI 把两张图左右并排打印。记忆来源：`state view` 和 `state radar`，只要有任何来源让区块实时可见（AI、队友、雷达、接驳站、蜘蛛），就会记下来；`memory` 的每个区块带 `in_sight` |
| 一节管道所在的液体网络 | `hp.py fluidnet <x y 或 单位号>` | 从 `state view` 取：这个网络的液体种类、`io`（接在网络上的设备口：抽水泵/机器/储液罐…，`flow` 是设备视角：output=往网络送，input=从网络取，`via`=接口对着的管道）、`dead_ends`（`side`: pipe 只连一边的管道端头 / above 地下管道地面那侧没接东西 / underground 地下管道没配上对）、`off_screen`（网络从这些成员处伸出屏幕，后面的看不到）、全部成员及其 `links`。只算屏幕内 |
| 区域里有什么（视野内 + 视野外） | `hp.py recall [x y [r]] [--surface S]` | 以 (x,y) 为中心、半边长 r（默认 32）范围内的所有建筑。每条的字段和 `state view` 的实体**完全一样**（配方、状态、缺电、物品、传送带进出和分道、管道连接、电路线和信号、组合器设置、铁轨连接、信号灯……），另外附带：`in_sight`（现在在不在视野里）、`last_seen`（最后一次看到它还在的 tick）、`details_as_of`（之后只从远处看到过，比如雷达，这里写的是细节最后更新的 tick）、`details`（只从远处看到过，只知道名字、位置和朝向）、`may_have_moved`（视野外的载具可能已经开走）。`view` 指向 `networks[view]`，里面是当时的传送带线、液体网络、铁轨段和闭塞区；`circuit_networks` 按网络编号给出，带最后看到的 tick。**东西离开视野后会一直保留**，只有以后再看到那个位置而它不在了（被拆、被毁、开走）才删除。人、虫子、地上物品、机器人不记。存在 `run/<名字>/memory_*.pkl`，重启后保留 |
| 事件 | `hp.py events [since]` | 聊天、死亡、研究完成、玩家进出、desync、重连等（按序号增量读取） |

| 主动推送 | `hp.py subscribe [种类...] [--since N]`；Python：`for e in hp.subscribe(kinds, since): ...` | 连接一直开着，事件一发生就推一行 JSON（与 `events` 同一序号，断线后用 `--since` 补齐），没事时每 15 s 推 `keepalive`。镜像每 10 tick（约 0.17 s）看一次，下面这些是新增的：`enemy_sighted`（会动的敌人进入势力可见范围：count / in_sight / nearest 距离 / names 计数 / 最近 20 个的 unit、pos、health、dist）、`enemy_out_of_sight`（离开可见范围或死掉超过 2 s）、`alert`（警报出现，含自定义扬声器的 message / icon）、`alert_cleared`（消失超过 3 s；游戏周期性重建的警报不会反复推）、`self_damaged`（自己掉血，每秒最多一条，lost 为累计）。连上后第一次看到的已有敌人/警报带 `already_there: true`；镜像追帧期间不推。只报事实，不做判断。 |
| 单个建筑 | `state view` 里 `entities` 对应那一行 | 状态、配方、输入输出、燃料 |
| 铁路信号灯 | `state view` 实体里 `type` 为 `rail-signal` / `rail-chain-signal` 的行，配合 `rail_segments` / `rail_blocks` | `shows` 是灯实际亮的颜色（green/red/yellow/blue）；`signal` 是本区间状态，联锁灯另有 `chain`（出口状态）；`rails` 是它挂的轨道；`controls` 写明它放行哪段到哪段（道岔口可以是列表）。信号灯是单向的：一个区间分界处如果只有一个方向的灯，这段路就只能单向通行 |
| 手上/背包/研究小结 | `do status` | |
| 污染（地图上的污染云） | `state charted` 的 `pollutant`、`pollution`、`pollution_max`（其他星球在 `other_surfaces` 里同样字段） | `pollutant` 是这个地表的污染物（nauvis 是 `pollution`，Gleba 是 `spores`；没有污染物的地表为 null）；`pollution` = `[[区块x, 区块y, 污染值], ...]`，只列**已探索**且 ≥0.05 的区块（区块 x,y 对应格子 x*32..x*32+31）；每 30 秒（1800 tick）刷新一次 |

**目前没有的读操作**：电网统计面板、生产统计面板。

---
## 5. 测试环境

参见 [faiDo 的准备步骤](README.md)。RCON 只用于隔离测试服的摆场和核对，禁止将管理端信息传入玩家决策。
