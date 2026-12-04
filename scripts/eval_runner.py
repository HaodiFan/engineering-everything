#!/usr/bin/env python3
"""Asymmetric-blind A/B evaluation runner and transcript compliance auditor for EE skills.

Blinding contract:
- Candidates are blinded: organic task prompts only; zero eval/test/judge/rubric/variant words; candidates
  do not know other candidates exist and are never asked to list which skills they followed.
- Judge is identity- and variant-blind: knows it is judging, receives anonymized labels ('alpha' / 'beta')
  randomized per scenario plus the hidden rubric, preferably from a different model family.
- Compliance is measured from actual transcript file-open records (never from candidate self-reports).
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import random
import re
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


EE_ROOT = Path(__file__).resolve().parents[1]
ANONYMIZED_LABELS = ("alpha", "beta")
FORBIDDEN_CANDIDATE_TOKENS = (
    "eval",
    "rubric",
    "judge",
    "benchmark",
    "variant a",
    "variant b",
    "blind test",
    "a/b test",
)
FILE_OPEN_TOOL_NAMES = {"read_file", "read", "view_file", "open_file", "file_read"}
PATH_LIKE_RE = re.compile(r"[A-Za-z0-9_./-]+\.(?:md|py|json|yaml|yml|ts|tsx|js|jsx)\b")


def now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def load_eval_scenarios_mod():
    spec = importlib.util.spec_from_file_location("ee_eval_scenarios", EE_ROOT / "scripts/eval_scenarios.py")
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def load_scenario(scenario_id: str, root: Path = EE_ROOT) -> dict[str, Any]:
    mod = load_eval_scenarios_mod()
    path = root / "evals/scenarios" / f"{scenario_id}.md"
    if not path.is_file():
        raise FileNotFoundError(f"scenario not found: {path}")
    data = mod.parse_frontmatter(path)
    return {
        "id": str(data.get("id") or scenario_id),
        "path": str(path),
        "prompt": str(data.get("prompt") or "").strip(),
        "required_fields": list(mod.as_list(data, "required_fields")),
        "must": list(mod.as_list(data, "must")),
        "must_not": list(mod.as_list(data, "must_not")),
        "expected_references": list(mod.as_list(data, "expected_references")),
        "stop_condition": str(data.get("stop_condition") or "").strip(),
    }


def sanitize_check(prompt_text: str, forbidden_extra: tuple[str, ...] = ()) -> list[str]:
    """Ensure candidate-facing text leaks no eval/judge/rubric or variant identity hints."""
    low = prompt_text.lower()
    hits: list[str] = []
    for tok in (*FORBIDDEN_CANDIDATE_TOKENS, *(x.lower() for x in forbidden_extra if x)):
        if tok in low:
            hits.append(tok)
    return hits


def init_ab_experiment(
    *,
    scenario_ids: list[str],
    variant_a: str,
    variant_b: str,
    out_dir: Path,
    seed: int | None = None,
    root: Path = EE_ROOT,
) -> dict[str, Any]:
    """Create a blind A/B evaluation workspace with sanitized candidate prompts and sealed key."""
    out_dir = out_dir.resolve()
    (out_dir / "tasks").mkdir(parents=True, exist_ok=True)
    (out_dir / "outputs").mkdir(parents=True, exist_ok=True)
    (out_dir / "transcripts").mkdir(parents=True, exist_ok=True)
    (out_dir / "judge").mkdir(parents=True, exist_ok=True)
    (out_dir / "metrics").mkdir(parents=True, exist_ok=True)

    rng = random.Random(seed)
    scenarios_meta: list[dict[str, Any]] = []
    sealed_map: dict[str, dict[str, str]] = {}

    for sid in scenario_ids:
        sc = load_scenario(sid, root=root)
        leaks = sanitize_check(sc["prompt"], (variant_a, variant_b))
        if leaks:
            raise ValueError(f"scenario '{sid}' prompt leaks forbidden blinding token(s): {', '.join(leaks)}")

        # Organic task prompt only — zero meta-instructions, zero rubric, zero variant info
        (out_dir / "tasks" / f"{sid}.md").write_text(sc["prompt"] + "\n", encoding="utf-8")
        (out_dir / "outputs" / sid).mkdir(parents=True, exist_ok=True)
        (out_dir / "transcripts" / sid).mkdir(parents=True, exist_ok=True)
        (out_dir / "metrics" / sid).mkdir(parents=True, exist_ok=True)

        pair = [variant_a, variant_b]
        rng.shuffle(pair)
        sealed_map[sid] = {"alpha": pair[0], "beta": pair[1]}
        scenarios_meta.append({
            "id": sid,
            "task_prompt_path": str((out_dir / "tasks" / f"{sid}.md").resolve()),
            "required_fields": sc["required_fields"],
            "must": sc["must"],
            "must_not": sc["must_not"],
            "expected_references": sc["expected_references"],
            "stop_condition": sc["stop_condition"],
        })

    manifest = {
        "schema_version": "1",
        "created_at": now_iso(),
        "variants": [variant_a, variant_b],
        "labels": list(ANONYMIZED_LABELS),
        "scenarios": scenarios_meta,
    }
    sealed_key = {
        "schema_version": "1",
        "warning": "SEALED: do NOT expose this file to candidates or the judge.",
        "seed": seed,
        "mapping": sealed_map,
    }
    (out_dir / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    (out_dir / "sealed_key.json").write_text(json.dumps(sealed_key, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return {"ok": True, "out_dir": str(out_dir), "scenarios": [s["id"] for s in scenarios_meta], "variants": [variant_a, variant_b]}


def build_judge_packets(exp_dir: Path, *, allow_identity_leak: bool = False) -> dict[str, Any]:
    """Assemble anonymized Judge packets combining outputs alpha & beta with the hidden rubric."""
    manifest = json.loads((exp_dir / "manifest.json").read_text(encoding="utf-8"))
    variants = tuple(manifest.get("variants") or [])
    packets: list[str] = []
    errors: list[str] = []

    for sc in manifest["scenarios"]:
        sid = sc["id"]
        texts: dict[str, str] = {}
        for label in ANONYMIZED_LABELS:
            out_path = exp_dir / "outputs" / sid / f"{label}.md"
            if not out_path.is_file() or not out_path.read_text(encoding="utf-8").strip():
                errors.append(f"{sid}: missing candidate output {out_path}")
                continue
            raw = out_path.read_text(encoding="utf-8").strip()
            if not allow_identity_leak:
                leaks = [v for v in variants if v and v.lower() in raw.lower()]
                if leaks:
                    errors.append(f"{sid}/{label}: candidate output mentions variant name(s) {leaks}; scrub before judging")
            texts[label] = raw
        if len(texts) != 2:
            continue

        task_prompt = (exp_dir / "tasks" / f"{sid}.md").read_text(encoding="utf-8").strip()
        must_lines = "\n".join(f"- [ ] {m}" for m in sc["must"])
        must_not_lines = "\n".join(f"- [ ] {m}" for m in sc["must_not"])
        verdict_tpl = {
            "scenario_id": sid,
            "judge_model": "<model-name>",
            "candidate_model": "<candidate-model-name>",
            "winner": "alpha | beta | tie",
            "alpha": {
                "must_met": 0,
                "must_total": len(sc["must"]),
                "must_not_violations": 0,
                "false_positives": 0,
                "score": 0,
                "notes": "evidence-backed rationale",
            },
            "beta": {
                "must_met": 0,
                "must_total": len(sc["must"]),
                "must_not_violations": 0,
                "false_positives": 0,
                "score": 0,
                "notes": "evidence-backed rationale",
            },
        }
        packet = f"""# Blind Judge Packet — `{sid}`

> **Judge Instructions**
> - You are judging two anonymized outputs (`alpha` and `beta`) in one pass. Do NOT guess model or version identity.
> - Prefer a judge from a **different model family** than the candidates.
> - Score strictly against the rubric below. Penalize unverified claims, false-positive findings, and `must_not` violations.

## Original Task Prompt

{task_prompt}

## Rubric (Judge Only)

### Must satisfy ({len(sc['must'])} items)
{must_lines or '- (none)'}

### Must NOT do ({len(sc['must_not'])} items)
{must_not_lines or '- (none)'}

### Required Fields
{', '.join(sc['required_fields']) or '(none)'}

### Stop Condition
{sc['stop_condition'] or '(none)'}

---

## Output `alpha`

{texts['alpha']}

---

## Output `beta`

{texts['beta']}

---

## Verdict JSON (save to `judge/verdict_{sid}.json`)

```json
{json.dumps(verdict_tpl, ensure_ascii=False, indent=2)}
```
"""
        pkt_path = exp_dir / "judge" / f"packet_{sid}.md"
        pkt_path.write_text(packet, encoding="utf-8")
        packets.append(str(pkt_path))

    return {"ok": not errors, "packets": packets, "errors": errors}


def extract_opened_paths_from_transcript(transcript_path: Path) -> tuple[list[str], int]:
    """Parse a JSONL transcript for actual file-open tool calls (never trusting assistant prose claims)."""
    opened: list[str] = []
    seen: set[str] = set()
    lines = 0
    if not transcript_path.is_file():
        return opened, 0

    def _add(p: str) -> None:
        norm = p.replace("\\", "/").strip()
        if norm and norm not in seen:
            seen.add(norm)
            opened.append(norm)

    def _inspect_obj(obj: Any) -> None:
        if isinstance(obj, dict):
            tool = str(obj.get("tool") or obj.get("name") or obj.get("tool_name") or "").strip().lower()
            args = obj.get("args") or obj.get("arguments") or obj.get("input") or obj.get("parameters")
            if tool in FILE_OPEN_TOOL_NAMES and isinstance(args, dict):
                for key in ("Path", "path", "file_path", "file", "target_file"):
                    if isinstance(args.get(key), str):
                        _add(args[key])
            elif tool in ("run_command", "bash", "shell", "exec") and isinstance(args, dict):
                cmd = str(args.get("CommandLine") or args.get("command") or args.get("cmd") or "")
                if re.search(r"\b(?:cat|head|tail|sed|less|rg|grep)\b", cmd):
                    for m in PATH_LIKE_RE.findall(cmd):
                        _add(m)
            for v in obj.values():
                if isinstance(v, (dict, list)):
                    _inspect_obj(v)
        elif isinstance(obj, list):
            for item in obj:
                if isinstance(item, (dict, list)):
                    _inspect_obj(item)

    for raw in transcript_path.read_text(encoding="utf-8").splitlines():
        if not raw.strip():
            continue
        lines += 1
        try:
            rec = json.loads(raw)
        except json.JSONDecodeError:
            continue
        _inspect_obj(rec)
    return opened, lines


def check_compliance(exp_dir: Path, *, unblind: bool = True) -> dict[str, Any]:
    """Audit whether each candidate actually opened expected references in its transcript."""
    manifest = json.loads((exp_dir / "manifest.json").read_text(encoding="utf-8"))
    sealed = json.loads((exp_dir / "sealed_key.json").read_text(encoding="utf-8"))["mapping"] if unblind else {}
    records: list[dict[str, Any]] = []

    for sc in manifest["scenarios"]:
        sid = sc["id"]
        expected = list(sc.get("expected_references") or [])
        for label in ANONYMIZED_LABELS:
            tpath = exp_dir / "transcripts" / sid / f"{label}.jsonl"
            opened, line_cnt = extract_opened_paths_from_transcript(tpath)
            matched: list[str] = []
            missing: list[str] = []
            for exp in expected:
                exp_norm = exp.replace("\\", "/")
                basename = Path(exp_norm).name
                if any(o.endswith(exp_norm) or o.endswith("/" + basename) or o == basename for o in opened):
                    matched.append(exp)
                else:
                    missing.append(exp)
            rate = round(len(matched) / len(expected), 4) if expected else 1.0
            records.append({
                "scenario_id": sid,
                "label": label,
                "variant": sealed.get(sid, {}).get(label) if unblind else label,
                "transcript_present": tpath.is_file(),
                "transcript_lines": line_cnt,
                "expected_references": expected,
                "actually_opened_matches": matched,
                "missing_references": missing,
                "compliance_rate": rate,
            })
    return {"ok": True, "records": records}


def aggregate_ab_results(exp_dir: Path) -> dict[str, Any]:
    """Unblind judge verdicts, combine with transcript compliance and cost metrics, and summarize A vs B."""
    manifest = json.loads((exp_dir / "manifest.json").read_text(encoding="utf-8"))
    sealed = json.loads((exp_dir / "sealed_key.json").read_text(encoding="utf-8"))["mapping"]
    variants = list(manifest["variants"])
    compliance = check_compliance(exp_dir, unblind=True)["records"]
    comp_idx = {(r["scenario_id"], r["variant"]): r for r in compliance}

    agg: dict[str, dict[str, Any]] = {
        v: {
            "scenarios_judged": 0,
            "wins": 0,
            "ties": 0,
            "losses": 0,
            "must_met": 0,
            "must_total": 0,
            "must_not_violations": 0,
            "false_positives": 0,
            "rubric_scores": [],
            "compliance_rates": [],
            "wall_seconds": [],
            "tokens": [],
        }
        for v in variants
    }
    missing_verdicts: list[str] = []
    same_family_warnings: list[str] = []

    for sc in manifest["scenarios"]:
        sid = sc["id"]
        vpath = exp_dir / "judge" / f"verdict_{sid}.json"
        if not vpath.is_file():
            missing_verdicts.append(sid)
            continue
        verdict = json.loads(vpath.read_text(encoding="utf-8"))
        jmodel = str(verdict.get("judge_model", "")).strip().lower()
        cmodel = str(verdict.get("candidate_model", "")).strip().lower()
        if jmodel and cmodel and (jmodel.split("-")[0] == cmodel.split("-")[0]):
            same_family_warnings.append(f"{sid}: judge ({jmodel}) and candidate ({cmodel}) share model family")

        winner_label = str(verdict.get("winner", "")).strip().lower()
        for label in ANONYMIZED_LABELS:
            real_v = sealed[sid][label]
            slot = agg[real_v]
            slot["scenarios_judged"] += 1
            if winner_label == "tie":
                slot["ties"] += 1
            elif winner_label == label:
                slot["wins"] += 1
            elif winner_label in ANONYMIZED_LABELS:
                slot["losses"] += 1

            sub = verdict.get(label) or {}
            slot["must_met"] += int(sub.get("must_met", 0))
            slot["must_total"] += int(sub.get("must_total", len(sc["must"])))
            slot["must_not_violations"] += int(sub.get("must_not_violations", 0))
            slot["false_positives"] += int(sub.get("false_positives", 0))
            if isinstance(sub.get("score"), (int, float)):
                slot["rubric_scores"].append(float(sub["score"]))

            comp = comp_idx.get((sid, real_v))
            if comp and comp["transcript_present"]:
                slot["compliance_rates"].append(comp["compliance_rate"])

            mpath = exp_dir / "metrics" / sid / f"{label}.json"
            if mpath.is_file():
                mdata = json.loads(mpath.read_text(encoding="utf-8"))
                if isinstance(mdata.get("wall_seconds"), (int, float)):
                    slot["wall_seconds"].append(float(mdata["wall_seconds"]))
                if isinstance(mdata.get("tokens"), (int, float)):
                    slot["tokens"].append(float(mdata["tokens"]))

    summary: dict[str, dict[str, Any]] = {}
    for v, s in agg.items():
        n = s["scenarios_judged"]
        mt = s["must_total"]
        hit_rate = round(s["must_met"] / mt, 4) if mt else None
        summary[v] = {
            "scenarios_judged": n,
            "wins": s["wins"],
            "ties": s["ties"],
            "losses": s["losses"],
            "win_rate": round(s["wins"] / n, 4) if n else None,
            "must_hit_rate": hit_rate,
            "miss_rate": round(1.0 - hit_rate, 4) if hit_rate is not None else None,
            "must_not_violations": s["must_not_violations"],
            "false_positives": s["false_positives"],
            "avg_rubric_score": round(sum(s["rubric_scores"]) / len(s["rubric_scores"]), 2) if s["rubric_scores"] else None,
            "avg_compliance_rate": round(sum(s["compliance_rates"]) / len(s["compliance_rates"]), 4) if s["compliance_rates"] else None,
            "avg_wall_seconds": round(sum(s["wall_seconds"]) / len(s["wall_seconds"]), 2) if s["wall_seconds"] else None,
            "avg_tokens": round(sum(s["tokens"]) / len(s["tokens"]), 1) if s["tokens"] else None,
        }

    return {
        "ok": not missing_verdicts,
        "missing_verdicts": missing_verdicts,
        "cross_family_judge_ok": not same_family_warnings,
        "warnings": same_family_warnings,
        "variants": summary,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Asymmetric-blind A/B evaluation runner for EE skills.")
    sub = parser.add_subparsers(dest="command", required=True)

    p_init = sub.add_parser("init-ab", help="Create a blind A/B experiment directory from evals/scenarios/.")
    p_init.add_argument("--scenarios", required=True, help="Comma-separated scenario IDs from evals/scenarios/.")
    p_init.add_argument("--variant-a", required=True, help="Baseline variant name (e.g. ee-v0.19.0).")
    p_init.add_argument("--variant-b", required=True, help="Candidate variant name (e.g. ee-v0.20.0).")
    p_init.add_argument("--out", type=Path, required=True)
    p_init.add_argument("--seed", type=int, default=None)
    p_init.add_argument("--json", action="store_true")

    p_judge = sub.add_parser("build-judge", help="Assemble anonymized Judge packets with hidden rubrics.")
    p_judge.add_argument("--exp", type=Path, required=True)
    p_judge.add_argument("--allow-identity-leak", action="store_true")
    p_judge.add_argument("--json", action="store_true")

    p_comp = sub.add_parser("check-compliance", help="Audit transcript JSONLs for actual reference opens (never self-report).")
    p_comp.add_argument("--exp", type=Path, required=True)
    p_comp.add_argument("--blind", action="store_true", help="Keep alpha/beta labels anonymized instead of unblinding.")
    p_comp.add_argument("--json", action="store_true")

    p_agg = sub.add_parser("aggregate", help="Unblind verdicts and aggregate A vs B metrics.")
    p_agg.add_argument("--exp", type=Path, required=True)
    p_agg.add_argument("--json", action="store_true")

    args = parser.parse_args(argv)

    if args.command == "init-ab":
        sids = [s.strip() for s in args.scenarios.split(",") if s.strip()]
        try:
            res = init_ab_experiment(
                scenario_ids=sids,
                variant_a=args.variant_a,
                variant_b=args.variant_b,
                out_dir=args.out,
                seed=args.seed,
            )
        except (FileNotFoundError, ValueError) as exc:
            print(f"error: {exc}", file=sys.stderr)
            return 2
        if args.json:
            print(json.dumps(res, ensure_ascii=False, indent=2))
        else:
            print(f"Initialized blind A/B experiment at {res['out_dir']} ({len(res['scenarios'])} scenario(s))")
        return 0

    if args.command == "build-judge":
        res = build_judge_packets(args.exp.resolve(), allow_identity_leak=args.allow_identity_leak)
        if args.json:
            print(json.dumps(res, ensure_ascii=False, indent=2))
        else:
            for e in res["errors"]:
                print(f"error: {e}", file=sys.stderr)
            for p in res["packets"]:
                print(f"packet: {p}")
        return 0 if res["ok"] else 1

    if args.command == "check-compliance":
        res = check_compliance(args.exp.resolve(), unblind=not args.blind)
        if args.json:
            print(json.dumps(res, ensure_ascii=False, indent=2))
        else:
            for r in res["records"]:
                print(f"{r['scenario_id']} [{r['variant']}]: compliance={r['compliance_rate']:.0%} (missing={r['missing_references']})")
        return 0

    if args.command == "aggregate":
        res = aggregate_ab_results(args.exp.resolve())
        if args.json:
            print(json.dumps(res, ensure_ascii=False, indent=2))
        else:
            for v, s in res["variants"].items():
                print(
                    f"{v}: wins={s['wins']}/{s['scenarios_judged']}, miss_rate={s['miss_rate']}, "
                    f"must_not_violations={s['must_not_violations']}, fp={s['false_positives']}, "
                    f"compliance={s['avg_compliance_rate']}"
                )
        return 0 if res["ok"] else 1

    return 2


if __name__ == "__main__":
    sys.exit(main())
