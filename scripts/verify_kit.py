#!/usr/bin/env python3
"""Scaffold, validate, discover, and record live runs for project-level Verification Kits (verify-<app>/).

A Verification Kit teaches any agent how to Launch, Doctor, Drive, collect Evidence from, and Clean up a
specific product without weakening user journeys or killing unrelated processes.

Key invariant: "A generated skill that was never executed is a draft."
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


REQUIRED_SKILL_SECTIONS = ("Launch", "Doctor", "Drive", "Evidence", "Cleanup", "Helpers")
REQUIRED_FEATURE_H2_PREFIXES = (
    "Sub-features",
    "How to get to it",
    "Driving it",
    "Gotchas",
)
REQUIRED_RUN_STEPS = ("launch", "doctor", "drive", "evidence", "cleanup")
DANGEROUS_KILL_RE = re.compile(r"\b(?:killall|pkill\s+-f|pkill\s+-9)\b", re.IGNORECASE)
NEGATION_HINTS = ("never", "don't", "do not", "avoid", "forbid", "禁止", "不要", "严禁", "不得")


def now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _slugify(name: str) -> str:
    slug = re.sub(r"[^a-z0-9-]+", "-", name.strip().lower()).strip("-")
    return slug or "app"


def _extract_h2_sections(text: str) -> dict[str, str]:
    sections: dict[str, str] = {}
    matches = list(re.finditer(r"^##\s+(.+?)\s*$", text, re.MULTILINE))
    for idx, m in enumerate(matches):
        title = m.group(1).strip()
        start = m.end()
        end = matches[idx + 1].start() if idx + 1 < len(matches) else len(text)
        sections[title] = text[start:end].strip()
    return sections


def scaffold_kit(target: Path, app_name: str, out_dir: Path | None = None) -> Path:
    """Create a draft verify-<app>/ kit directory that must be live-run before becoming verified."""
    slug = _slugify(app_name)
    kit_dir = out_dir.resolve() if out_dir else (target.resolve() / ".evolution" / f"verify-{slug}")
    (kit_dir / "features").mkdir(parents=True, exist_ok=True)
    (kit_dir / "scripts").mkdir(parents=True, exist_ok=True)

    skill_md = f"""---
name: verify-{slug}
description: Launch, diagnose, drive, collect evidence from, and clean up {app_name} end-to-end on real user paths.
---

# Verify {app_name}

Project-level verification kit for `{app_name}`. Never weaken a user journey to make a check pass.

## Launch

- Start `{app_name}` from an **empty, isolated data directory** and record the exact PID(s) to a temp pidfile.
- **Ready means usable**: wait until the first real user action works (not just port open).
- Command: `<replace with real launch command>`

## Doctor

- Strictly **read-only** health check; run before every Drive and after any failure.
- Checks: process alive, required env/ports reachable, isolated data dir active, clean console/logs.
- Command: `<replace with read-only health check>`

## Drive

- Drive through the **real user path** (UI or CLI as a real user sees it); never substitute test-only backdoor endpoints for user-facing verification.
- See `features/README.md` for feature maps and preconditions.

## Evidence

- Save screenshots, logs, traces, or DB/state snapshots to an evidence directory **outside** the temporary runtime dir so **evidence survives Cleanup**.
- Verify side effects, not just HTTP 200 or toast text. If a dry-run flag is used, document what it skips.

## Cleanup

- Stop only the PIDs started by `Launch` and remove temporary runtime state.
- **Never kill by process name** (`killall` / `pkill -f`).
- Confirm no leftover processes or mutated repo files remain, and confirm saved evidence files still exist.

## Helpers

- Reusable helper scripts live under `scripts/` (keep them deterministic and idempotent).
"""

    features_readme = f"""# {app_name} Feature Maps

Each feature map documents how a real user reaches and verifies a core capability.

| Feature | Map | Preconditions |
|---|---|---|
| Core Flow | [core-flow.md](core-flow.md) | Clean data dir from `Launch` |
"""

    sample_feature = f"""# Core Flow

> Never weaken the journey to make it pass.

## Sub-features

- Primary entry and happy path
- Validation error and recovery

## How to get to it (user POV)

1. Open the app URL/entry printed by `Launch`.
2. Navigate using visible UI controls (no undocumented deep links unless that is the real user entry).

## Driving it with <harness>

- Precondition: `Doctor` passes.
- Steps: `<replace with real browser/CLI steps>`
- Observable proof: `<replace with visible outcome + persisted side effect>`

## Gotchas

- Document known timing, auth, seed-data, or viewport pitfalls here (never work around a real product bug; report product gaps separately).
"""

    last_run = {
        "schema_version": "1",
        "status": "draft",
        "note": "Generated draft; execute Launch -> Doctor -> Drive (>=1 feature) -> Evidence -> Cleanup and run verify_kit.py record-run before treating as verified.",
    }

    (kit_dir / "SKILL.md").write_text(skill_md, encoding="utf-8")
    (kit_dir / "features" / "README.md").write_text(features_readme, encoding="utf-8")
    (kit_dir / "features" / "core-flow.md").write_text(sample_feature, encoding="utf-8")
    (kit_dir / "scripts" / ".gitkeep").write_text("", encoding="utf-8")
    (kit_dir / "last_run.json").write_text(json.dumps(last_run, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return kit_dir


def validate_kit(kit_dir: Path, *, require_live_run: bool = False) -> dict[str, Any]:
    """Deterministically validate a verify-<app>/ kit's structure, feature maps, and live-run receipt."""
    errors: list[str] = []
    warnings: list[str] = []
    features: list[str] = []

    skill_path = kit_dir / "SKILL.md"
    if not skill_path.is_file():
        errors.append(f"{kit_dir}: missing SKILL.md")
    else:
        text = skill_path.read_text(encoding="utf-8")
        sections = _extract_h2_sections(text)
        for req in REQUIRED_SKILL_SECTIONS:
            if not any(h.lower() == req.lower() or h.lower().startswith(req.lower() + " ") for h in sections):
                errors.append(f"{skill_path.name}: missing required section '## {req}'")
        cleanup_body = next((v for k, v in sections.items() if k.lower().startswith("cleanup")), "")
        for line in cleanup_body.splitlines():
            if DANGEROUS_KILL_RE.search(line) and not any(neg in line.lower() for neg in NEGATION_HINTS):
                errors.append(f"{skill_path.name} Cleanup must never kill by process name: {line.strip()[:80]}")

    feat_dir = kit_dir / "features"
    if not (feat_dir / "README.md").is_file():
        errors.append(f"{kit_dir}: missing features/README.md")
    if feat_dir.is_dir():
        feature_files = sorted(p for p in feat_dir.glob("*.md") if p.name.lower() != "readme.md")
    else:
        feature_files = []
    if not feature_files:
        errors.append(f"{kit_dir}: features/ must contain at least one feature map (*.md)")
    for fp in feature_files:
        features.append(fp.stem)
        f_sections = _extract_h2_sections(fp.read_text(encoding="utf-8"))
        for prefix in REQUIRED_FEATURE_H2_PREFIXES:
            if not any(h.lower().startswith(prefix.lower()) for h in f_sections):
                errors.append(f"features/{fp.name}: missing required heading '## {prefix}...'")

    # Live-run receipt check
    state = "draft"
    run_path = kit_dir / "last_run.json"
    last_run_data: dict[str, Any] | None = None
    if not run_path.is_file():
        msg = "verification kit has no last_run.json (draft: never executed end-to-end)"
        (errors if require_live_run else warnings).append(msg)
    else:
        try:
            last_run_data = json.loads(run_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            errors.append(f"last_run.json: invalid JSON ({exc})")
            state = "invalid"
        else:
            status = last_run_data.get("status")
            if status != "verified":
                state = "draft"
                msg = "verification kit is still a draft: never executed end-to-end (run verify_kit.py record-run after a real pass)"
                (errors if require_live_run else warnings).append(msg)
            else:
                run_errs: list[str] = []
                for field in ("feature_driven", "commit", "verified_at"):
                    if not isinstance(last_run_data.get(field), str) or not last_run_data[field].strip():
                        run_errs.append(f"last_run.json: verified run requires non-empty '{field}'")
                steps = set(last_run_data.get("steps_completed") or [])
                missing_steps = [s for s in REQUIRED_RUN_STEPS if s not in steps]
                if missing_steps:
                    run_errs.append(f"last_run.json: missing completed steps: {', '.join(missing_steps)}")
                if last_run_data.get("evidence_survived_cleanup") is not True:
                    run_errs.append("last_run.json: evidence_survived_cleanup must be true")
                ev_paths = last_run_data.get("evidence_paths")
                if not isinstance(ev_paths, list) or not any(isinstance(x, str) and x.strip() for x in ev_paths):
                    run_errs.append("last_run.json: verified run requires non-empty evidence_paths")
                if run_errs:
                    errors.extend(run_errs)
                    state = "invalid"
                else:
                    state = "verified"

    if errors and state == "verified":
        state = "invalid"

    return {
        "ok": not errors,
        "kit_dir": str(kit_dir),
        "name": kit_dir.name,
        "state": state,
        "features": features,
        "last_run": last_run_data,
        "errors": errors,
        "warnings": warnings,
    }


def record_live_run(
    kit_dir: Path,
    *,
    feature: str,
    commit: str,
    evidence_paths: list[str],
    doctor_before: bool,
    cleanup_ok: bool,
    unverified_setup: list[str] | None = None,
) -> tuple[bool, dict[str, Any]]:
    """Record a verified end-to-end pass after confirming evidence files still exist post-cleanup."""
    errors: list[str] = []
    if not feature.strip():
        errors.append("feature must be non-empty")
    if not commit.strip():
        errors.append("commit must be non-empty")
    if not doctor_before:
        errors.append("--doctor-before is required (Doctor must pass before Drive)")
    if not cleanup_ok:
        errors.append("--cleanup-ok is required (Cleanup must complete with no residue)")
    if not evidence_paths:
        errors.append("at least one --evidence path is required")

    missing_ev: list[str] = []
    resolved_ev: list[str] = []
    for raw in evidence_paths:
        p = Path(raw)
        if not p.is_absolute():
            p = (kit_dir / p).resolve() if (kit_dir / p).exists() else p.resolve()
        if not p.exists():
            missing_ev.append(raw)
        else:
            resolved_ev.append(str(raw))
    if missing_ev:
        errors.append(f"evidence did not survive cleanup (missing on disk): {', '.join(missing_ev)}")

    if errors:
        return False, {"ok": False, "errors": errors}

    receipt = {
        "schema_version": "1",
        "status": "verified",
        "feature_driven": feature.strip(),
        "commit": commit.strip(),
        "verified_at": now_iso(),
        "steps_completed": list(REQUIRED_RUN_STEPS),
        "evidence_survived_cleanup": True,
        "evidence_paths": resolved_ev,
        "unverified_setup_steps": list(unverified_setup or []),
    }
    (kit_dir / "last_run.json").write_text(json.dumps(receipt, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return True, {"ok": True, "receipt": receipt}


def discover_kits(target: Path) -> list[dict[str, Any]]:
    """Auto-discover verify-*/ kits inside a target repository."""
    if not target.exists() or not target.is_dir():
        return []
    found: list[dict[str, Any]] = []
    seen: set[Path] = set()
    for base_rel in (".evolution", "skills", ".cursor/skills"):
        base = target / base_rel
        if not base.is_dir():
            continue
        for skill_md in sorted(base.glob("verify-*/SKILL.md")):
            kit_dir = skill_md.parent.resolve()
            if kit_dir in seen:
                continue
            seen.add(kit_dir)
            res = validate_kit(kit_dir, require_live_run=False)
            found.append({
                "name": kit_dir.name,
                "path": str(skill_md.resolve()),
                "kit_dir": str(kit_dir),
                "state": res["state"],
                "features": res["features"],
                "errors": res["errors"],
            })
    return found


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Scaffold, validate, and record live runs for project Verification Kits.")
    sub = parser.add_subparsers(dest="command", required=True)

    p_scaf = sub.add_parser("scaffold", help="Generate a draft verify-<app>/ kit skeleton.")
    p_scaf.add_argument("--target", type=Path, default=Path("."))
    p_scaf.add_argument("--app", required=True, help="Application name/slug (creates verify-<slug>/).")
    p_scaf.add_argument("--out", type=Path, default=None)
    p_scaf.add_argument("--json", action="store_true")

    p_val = sub.add_parser("validate", help="Validate a verify-<app>/ kit.")
    p_val.add_argument("kit_dir", type=Path)
    p_val.add_argument("--require-live-run", action="store_true", help="Fail if last_run.json is still draft or missing.")
    p_val.add_argument("--json", action="store_true")

    p_rec = sub.add_parser("record-run", help="Record a verified live pass after confirming evidence survived cleanup.")
    p_rec.add_argument("kit_dir", type=Path)
    p_rec.add_argument("--feature", required=True)
    p_rec.add_argument("--commit", required=True)
    p_rec.add_argument("--evidence", action="append", required=True)
    p_rec.add_argument("--doctor-before", action="store_true")
    p_rec.add_argument("--cleanup-ok", action="store_true")
    p_rec.add_argument("--unverified-setup", action="append", default=[])
    p_rec.add_argument("--json", action="store_true")

    p_disc = sub.add_parser("discover", help="Discover verify-*/ kits in a target repository.")
    p_disc.add_argument("--target", type=Path, default=Path("."))
    p_disc.add_argument("--json", action="store_true")

    args = parser.parse_args(argv)

    if args.command == "scaffold":
        kit_dir = scaffold_kit(args.target, args.app, args.out)
        if args.json:
            print(json.dumps({"ok": True, "kit_dir": str(kit_dir), "state": "draft"}, ensure_ascii=False, indent=2))
        else:
            print(f"Scaffolded draft verification kit at {kit_dir} (run end-to-end and use record-run before marking verified)")
        return 0

    if args.command == "validate":
        res = validate_kit(args.kit_dir.resolve(), require_live_run=args.require_live_run)
        if args.json:
            print(json.dumps(res, ensure_ascii=False, indent=2))
        else:
            for e in res["errors"]:
                print(f"error: {e}")
            for w in res["warnings"]:
                print(f"warning: {w}")
            if res["ok"]:
                print(f"verify_kit: ok ({res['name']} state={res['state']}, features={len(res['features'])})")
        return 0 if res["ok"] else 1

    if args.command == "record-run":
        ok, res = record_live_run(
            args.kit_dir.resolve(),
            feature=args.feature,
            commit=args.commit,
            evidence_paths=args.evidence,
            doctor_before=args.doctor_before,
            cleanup_ok=args.cleanup_ok,
            unverified_setup=args.unverified_setup,
        )
        if args.json:
            print(json.dumps(res, ensure_ascii=False, indent=2))
        elif ok:
            print(f"Recorded verified live run for {args.feature} @ {args.commit}")
        else:
            for e in res["errors"]:
                print(f"error: {e}", file=sys.stderr)
        return 0 if ok else 2

    if args.command == "discover":
        kits = discover_kits(args.target.resolve())
        if args.json:
            print(json.dumps({"ok": True, "kits": kits}, ensure_ascii=False, indent=2))
        else:
            for k in kits:
                print(f"- {k['name']} [{k['state']}]: {k['path']} (features: {', '.join(k['features'])})")
        return 0

    return 2


if __name__ == "__main__":
    sys.exit(main())
