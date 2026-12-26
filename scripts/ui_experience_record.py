#!/usr/bin/env python3
"""Persist a user-experience decision record, with a readable business view."""
from __future__ import annotations

import argparse
import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

HEURISTICS = {
    "H01": "知道正在发生什么",
    "H02": "符合业务与用户习惯",
    "H03": "能掌控并退出",
    "H04": "相同事情有一致做法",
    "H05": "尽量避免误操作",
    "H06": "不用靠记忆完成任务",
    "H07": "新手会用，熟手高效",
    "H08": "信息主次清楚",
    "H09": "出错后能理解并恢复",
    "H10": "需要帮助时找得到",
}
STAGES = {"research": "研究与问题", "design": "方案与取舍", "build": "实现与实际走查"}
SCENARIOS = {"research": "研究新页面", "new_product": "新产品", "existing_feature": "现有产品新功能"}
PROCESS_LABELS = {"existing": "已读取前置记录", "review_only": "仅本次独立审查", "missing": "前置记录未提供", "local_change": "局部改动简记"}
STATUS_LABELS = {"PLANNED": "已考虑（待验证）", "PASS": "已验证", "ISSUE": "发现问题",
                 "N/A": "不适用", "UNVERIFIED": "未验证"}


def has_text(value: Any) -> bool:
    return isinstance(value, str) and bool(value.strip())


def validate_heuristics(value: Any, *, planning: bool = False,
                        finding_ids: set[str] | None = None,
                        require_observed: bool = False) -> list[str]:
    if not isinstance(value, dict):
        return ["十项原则必须逐项记录（H01–H10）"]
    errors = []
    allowed = {"PLANNED", "ISSUE", "N/A", "UNVERIFIED"} if planning else {"PASS", "ISSUE", "N/A", "UNVERIFIED"}
    if set(value) != set(HEURISTICS):
        errors.append("十项原则须恰好覆盖 H01–H10，不得漏项或增加未定义编号")
    observed = False
    notes = {}
    for hid in HEURISTICS:
        row = value.get(hid)
        if not isinstance(row, dict):
            errors.append(f"{hid} 缺少独立记录")
            continue
        status = row.get("status")
        if not isinstance(status, str) or status not in allowed:
            errors.append(f"{hid} 状态不合阶段要求: {status}")
            continue
        if not has_text(row.get("note")):
            errors.append(f"{hid} 必须说明该用户体验的具体情况或不适用范围")
        elif status in ("PASS", "ISSUE", "PLANNED"):
            note = row["note"].strip()
            if note in notes:
                errors.append(f"{hid} 与 {notes[note]} 共用同一结论，请分别说明具体业务现象")
            notes[note] = hid
        if status in ("PASS", "ISSUE"):
            if not has_text(row.get("evidence")):
                errors.append(f"{hid} 缺少实际证据")
            else:
                observed = True
        if status in ("PLANNED", "UNVERIFIED") and not has_text(row.get("recheck")):
            errors.append(f"{hid} 缺少验证或补证方法")
        if status == "ISSUE" and finding_ids is not None:
            ids = row.get("finding_ids")
            if not isinstance(ids, list) or not ids or any(not isinstance(i, str) or i not in finding_ids for i in ids):
                errors.append(f"{hid} 发现问题必须关联已有 finding_id")
    if require_observed and not observed:
        errors.append("没有任何实际观察证据，不能宣称通过")
    return errors


def validate_record(record: Any, *, through: str | None = None) -> list[str]:
    if not isinstance(record, dict):
        return ["记录必须是一个对象"]
    errors = []
    if record.get("schema_version") != 1 or record.get("scenario") not in SCENARIOS:
        errors.append("未知的体验记录版本或场景")
    for key in ("title", "actor", "goal"):
        if not has_text(record.get(key)):
            errors.append(f"缺少 {key}")
    events = record.get("events")
    if not isinstance(events, list):
        return errors + ["缺少阶段记录"]
    last = None
    for idx, event in enumerate(events, 1):
        if not isinstance(event, dict):
            errors.append(f"阶段 {idx} 不是对象")
            continue
        stage = event.get("stage")
        # Restart research after a change in scope; a revised design invalidates
        # the old build. Re-running the same stage is legitimate.
        if not isinstance(stage, str) or stage not in STAGES or (stage == "design" and last not in STAGES) or (
                stage == "build" and last not in ("design", "build")):
            errors.append(f"阶段 {idx} 顺序错误：先研究、再设计、再实现")
        last = stage if isinstance(stage, str) else None
        for name in ("summary", "next_step", "recorded_at"):
            if not has_text(event.get(name)):
                errors.append(f"阶段 {idx} 缺少 {name}")
        for name in ("evidence", "open_items"):
            val = event.get(name)
            if not isinstance(val, list) or any(not has_text(v) for v in val):
                errors.append(f"阶段 {idx} {name} 必须是具体文本列表")
        if not event.get("evidence") and not event.get("open_items"):
            errors.append(f"阶段 {idx} 缺少来源或待补证事项")
        if stage == "build" and not has_text(event.get("version")):
            errors.append(f"阶段 {idx} 缺少实际验证版本")
        errors.extend(f"阶段 {idx} {e}" for e in validate_heuristics(
            event.get("heuristics"), planning=stage in ("research", "design")))
    if through and (last not in STAGES or list(STAGES).index(last) < list(STAGES).index(through)):
        errors.append(f"尚未完成当前轮的「{STAGES[through]}」记录")
    return errors


def markdown(record: dict) -> str:
    def cell(value: Any) -> str:
        return str(value or "—").replace("|", "\\|").replace("\n", " ")
    lines = [f"# 体验决策记录 · {record['title']}", "", f"**场景：** {SCENARIOS[record['scenario']]}",
             f"**谁在使用：** {record['actor']}", f"**要完成什么：** {record['goal']}", "",
             "这是设计过程留痕，不是上线验收证明。", ""]
    for idx, event in enumerate(record["events"], 1):
        lines += [f"## {idx}. {STAGES[event['stage']]}", f"记录时间：{event['recorded_at']}",
                  f"**业务结论：** {event['summary']}"]
        if event.get("version"):
            lines.append(f"实际验证版本：{event['version']}")
        lines += ["\n**依据：**", *(f"- {x}" for x in event["evidence"]), "",
                  "**待确认：**", *(f"- {x}" for x in event["open_items"] or ["无新增待决事项"]), "",
                  "| 用户体验问题 | 当前判断 | 具体说明 | 证据 / 如何确认 |",
                  "|---|---|---|---|"]
        for hid, label in HEURISTICS.items():
            row = event["heuristics"][hid]
            lines.append(f"| {label} | {STATUS_LABELS[row['status']]} | {cell(row['note'])} | "
                         f"{cell('；'.join(str(row[k]) for k in ('evidence', 'recheck') if row.get(k)))} |")
        lines += ["", f"**下一步：** {event['next_step']}", ""]
    return "\n".join(lines) + "\n"


def save(path: Path, record: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(record, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    path.with_suffix(".md").write_text(markdown(record), encoding="utf-8")


def main() -> int:
    p = argparse.ArgumentParser(description="体验决策记录：按研究、方案、实现顺序保留现场依据")
    sub = p.add_subparsers(dest="command", required=True)
    init = sub.add_parser("init")
    init.add_argument("path", type=Path)
    init.add_argument("--scenario", required=True, choices=SCENARIOS)
    for name in ("title", "actor", "goal"):
        init.add_argument("--" + name, required=True)
    append = sub.add_parser("append")
    append.add_argument("path", type=Path)
    append.add_argument("--stage", required=True, choices=STAGES)
    append.add_argument("--input", type=Path, required=True)
    check = sub.add_parser("check")
    check.add_argument("path", type=Path)
    check.add_argument("--through", choices=STAGES, required=True)
    a = p.parse_args()
    try:
        if a.path.suffix != ".json":
            raise ValueError("记录必须使用 .json 文件名")
        if a.command == "init":
            if a.path.exists() or a.path.with_suffix(".md").exists():
                raise ValueError("已有记录，不覆盖历史；请追加阶段")
            record = {"schema_version": 1, "scenario": a.scenario, "title": a.title,
                      "actor": a.actor, "goal": a.goal, "events": []}
        else:
            record = json.loads(a.path.read_text(encoding="utf-8"))
            errors = validate_record(record)
            if errors:
                raise ValueError("\n".join(errors))
            if a.command == "append":
                event = json.loads(a.input.read_text(encoding="utf-8"))
                if not isinstance(event, dict):
                    raise ValueError("阶段内容必须是对象")
                record["events"].append({**event, "stage": a.stage,
                                         "recorded_at": datetime.now(timezone.utc).isoformat()})
        errors = validate_record(record, through=a.through if a.command == "check" else None)
        if errors:
            raise ValueError("\n".join(errors))
        if a.command != "check":
            save(a.path, record)
        elif not a.path.with_suffix(".md").is_file() or a.path.with_suffix(".md").read_text(encoding="utf-8") != markdown(record):
            raise ValueError("可读记录缺失或与原记录不一致；须恢复记录，不能跳过可见留痕")
        print(f"体验记录：{a.path.with_suffix('.md')}｜{STAGES[record['events'][-1]['stage']] if record['events'] else '已建立'}")
        return 0
    except (OSError, ValueError, TypeError, KeyError) as exc:
        print(f"记录未完成：{exc}")
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
