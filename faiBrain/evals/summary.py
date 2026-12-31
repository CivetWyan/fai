"""只读一局运行库，输出评测短报及 summary.json。"""
import argparse
from collections import Counter, defaultdict
from contextlib import closing
import json
from pathlib import Path
import sqlite3
import sys
from tempfile import NamedTemporaryFile

if not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from faiBrain.evals.checkpoint import RUN, profile
from faiThink.report import summarize


MISSING = "无"
TICKS_MIN = 60 * 60
TICKS_HOUR = 60 * TICKS_MIN


def source(run):
    """档位名、记忆根目录、会话目录或直接指定的数据库。"""
    folder = Path(run)
    seed = MISSING
    if not folder.exists():
        server, _, folder = profile(run)
        settings = server / "config/map-gen-settings.json"
        if settings.is_file():
            seed = json.loads(settings.read_text(encoding="utf-8")).get("seed", MISSING)
    if folder.is_file():
        return folder, seed
    latest = folder / "latest.json"
    if latest.is_file():
        child = (folder / json.loads(latest.read_text(encoding="utf-8"))["dir"]).resolve()
        if child.parent != folder.resolve():
            raise ValueError("存档指针异常")
        folder = child
    return folder / "world.sqlite", seed


def activity(tool):
    # 仅按实际工具耗时归类，未知用途的操作保留在“其他”。
    if tool.startswith(("place", "lay_")) or tool in ("build", "set_recipe", "link_poles"):
        return "建设"
    return {"walk_to": "走路", "craft": "制作", "repair": "维护",
            "shoot": "战斗", "wait": "等待"}.get(tool, "其他")


def evidence(db, start, end, wall):
    steps, alerts = {}, {}
    seconds = Counter()
    failures = defaultdict(list)
    research = []
    for row_id, tick, kind, raw in db.execute("""
            SELECT id,tick,kind,data FROM journal
            WHERE tick BETWEEN ? AND ? AND kind IN ('intent','result','industry_stalled','event')
            ORDER BY id""", (start, end)):
        data = json.loads(raw)
        if kind == "industry_stalled" and "since" in data:
            # report 对同一停滞区间保留最后一次告警的原因。
            alerts[data["since"]] = row_id
        elif kind == "event" and data.get("event", {}).get("kind") == "research_finished":
            research.append(tick)
        elif kind == "intent" and data.get("step"):
            steps[tick] = data["step"]
        elif kind == "result" and not data.get("control"):
            step = steps.pop(data.get("sent_tick"), None)
            tool = step["name"] if step else ""
            seconds[activity(tool)] += data.get("receipt", {}).get("secs", 0)
            if step and not data.get("verified") and data.get("failure"):
                args = json.dumps(step.get("args"), sort_keys=True)
                failures[tool, args, data["failure"]].append(row_id)

    repeats = [{"tool": tool, "reason": cause, "repeats": len(ids) - 1,
                "first_id": ids[0], "last_id": ids[-1]}
               for (tool, _, cause), ids in failures.items() if len(ids) > 1]
    repeats.sort(key=lambda r: -r["repeats"])
    shares = {}
    if wall:
        seconds["动作外"] = max(0, wall - sum(seconds.values()))
        shares = {key: round(100 * value / wall, 1) for key, value in seconds.most_common()}
        shares.setdefault("等待", MISSING)
    return alerts, research, repeats, shares


def stalled_pct(gaps, start, end):
    """用工业和科研无进展的已观测区间估算停滞，合并重叠部分。"""
    covered, cursor = 0, start
    for gap in gaps:
        stop = min(gap["through_tick"], end)
        covered += max(0, stop - max(cursor, gap["since"]))
        cursor = max(cursor, stop)
    return round(100 * covered / (end - start), 1) if end > start else MISSING


def top_issues(gaps, alerts):
    """每个原因只列一次，附最长一次停滞的告警编号。"""
    groups = defaultdict(list)
    for gap in gaps:
        if gap["since"] in alerts:
            groups[gap["reason"]].append(gap)
    issues = []
    for reason, episodes in groups.items():
        longest = max(episodes, key=lambda g: g["observed_s"])
        issues.append(dict(reason=reason, occurrences=len(episodes),
                           minutes=round(sum(g["observed_s"] for g in episodes) / 60, 1),
                           longest_min=round(longest["observed_s"] / 60, 1),
                           id=alerts[longest["since"]], tick=longest["since"]))
    return sorted(issues, key=lambda issue: -issue["minutes"])[:3]


def progress(milestones, research, gaps, start, end):
    # 从最后一个新里程碑之后的首个完整十万帧区间开始，前后取等长窗口。
    if not milestones:
        return []
    last = milestones[-1][0]
    split = (last // 100_000 + 1) * 100_000
    if split >= end:
        split = last
    span = min(split - start, end - split)
    if span <= 0:
        return []
    return [dict(from_tick=a, through_tick=b,
                 milestones=sum(a < t <= b for t, _ in milestones),
                 research_finished=sum(a < t <= b for t in research),
                 stalled_pct=stalled_pct(gaps, a, b))
            for a, b in ((split - span, split), (split, split + span))]


def build(db, seed=MISSING):
    row = db.execute("SELECT data FROM snapshot WHERE id=1").fetchone()
    if not row:
        raise ValueError("没有运行快照")
    state = json.loads(row[0])
    end = state["tick"]
    start = db.execute("SELECT min(tick) FROM journal WHERE tick<=?", (end,)).fetchone()[0]
    if start is None:
        raise ValueError("没有运行记录")
    stats = summarize(db, start, end)
    alerts, research, repeats, shares = evidence(db, start, end, stats["measured_wall_s"])
    gaps = sorted(stats["industrial_gaps"], key=lambda g: g["since"])
    longest = max((g["observed_s"] for g in gaps), default=0)
    first = {}
    for tick, name in stats["milestones"]:
        first.setdefault(name, tick)
    milestones = sorted((tick, name) for name, tick in first.items())
    # 旧 intent.step 只是动作请求。控制回执也不能证明有人干预。
    return dict(result={True: "完成", False: "未完成"}.get(state.get("goal_complete"), MISSING),
                seed=state.get("seed", seed), from_tick=start, through_tick=end,
                game_hours=round((end - start) / TICKS_HOUR, 2),
                reached=milestones[-1][1] if milestones else MISSING, milestones=milestones,
                comparison=progress(milestones, research, gaps, start, end),
                interventions=MISSING, deaths=stats["deaths"],
                stalled_pct=stalled_pct(gaps, start, end), stall_basis="工业建设及科研停滞记录",
                longest_stall_min=round(longest / 60, 1), issues=top_issues(gaps, alerts),
                repeated_failures=sum(r["repeats"] for r in repeats),
                most_repeated=repeats[0] if repeats else MISSING,
                intents=MISSING, goals=MISSING, time_pct=shares,
                actions=stats["actions"], verified=stats["verified"],
                llm=dict(calls=stats["llm_calls"], tactical=MISSING, strategic=MISSING,
                         tokens_in=stats["tokens_in"], tokens_out=stats["tokens_out"], usd=MISSING))


def render(s):
    def percent(v):
        return f"{v}%" if v != MISSING else v

    lines = [f"结果 {s['result']} | 种子 {s['seed']} | 到 {s['reached']} | 游戏 {s['game_hours']}h"
             f" | 干预 {s['interventions']} | 死亡 {s['deaths']}"]
    if s["milestones"]:
        last, name = s["milestones"][-1]
        hours = (s["through_tick"] - last) / TICKS_HOUR
        lines.append(f"主线 t{last:,} 到 {name}，至 t{s['through_tick']:,} 已 {hours:.2f}h 无新里程碑")
    if s["comparison"]:
        a, b = s["comparison"]
        split = b["from_tick"]
        label = f"t{split // 10000}万" if split % 10000 == 0 else f"t{split:,}"
        lines.append(f"{label} 前后各 {(split - a['from_tick']) / TICKS_HOUR:.2f}h"
                     f" | 新里程碑 {a['milestones']} → {b['milestones']}"
                     f" | 完成科研 {a['research_finished']} → {b['research_finished']}"
                     f" | 停滞 {percent(a['stalled_pct'])} → {percent(b['stalled_pct'])}")
    lines.append(f"停滞 {percent(s['stalled_pct'])}（{s['stall_basis']}），最长 {s['longest_stall_min']} 分")
    repeat = s["most_repeated"]
    detail = (f" | 最多 {repeat['tool']} {repeat['reason']} 重复 {repeat['repeats']} 次"
              f"（#{repeat['first_id']}、#{repeat['last_id']}）" if repeat != MISSING else "")
    lines.append(f"重复失败 {s['repeated_failures']} 次{detail}")
    lines.append(f"意图 {s['intents']} | 目标 {s['goals']}")
    lines.append("时间（实测） " + (" ".join(f"{k} {percent(v)}" for k, v in s["time_pct"].items()) or MISSING))
    llm = s["llm"]
    lines.append(f"调用 {llm['calls']} 次 | 战术 {llm['tactical']} 战略 {llm['strategic']}"
                 f" | token 入 {llm['tokens_in']} 出 {llm['tokens_out']} | 费用 {llm['usd']}")
    lines.append(f"首要问题 {len(s['issues'])} 条（按累计停滞时长，编号为 journal.id）")
    for issue in s["issues"]:
        lines.append(f"#{issue['id']} {issue['reason']} | {issue['occurrences']} 次共 {issue['minutes']} 分"
                     f" | 最长 {issue['longest_min']} 分，始于 t{issue['tick']:,}")
    return "\n".join(" ".join(line.split()) for line in lines)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run", help="档位名或运行库路径")
    parser.add_argument("--out-dir", type=Path, help="默认输出到 faiThink/run/evals/<档名>/")
    args = parser.parse_args()
    try:
        path, seed = source(args.run)
        path = path.resolve(strict=True)
        if args.out_dir is None:
            # 路径输入取实际会话名，不能让绝对路径或 .. 改写输出根目录。
            label = Path(args.run).name
            if Path(args.run).exists():
                label = path.parent.name if path.name == "world.sqlite" else path.name
            args.out_dir = RUN / "evals" / (label or "run")
        wal = path.with_name(path.name + "-wal")
        # 已停写且无 WAL 时连共享内存也不碰。有 WAL 时由 SQLite 读取已提交事务。
        uri = path.as_uri() + "?mode=ro"
        if not wal.exists() or not wal.stat().st_size:
            uri += "&immutable=1"
        with closing(sqlite3.connect(uri, uri=True)) as db:
            db.execute("PRAGMA query_only=ON")
            db.execute("BEGIN")
            result = build(db, seed)
        args.out_dir.mkdir(parents=True, exist_ok=True)
        output = args.out_dir / "summary.json"
        if output.exists() and output.samefile(path):
            raise ValueError("摘要输出不能覆盖运行库")
        with NamedTemporaryFile("w", dir=args.out_dir, encoding="utf-8", delete_on_close=False) as f:
            json.dump(result, f, ensure_ascii=False, indent=2)
            f.write("\n")
            f.close()
            Path(f.name).replace(output)
        print(render(result))
    except (OSError, sqlite3.Error, ValueError, KeyError) as exc:
        parser.exit(1, f"运行摘要失败：{exc}\n")


if __name__ == "__main__":
    main()
