#!/usr/bin/env python3
"""Validate structured correction candidates, rule-enforcer tables, and mine recurring mistakes.

Implements EE's `/correct` engineering discipline:
- Correction ladder (strongest -> weakest): architecture > type > lint_ci > test > doc.
- Any mistake class with recurrence_count >= 2 must be fixed structurally (not doc-only).
- Any fix below architecture must explain why stronger levels did not work.
- Any structural fix (not doc-only) must include a regression_proof showing it fails on a real past mistake.
- Rule -> Enforcer tables measure the enforced ratio, reject recurring doc-only rules, and check enforcer paths.
"""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from collections import Counter
from pathlib import Path
from typing import Any


FIX_LEVELS = ("architecture", "type", "lint_ci", "test", "doc")
STRUCTURAL_LEVELS = ("architecture", "type", "lint_ci", "test")
VALID_CANDIDATE_STATUSES = {
    "no_evolution_needed",
    "candidate",
    "validated",
    "published",
    "adopted",
    "measured",
    "retired",
}
VALID_ENFORCER_STATUSES = {"active", "retired"}
LOCAL_PATH_PREFIXES = ("scripts/", "tests/", "schemas/", "data/", "skills/", "references/", ".github/")


def _nonempty_str(value: Any) -> bool:
    return isinstance(value, str) and bool(value.strip())


def _extract_repo_path(enforcer: str) -> str | None:
    """Extract a leading repo-relative file path from an enforcer pointer like 'scripts/foo.py::check_bar'."""
    token = enforcer.strip().split()[0].split("::")[0].split("#")[0].rstrip(",;:")
    if any(token.startswith(p) for p in LOCAL_PATH_PREFIXES):
        return token
    return None


def validate_candidate(data: Any, *, source: str = "<candidate>", repo_root: Path | None = None) -> list[str]:
    """Validate one evolution-candidate object against the structured-correction ladder."""
    errors: list[str] = []
    if not isinstance(data, dict):
        return [f"{source}: candidate must be a JSON object"]

    if data.get("schema_version") != "1":
        errors.append(f"{source}: schema_version must be '1'")
    for key in ("case_id", "task_id"):
        if not _nonempty_str(data.get(key)):
            errors.append(f"{source}: missing required field '{key}'")

    status = data.get("status")
    if status not in VALID_CANDIDATE_STATUSES:
        errors.append(f"{source}: status must be one of {', '.join(sorted(VALID_CANDIDATE_STATUSES))}")
        return errors

    if status == "no_evolution_needed":
        return errors

    if status == "retired":
        if not _nonempty_str(data.get("retire_when")) and not _nonempty_str(data.get("measured_result")):
            errors.append(f"{source}: retired candidate must record why it was retired (retire_when or measured_result)")
        return errors

    recurrence = data.get("recurrence_count")
    if not isinstance(recurrence, int) or isinstance(recurrence, bool) or recurrence < 1:
        errors.append(f"{source}: recurrence_count must be an integer >= 1")
        recurrence = 0

    refs = data.get("prior_incident_refs")
    if not isinstance(refs, list) or not all(_nonempty_str(r) for r in refs):
        errors.append(f"{source}: prior_incident_refs must be a list of non-empty incident pointers (commits/reverts/findings)")
        refs = []
    elif recurrence >= 2 and len(refs) < 2:
        errors.append(f"{source}: recurrence_count={recurrence} requires at least 2 entries in prior_incident_refs")

    fix_level = data.get("fix_level")
    if fix_level not in FIX_LEVELS:
        errors.append(f"{source}: fix_level must be one of {', '.join(FIX_LEVELS)}")
        return errors

    # Ladder rule 1: recurring mistake (>=2) cannot stop at doc-only.
    if recurrence >= 2 and fix_level == "doc":
        errors.append(
            f"{source}: recurring mistake (recurrence_count={recurrence}) cannot use fix_level='doc'; "
            "escalate to architecture, type, lint_ci, or test"
        )

    # Ladder rule 2: anything below architecture must justify why stronger levels didn't work.
    if fix_level != "architecture" and not _nonempty_str(data.get("higher_level_rejected_because")):
        errors.append(
            f"{source}: fix_level='{fix_level}' requires higher_level_rejected_because explaining why stronger levels did not work"
        )

    # Ladder rule 3: structural fixes require an enforcer and a regression proof on a real past mistake.
    if fix_level in STRUCTURAL_LEVELS:
        enforcer = data.get("enforcer")
        if not _nonempty_str(enforcer):
            errors.append(f"{source}: structural fix_level='{fix_level}' requires a non-empty enforcer")
        elif repo_root is not None:
            rel = _extract_repo_path(str(enforcer))
            if rel and not (repo_root / rel).exists():
                errors.append(f"{source}: enforcer path '{rel}' does not exist in {repo_root}")

        proof = data.get("regression_proof")
        if not isinstance(proof, dict):
            errors.append(
                f"{source}: structural fix_level='{fix_level}' requires regression_proof "
                "(historical_ref, command, expected_failure) proving the check fails on a real past mistake"
            )
        else:
            for field in ("historical_ref", "command", "expected_failure"):
                if not _nonempty_str(proof.get(field)):
                    errors.append(f"{source}: regression_proof.{field} must be non-empty")

    return errors


def validate_enforcers_table(data: Any, *, source: str = "<enforcers>", repo_root: Path | None = None) -> tuple[list[str], dict[str, Any]]:
    """Validate a Rule -> Enforcer registry and compute the enforced-rule ratio."""
    errors: list[str] = []
    stats = {
        "total_rules": 0,
        "active_rules": 0,
        "enforced_active_rules": 0,
        "doc_only_active_rules": 0,
        "retired_rules": 0,
        "enforced_ratio": 0.0,
    }
    if not isinstance(data, dict):
        return [f"{source}: enforcers table must be a JSON object"], stats
    if data.get("schema_version") != "1":
        errors.append(f"{source}: schema_version must be '1'")
    rules = data.get("rules")
    if not isinstance(rules, list) or not rules:
        errors.append(f"{source}: rules must be a non-empty list")
        return errors, stats

    seen_ids: set[str] = set()
    for idx, entry in enumerate(rules):
        ep = f"{source}.rules[{idx}]"
        if not isinstance(entry, dict):
            errors.append(f"{ep}: must be an object")
            continue
        rid = entry.get("rule_id")
        if not _nonempty_str(rid):
            errors.append(f"{ep}: rule_id is required")
            continue
        if rid in seen_ids:
            errors.append(f"{ep}: duplicate rule_id '{rid}'")
        seen_ids.add(str(rid))
        stats["total_rules"] += 1

        if not _nonempty_str(entry.get("rule")):
            errors.append(f"{ep} ({rid}): rule description is required")

        status = entry.get("status", "active")
        if status not in VALID_ENFORCER_STATUSES:
            errors.append(f"{ep} ({rid}): status must be active or retired")
            continue
        if status == "retired":
            stats["retired_rules"] += 1
            if not _nonempty_str(entry.get("retired_reason")):
                errors.append(f"{ep} ({rid}): retired rule must state retired_reason")
            continue

        stats["active_rules"] += 1
        fix_level = entry.get("fix_level")
        if fix_level not in FIX_LEVELS:
            errors.append(f"{ep} ({rid}): fix_level must be one of {', '.join(FIX_LEVELS)}")
            continue

        recurrence = entry.get("recurrence_count", 1)
        if not isinstance(recurrence, int) or isinstance(recurrence, bool) or recurrence < 1:
            errors.append(f"{ep} ({rid}): recurrence_count must be an integer >= 1")
            recurrence = 1

        enforcer = str(entry.get("enforcer", "")).strip()
        if fix_level == "doc" or not enforcer:
            stats["doc_only_active_rules"] += 1
            if fix_level != "doc" and not enforcer:
                errors.append(f"{ep} ({rid}): fix_level='{fix_level}' requires a non-empty enforcer")
            if recurrence >= 2:
                errors.append(
                    f"{ep} ({rid}): doc-only rule has recurrence_count={recurrence}; "
                    "promote to architecture, type, lint_ci, or test in the same change"
                )
        else:
            stats["enforced_active_rules"] += 1
            if repo_root is not None:
                rel = _extract_repo_path(enforcer)
                if rel and not (repo_root / rel).exists():
                    errors.append(f"{ep} ({rid}): enforcer path '{rel}' does not exist in {repo_root}")

    if stats["active_rules"] > 0:
        stats["enforced_ratio"] = round(stats["enforced_active_rules"] / stats["active_rules"], 4)
    return errors, stats


def mine_git_history(repo: Path, *, since: str | None = None, limit: int = 40) -> dict[str, Any]:
    """Mine recent commits, reverts, and fix commits to surface candidate mistake classes."""
    log_range = f"{since}..HEAD" if since else "HEAD"
    args = ["git", "-C", str(repo), "log", f"-n{limit}", "--format=%h\t%s", "--name-only", log_range]
    proc = subprocess.run(args, capture_output=True, text=True, check=False)
    if proc.returncode != 0:
        return {"ok": False, "error": proc.stderr.strip() or "git log failed"}

    commits: list[dict[str, Any]] = []
    cur: dict[str, Any] | None = None
    for raw in proc.stdout.splitlines():
        if "\t" in raw:
            if cur is not None:
                commits.append(cur)
            sha, subject = raw.split("\t", 1)
            cur = {"sha": sha.strip(), "subject": subject.strip(), "files": []}
        elif raw.strip() and cur is not None:
            cur["files"].append(raw.strip())
    if cur is not None:
        commits.append(cur)

    reverts = [c for c in commits if re.search(r"\brevert\b", c["subject"], re.IGNORECASE)]
    fixes = [c for c in commits if re.search(r"(^fix(\(|:|\s)|\bbug\b|\bhotfix\b|\bdrift\b|\bmissing\b)", c["subject"], re.IGNORECASE)]
    hotspot_files = Counter(f for c in (reverts + fixes) for f in c["files"])
    recurring_files = [{"file": f, "fix_or_revert_hits": n} for f, n in hotspot_files.most_common(15) if n >= 2]

    return {
        "ok": True,
        "repo": str(repo),
        "commits_scanned": len(commits),
        "revert_commits": [{"sha": c["sha"], "subject": c["subject"], "files": c["files"]} for c in reverts],
        "fix_commits": [{"sha": c["sha"], "subject": c["subject"], "files": c["files"]} for c in fixes],
        "recurring_hotspot_files": recurring_files,
    }


def _collect_json_files(paths: list[Path]) -> list[Path]:
    found: list[Path] = []
    for p in paths:
        if p.is_dir():
            found.extend(sorted(p.glob("*.json")))
        elif p.is_file():
            found.append(p)
        else:
            found.append(p)
    return found


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Validate structured correction candidates and rule-enforcer tables.")
    sub = parser.add_subparsers(dest="command", required=True)

    p_val = sub.add_parser("validate", help="Validate evolution-candidate JSON file(s) or directory.")
    p_val.add_argument("paths", nargs="+", type=Path)
    p_val.add_argument("--repo", type=Path, default=None, help="Repo root for checking enforcer file paths.")
    p_val.add_argument("--json", action="store_true")

    p_enf = sub.add_parser("enforcers", help="Validate a Rule -> Enforcer JSON table.")
    p_enf.add_argument("path", type=Path)
    p_enf.add_argument("--repo", type=Path, default=None, help="Repo root for checking enforcer file paths.")
    p_enf.add_argument("--json", action="store_true")

    p_mine = sub.add_parser("mine", help="Mine recent git commits, reverts, and fixes for recurring mistakes.")
    p_mine.add_argument("--repo", type=Path, default=Path("."))
    p_mine.add_argument("--since", default=None)
    p_mine.add_argument("--limit", type=int, default=40)
    p_mine.add_argument("--json", action="store_true")

    args = parser.parse_args(argv)

    if args.command == "validate":
        files = _collect_json_files(args.paths)
        all_errors: list[str] = []
        checked: list[str] = []
        for fp in files:
            if not fp.is_file():
                all_errors.append(f"{fp}: file not found")
                continue
            try:
                data = json.loads(fp.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError) as exc:
                all_errors.append(f"{fp}: invalid JSON ({exc})")
                continue
            checked.append(str(fp))
            all_errors.extend(validate_candidate(data, source=str(fp), repo_root=args.repo))
        if args.json:
            print(json.dumps({"ok": not all_errors, "checked": checked, "errors": all_errors}, ensure_ascii=False, indent=2))
        elif all_errors:
            for e in all_errors:
                print(f"error: {e}")
        else:
            print(f"correct_check: ok ({len(checked)} candidate(s) validated)")
        return 1 if all_errors else 0

    if args.command == "enforcers":
        try:
            data = json.loads(args.path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            print(f"error: cannot read {args.path}: {exc}", file=sys.stderr)
            return 2
        errors, stats = validate_enforcers_table(data, source=str(args.path), repo_root=args.repo)
        if args.json:
            print(json.dumps({"ok": not errors, "stats": stats, "errors": errors}, ensure_ascii=False, indent=2))
        elif errors:
            for e in errors:
                print(f"error: {e}")
        else:
            print(
                f"enforcers: ok ({stats['enforced_active_rules']}/{stats['active_rules']} active rules enforced, "
                f"ratio={stats['enforced_ratio']:.0%}, retired={stats['retired_rules']})"
            )
        return 1 if errors else 0

    if args.command == "mine":
        report = mine_git_history(args.repo.resolve(), since=args.since, limit=args.limit)
        if args.json:
            print(json.dumps(report, ensure_ascii=False, indent=2))
        elif not report.get("ok"):
            print(f"error: {report.get('error')}", file=sys.stderr)
            return 2
        else:
            print(f"Scanned {report['commits_scanned']} commits: {len(report['revert_commits'])} reverts, {len(report['fix_commits'])} fixes")
            for item in report["recurring_hotspot_files"]:
                print(f"  - {item['file']} ({item['fix_or_revert_hits']} fix/revert hits)")
        return 0 if report.get("ok") else 2

    return 2


if __name__ == "__main__":
    sys.exit(main())
