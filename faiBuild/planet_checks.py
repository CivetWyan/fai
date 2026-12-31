"""Repeatable local coverage of planet-specific production lines. No game access."""
import argparse
import base64
from collections import Counter
import hashlib
import json
from pathlib import Path
import sys
import time
import zlib

import fb
import plan


DATA = Path(__file__).resolve().parent / "data"
CASES = json.loads((DATA / "planet_cases.json").read_text(encoding="utf8"))


def scenarios(planet=None, item=None, matrix=False):
    for world, entries in CASES.items():
        if planet and world != planet:
            continue
        for product, rate in entries.items():
            if item and product != item:
                continue
            yield dict(planet=world, item=product, per_min=rate, layout="rows")
            if matrix and world not in ("gleba", "space-platform"):
                yield dict(planet=world, item=product, per_min=rate, layout="bus")
                yield dict(planet=world, item=product, per_min=None, layout="compact", researched="min,logistics")


def fingerprint(design):
    """Pin reference measurements to a blueprint, independent of zlib version."""
    raw = json.loads(zlib.decompress(base64.b64decode(design["blueprint"][1:])))
    payload = json.dumps(raw, separators=(",", ":"), sort_keys=True).encode()
    return hashlib.sha256(payload).hexdigest()


def check(case):
    started = time.perf_counter()
    row = dict(case)
    try:
        d = fb.design(**case)
        p = d["plan"]
        issues = list(d["validation"]["issues"])
        acquisition = p["source_only"]
        if acquisition:
            key = p["target"]
            if (not plan.resources.valid_source(p, key) or set(p["base_inputs"]) != {key}
                    or p["stages"] or d.get("place") or p["extra_inputs"]):
                issues.append(dict(code="invalid_source", level="error", message="上游直供目标的来源或布局不符。"))
        if d.get("blueprint"):
            row["sha256"] = fingerprint(d)
        if d.get("place"):
            if case["planet"] != "space-platform":
                n = sum(q["kind"] == "output" and q["item"] == p["target"] for q in d["ports"])
                if n < p.get("parallel_sections", 1):
                    issues.append(dict(code="outlets", level="error", message="部分并联组没有独立的成品出口。"))
        row.update(issues=issues, ok=not any(q["level"] == "error" for q in issues), size=d["size"],
                   entities=len(d["place"]), belt=p["belt"], planned=p["per_min"],
                   sections=p.get("parallel_sections", 1), extra_inputs=p["extra_inputs"],
                   source_only=acquisition, inputs=p["base_inputs"], imports=p["imports"],
                   sources={k: source["kind"] for k, source in p["input_sources"].items()})
    except Exception as exc:
        row.update(issues=[dict(code="exception", level="error",
                                message=f"{type(exc).__name__} {exc}")], ok=False)
    row["ms"] = round((time.perf_counter() - started) * 1000)
    return row


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--planet", choices=CASES)
    parser.add_argument("--item", help="英文原型名或中文 Wiki 物品名")
    parser.add_argument("--matrix", action="store_true", help="额外测试主总线和低科技紧凑布局")
    parser.add_argument("--jsonl", type=Path, help="按行保存每项结果")
    args = parser.parse_args()
    selected = list(scenarios(args.planet, plan.ref.resolve(args.item) if args.item else None, args.matrix))
    if not selected:
        parser.error("测试集中没有该星球和物品的组合。")
    counts = Counter()
    out = args.jsonl.open("w", encoding="utf8") if args.jsonl else None
    try:
        for case in selected:
            row = check(case)
            if out:
                print(json.dumps(row, ensure_ascii=False), file=out, flush=True)
            state = ("失败" if not row["ok"] else "上游获取" if row["source_only"]
                     else "警告" if row["issues"] else "通过")
            counts[state] += 1
            if row["issues"] or len(selected) <= 3:
                print(state, row["planet"], row["item"], row["layout"],
                      "、".join(q["message"] for q in row["issues"][:3]), flush=True)
    finally:
        if out:
            out.close()
    print(f"离线检查共 {len(selected)} 组，布局通过 {counts['通过']}，警告 {counts['警告']}，"
          f"仅上游获取 {counts['上游获取']}，失败 {counts['失败']}。")
    return int(counts["失败"] > 0)


if __name__ == "__main__":
    sys.exit(main())
