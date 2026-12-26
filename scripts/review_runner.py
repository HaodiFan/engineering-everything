#!/usr/bin/env python3
"""Script-driven post-development review orchestrator for Engineering Everything.

Features:
  - Dynamic config layering: base data/review_pipeline.json + private/project/CLI overlays
  - Declarative phase/lane/rule DAG (no hardcoded review step topology)
  - Itemized rule accounting (RV-*, UX-*, or custom ORG-*/PRJ-* rule IDs)
  - Concurrent-safe per-lane atomic submissions + append-only process logs (events.jsonl & progress.log)
  - Real-time milestone progress board on every transition + `log` / `start` / `catalog` commands

Protocol: references/review-pipeline.md | Rules: references/review-rules.md
Config: data/review_pipeline.json | Overlay schema: schemas/review-overlay.schema.json
Exit codes:
  catalog/init/status/next/prompt/start/submit/log/recheck: 0 ok, 2 validation/usage error
  finalize: 0 READY, 1 NOT_READY or INSUFFICIENT_EVIDENCE, 2 invalid/incomplete run
"""

from __future__ import annotations

import argparse
import copy
import hashlib
import importlib.util
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


EE_ROOT = Path(__file__).resolve().parents[1]
CONFIG_PATH = EE_ROOT / "data" / "review_pipeline.json"
REFERENCES_DIR = EE_ROOT / "references"

VALID_MODES = ("pr", "delivery", "release", "audit")
VALID_PROFILES = ("auto", "fast", "standard", "full")
VALID_DISPATCH_MODES = ("auto", "bundle", "parallel")
VALID_PROJECT_TYPES = (
    "auto", "web_ui", "desktop_app", "mobile_app", "data_automation",
    "backend_api", "ai_agent", "cli_sdk_tool", "browser_extension", "infra_devops",
)
VALID_LEVELS = ("L0", "L1", "L2", "L3")


def resolve_dispatch_mode(dispatch_arg: str | None, profile: str) -> str:
    if dispatch_arg in ("bundle", "parallel"):
        return dispatch_arg
    return "bundle" if profile in ("fast", "standard") else "parallel"
VALID_MATERIALS = ("auto", "code", "runnable", "prototype", "screenshot", "video")
VALID_LANE_STATUSES = ("PASS", "FAIL", "BLOCKED", "N/A")
VALID_SEVERITIES = ("P0", "P1", "P2", "P3", "blocking", "major", "minor", "suggestion")
BLOCKING_SEVERITIES = {"P0", "P1", "blocking"}
EXIT_CODE_RE = re.compile(r"(exit(?:\s*code)?|rc|returncode|status|退出码)\s*[:=：]?\s*-?\d+", re.IGNORECASE)
SEVERITY_RANK = {
    "P0": 0, "blocking": 0, "P1": 1, "major": 2, "P2": 2, "minor": 3, "P3": 3, "suggestion": 4,
}
RULE_ID_RE = re.compile(r"^(?:[A-Z][A-Z0-9]{1,7}-[A-Z0-9]+-\d{2,3}|AP-0[1-8])$")

PRODUCT_ANTI_PATTERNS: list[tuple[str, str]] = [
    ("AP-01", "Module-Driven UI（模块驱动界面）"),
    ("AP-02", "Broken Journey（旅程碎片化）"),
    ("AP-03", "Context Loss（上下文丢失）"),
    ("AP-04", "Wrong Sequence（步骤顺序错位）"),
    ("AP-05", "Premature Decision（过早/盲目决策）"),
    ("AP-06", "Missing Next Action（主入口或下一步缺失）"),
    ("AP-07", "Cognitive Overload（内部复杂性转嫁/流程阻塞）"),
    ("AP-08", "Frequency Mismatch（高低频权重错位）"),
]
ANTI_PATTERN_IDS = {ap_id for ap_id, _ in PRODUCT_ANTI_PATTERNS}

UX_GROUPS: list[tuple[str, str, int]] = [
    ("UX-META", "审计纪律", 5),
    ("UX-FLOW", "任务流程", 3),
    ("UX-IA", "导航与位置", 5),
    ("UX-VIS", "视觉层级与布局", 9),
    ("UX-TYPE", "排版文案", 6),
    ("UX-COLOR", "颜色与对比度", 5),
    ("UX-FORM", "表单与组件", 8),
    ("UX-STATE", "状态与数据反馈", 6),
    ("UX-RISK", "风险与权限控制", 5),
    ("UX-MOTION", "动效与反馈", 3),
    ("UX-PERF", "感知性能", 2),
    ("UX-RESP", "响应式适配", 4),
    ("UX-A11Y", "无障碍", 6),
    ("UX-RES", "研究检查", 3),
]
UX_RULE_ID_RE = re.compile(r"^UX-[A-Z0-9]+-\d{2}$")
UI_DESIGN_RULE_IDS = tuple(f"R{i:02d}" for i in range(1, 14))
UI_DESIGN_STATUSES = ("PASS", "FAIL", "N/A", "UNVERIFIED")
DESIGN_OBJECTIVE_IDS = tuple(f"O{i}" for i in range(1, 9))
DESIGN_FINDING_KINDS = ("gate", "quality", "enhancement")
DESIGN_CHANGE_SCOPES = ("local", "major")
DESIGN_CANDIDATE_KINDS = ("as_is", "refine", "alternative")
DESIGN_FORBIDDEN_SCORE_KEYS = ("total_score", "overall_score", "weighted_score")

WALKTHROUGH_OBSERVATION_KEYS: list[tuple[str, str]] = [
    ("entry_clarity", "首次进入是否知道从哪里开始"),
    ("action_discoverability", "能否独立发现正确操作"),
    ("module_burden", "是否被迫理解内部模块划分"),
    ("async_non_blocking", "等待/异步处理期间能否做其他工作"),
    ("context_recovery", "跨页/中断/分析完成后能否找回上下文"),
    ("next_step_clarity", "完成一步后是否知道下一步做什么"),
    ("goal_achieved", "最终是否真正达成用户目标"),
]
VALID_OBSERVATION_STATUSES = ("PASS", "FAIL", "FRICTION", "UNVERIFIED", "N/A")

STYLE_ONLY_EXTENSIONS = {".css", ".scss", ".sass", ".less"}
COPY_ONLY_TOKENS = ("locales/", "i18n/", "/copy.", "copy.ts", "copy.json", "strings.", ".po", ".pot")
TEST_PATH_RE = re.compile(r"(?:^|/)(?:tests?|__tests__|specs?|e2e)/|\.(?:test|spec)\.[a-z0-9]+$", re.IGNORECASE)
MONOREPO_PREFIX_RE = re.compile(r"^(?:apps|packages|services|modules|workspaces)/[^/]+/", re.IGNORECASE)
UI_EXTENSIONS = {".tsx", ".jsx", ".vue", ".svelte", ".css", ".scss", ".sass", ".less", ".html", ".astro"}
CODE_EXTENSIONS = UI_EXTENSIONS | {
    ".py", ".ts", ".js", ".mjs", ".cjs", ".go", ".rs", ".java", ".kt", ".swift", ".rb", ".php", ".cs", ".cpp", ".c", ".h", ".sql", ".sh",
}
DEFAULT_SIGNAL_PATTERNS: dict[str, list[str]] = {
    "arch_data": [
        "migration", "alembic", "prisma", "schema", "models", "database", "db/",
        "state_machine", "workflow", "constitution.md", "architecture.md", "docs/decisions/", "adr-",
        "permission", "rbac", "policy",
    ],
    "security": [
        "auth", "login", "oauth", "jwt", "session", "token", "secret", "crypto", "encrypt",
        "payment", "billing", "checkout", "pii", "privacy", "permission", "acl", "rbac",
        ".env", "webhook", "signature", "rpa", "scraper", "crawler",
    ],
    "dx": ["cli", "sdk", "openapi", "swagger", "graphql", "proto", "readme.md", "docs/", "api/", "routes/", "router", "endpoints"],
    "ai_automation": ["prompt", "llm", "agent", "openai", "anthropic", "gemini", "ocr", "paddle", "yolo", "cv/", "vision", "rpa", "selenium", "playwright", "eval", "rag"],
    "release": ["dockerfile", "docker-compose", ".github/workflows", "helm", "k8s", "terraform", "deploy", "changelog", "release", "migration", "alembic", "package.json", "pyproject.toml"],
    "ui_interactive": ["form", "submit", "modal", "dialog", "wizard", "step", "checkout", "approval", "auth", "login", "role", "permission", "retry", "async", "query", "mutation", "store", "state"],
    "journey_surface": [
        "pages/", "views/", "screens/", "routes/", "router", "navigation", "navbar", "sidebar", "layout",
        "workspace", "dashboard", "home", "inbox", "feed", "tabs", "wizard", "onboarding",
        "flow", "workflow", "checkout", "approval", "drawer", "modal", "notification", "decision",
    ],
}


def strip_monorepo_prefix(path: str) -> str:
    """Strip top-level app/package name (e.g. apps/workbench/...) so repo naming never false-triggers signals."""
    return MONOREPO_PREFIX_RE.sub("", path)


def is_test_file(path: str) -> bool:
    return bool(TEST_PATH_RE.search(path))


def expand_ux_coverage_preset(meta: dict[str, Any]) -> None:
    """Allow concise `meta.ux_coverage_preset = 'all_pass'` + optional `ux_overrides` instead of hand-typing 14 zero-filled groups."""
    if not isinstance(meta, dict):
        return
    if str(meta.get("ux_coverage_preset", "")).strip() != "all_pass" or "ux_coverage" in meta:
        return
    overrides = meta.get("ux_overrides") if isinstance(meta.get("ux_overrides"), dict) else {}
    cov: dict[str, Any] = {}
    for prefix, _, total in UX_GROUPS:
        ov = overrides.get(prefix) if isinstance(overrides.get(prefix), dict) else {}
        f_ids = list(ov.get("failed_ids") or [])
        u_ids = list(ov.get("unverified_ids") or [])
        na_cnt = int(ov.get("na", 0))
        passed_cnt = max(0, total - len(f_ids) - len(u_ids) - na_cnt)
        cov[prefix] = {
            "passed": passed_cnt,
            "failed": len(f_ids),
            "na": na_cnt,
            "unverified": len(u_ids),
            "failed_ids": f_ids,
            "unverified_ids": u_ids,
        }
    meta["ux_coverage"] = cov
SECRET_LINE_REGEXES = [
    ("private-key", re.compile(r"-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----")),
    ("aws-access-key", re.compile(r"\bAKIA[0-9A-Z]{16}\b")),
    ("github-token", re.compile(r"\b(?:ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9]{20,}\b")),
    ("openai-key", re.compile(r"\bsk-[A-Za-z0-9]{20,}\b")),
    ("hardcoded-secret", re.compile(r"(?i)\b(?:api_key|secret_key|access_token|password|private_key)\s*[:=]\s*['\"][^'\"\s]{8,}['\"]")),
]
TOOL_UNAVAILABLE_KEYWORDS = (
    "missing", "not found", "not installed", "unavailable", "no cli", "offline",
    "network", "timeout", "timed out", "cannot isolate", "not isolated", "interrupted",
    "缺失", "不可用", "未安装", "装不上", "无网络", "断网", "超时", "无法隔离", "未隔离", "中断",
)


def now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def short_ts(iso_str: str | None = None) -> str:
    s = iso_str or now_iso()
    return s[11:19] if len(s) >= 19 else s


def load_base_config() -> dict[str, Any]:
    return json.loads(CONFIG_PATH.read_text(encoding="utf-8"))


def discover_verification_kits(target: Path) -> list[dict[str, Any]]:
    script = EE_ROOT / "scripts" / "verify_kit.py"
    if not script.is_file() or not target.exists():
        return []
    spec = importlib.util.spec_from_file_location("ee_verify_kit", script)
    if spec is None or spec.loader is None:
        return []
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod.discover_kits(target)


def load_gate_check_module() -> Any:
    path = EE_ROOT / "scripts" / "gate_check.py"
    spec = importlib.util.spec_from_file_location("ee_gate_check", path)
    if not spec or not spec.loader:
        raise RuntimeError(f"cannot load {path}")
    module = importlib.util.module_from_spec(spec)
    sys.modules["ee_gate_check"] = module
    spec.loader.exec_module(module)
    return module


def load_experience_record_module() -> Any:
    path = EE_ROOT / "scripts" / "ui_experience_record.py"
    spec = importlib.util.spec_from_file_location("ee_ui_experience_record", path)
    if not spec or not spec.loader:
        raise RuntimeError(f"cannot load {path}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def load_html_renderer_module() -> Any:
    path = EE_ROOT / "scripts" / "review_report_html.py"
    spec = importlib.util.spec_from_file_location("ee_review_report_html", path)
    if not spec or not spec.loader:
        raise RuntimeError(f"cannot load {path}")
    module = importlib.util.module_from_spec(spec)
    sys.modules["ee_review_report_html"] = module
    spec.loader.exec_module(module)
    return module


def lane_validators(lane_obj: dict[str, Any]) -> list[str]:
    vals = list(lane_obj.get("validators") or [])
    if lane_obj.get("validator") and lane_obj["validator"] not in vals:
        vals.append(lane_obj["validator"])
    return vals


def atomic_write_text(path: Path, content: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(content)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp_name, path)
    except Exception:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise


def atomic_write_json(path: Path, payload: Any) -> None:
    atomic_write_text(path, json.dumps(payload, ensure_ascii=False, indent=2) + "\n")


def atomic_append_line(path: Path, line: str) -> None:
    """POSIX O_APPEND single-line write so concurrent subagent logs never interleave."""
    path.parent.mkdir(parents=True, exist_ok=True)
    data = (line.rstrip("\n") + "\n").encode("utf-8")
    fd = os.open(str(path), os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o644)
    try:
        os.write(fd, data)
    finally:
        os.close(fd)


def read_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def record_event(run_dir: Path, event_type: str, message: str, *, round_num: int, lane_id: str | None = None, phase_id: str | None = None, status: str | None = None, details: dict[str, Any] | None = None) -> dict[str, Any]:
    evt = {
        "ts": now_iso(),
        "round": round_num,
        "event": event_type,
        "phase_id": phase_id,
        "lane_id": lane_id,
        "status": status,
        "message": message,
        "details": details or {},
    }
    atomic_append_line(run_dir / "events.jsonl", json.dumps(evt, ensure_ascii=False))
    atomic_append_line(run_dir / "progress.log", f"[{short_ts(evt['ts'])}][R{round_num}] {message}")
    return evt


def read_events(run_dir: Path) -> list[dict[str, Any]]:
    path = run_dir / "events.jsonl"
    if not path.exists():
        return []
    events: list[dict[str, Any]] = []
    for raw in path.read_text(encoding="utf-8").splitlines():
        if raw.strip():
            try:
                events.append(json.loads(raw))
            except json.JSONDecodeError:
                continue
    return events


def discover_overlay_paths(target: Path | None, explicit_overlays: list[str] | None, no_auto_overlays: bool = False) -> list[tuple[str, Path]]:
    found: list[tuple[str, Path]] = []
    if not no_auto_overlays:
        env_assets = os.environ.get("EE_PRIVATE_ASSETS", "").strip()
        if env_assets:
            priv_root = Path(env_assets).resolve()
            if (priv_root / "review_pipeline.json").is_file():
                found.append(("private", priv_root / "review_pipeline.json"))
            if (priv_root / "review_overlays").is_dir():
                for p in sorted((priv_root / "review_overlays").glob("*.json")):
                    found.append(("private", p))
        if target and target.exists():
            evo = target / ".evolution"
            if (evo / "review_pipeline.json").is_file():
                found.append(("project", evo / "review_pipeline.json"))
            if (evo / "review_overlays").is_dir():
                for p in sorted((evo / "review_overlays").glob("*.json")):
                    found.append(("project", p))
    for raw in explicit_overlays or []:
        p = Path(raw).resolve()
        if not p.is_file():
            raise ValueError(f"overlay file not found: {raw}")
        found.append(("cli", p))
    return found


def merge_effective_config(
    target: Path | None,
    explicit_overlays: list[str] | None = None,
    no_auto_overlays: bool = False,
    enable_lanes: list[str] | None = None,
    disable_lanes_cli: list[str] | None = None,
) -> dict[str, Any]:
    """Compose base pipeline + private/project/CLI overlays with hard-gate protection."""
    cfg = copy.deepcopy(load_base_config())
    for p in cfg["phases"]:
        p.setdefault("source", "base")
    for l in cfg["lanes"]:
        l.setdefault("source", "base")
        for r in l.get("rules", []):
            r.setdefault("source", "base")

    signal_patterns = copy.deepcopy(DEFAULT_SIGNAL_PATTERNS)
    applied_overlays: list[dict[str, str]] = []
    force_require_lanes: set[str] = set()
    disabled_lanes: dict[str, str] = {}
    disabled_rules: dict[str, str] = {}

    phases_by_id = {p["id"]: p for p in cfg["phases"]}
    lanes_by_id = {l["id"]: l for l in cfg["lanes"]}

    def resolve_ref_path(raw: str, overlay_dir: Path) -> str:
        p = Path(raw)
        if p.is_absolute():
            return str(p)
        candidate = (overlay_dir / p).resolve()
        return str(candidate) if candidate.exists() else raw

    for layer, path in discover_overlay_paths(target, explicit_overlays, no_auto_overlays):
        try:
            ov = read_json(path)
        except (OSError, json.JSONDecodeError) as exc:
            raise ValueError(f"invalid overlay JSON {path}: {exc}") from exc
        if not isinstance(ov, dict) or not str(ov.get("name", "")).strip():
            raise ValueError(f"overlay {path} must be a JSON object with a non-empty 'name'")
        ov_tag = f"{layer}:{ov['name']}"
        applied_overlays.append({"layer": layer, "name": str(ov["name"]), "path": str(path)})

        # 1. signal_patterns
        for bucket, pats in (ov.get("signal_patterns") or {}).items():
            if isinstance(pats, list):
                signal_patterns.setdefault(bucket, [])
                for pat in pats:
                    s = str(pat).strip().lower()
                    if s and s not in signal_patterns[bucket]:
                        signal_patterns[bucket].append(s)

        # 2. add_phases
        for ph in ov.get("add_phases") or []:
            if not isinstance(ph, dict) or not ph.get("id"):
                raise ValueError(f"overlay {ov_tag}: add_phases item missing id")
            pid = str(ph["id"])
            if pid in phases_by_id:
                phases_by_id[pid].update({k: v for k, v in ph.items() if k != "id"})
            else:
                new_ph = {
                    "id": pid,
                    "order": ph.get("order", 2.5),
                    "title": ph.get("title", pid),
                    "goal": ph.get("goal", ""),
                    "allow_parallel": bool(ph.get("allow_parallel", True)),
                    "source": ov_tag,
                }
                cfg["phases"].append(new_ph)
                phases_by_id[pid] = new_ph

        # 3. add_lanes
        for lane in ov.get("add_lanes") or []:
            if not isinstance(lane, dict) or not lane.get("id") or not lane.get("phase") or not lane.get("rules"):
                raise ValueError(f"overlay {ov_tag}: add_lanes item requires id, phase, and non-empty rules[]")
            lid = str(lane["id"])
            if lane["phase"] not in phases_by_id:
                raise ValueError(f"overlay {ov_tag}: lane '{lid}' references unknown phase '{lane['phase']}'")
            if lid in lanes_by_id:
                raise ValueError(f"overlay {ov_tag}: lane '{lid}' already exists; use extend_lanes instead")
            rules_norm: list[dict[str, Any]] = []
            for r in lane["rules"]:
                rid = str(r.get("id", "")).strip()
                if not RULE_ID_RE.match(rid):
                    raise ValueError(f"overlay {ov_tag}: invalid rule id '{rid}' in lane '{lid}'")
                rules_norm.append({
                    "id": rid,
                    "title": str(r.get("title", rid)),
                    "check": str(r.get("check", "")),
                    "allow_na": bool(r.get("allow_na", True)),
                    **({"trigger_signals": r["trigger_signals"]} if r.get("trigger_signals") else {}),
                    **({"na_reason_default": r["na_reason_default"]} if r.get("na_reason_default") else {}),
                    "source": ov_tag,
                })
            new_lane = {
                "id": lid,
                "phase": lane["phase"],
                "title": lane.get("title", lid),
                "owner_skill": lane.get("owner_skill", "engineering-review-release"),
                "gate_steps": list(lane.get("gate_steps", [])),
                "review_roles": list(lane.get("review_roles", [])),
                "depends_on": list(lane.get("depends_on", [])),
                "upstream_notes": dict(lane.get("upstream_notes", {})),
                "can_parallel": bool(lane.get("can_parallel", True)),
                "allow_na": bool(lane.get("allow_na", True)),
                "never_waived": bool(lane.get("never_waived", False)),
                "always_required": bool(lane.get("always_required", False)),
                "requires_code_change": bool(lane.get("requires_code_change", False)),
                "required_in_modes": list(lane.get("required_in_modes", [])),
                "exclude_in_modes": list(lane.get("exclude_in_modes", [])),
                "trigger_signals": list(lane.get("trigger_signals", [])),
                "trigger_path_patterns": [str(x).lower() for x in lane.get("trigger_path_patterns", [])],
                "recheck_policy": lane.get("recheck_policy", "on_file_match"),
                "na_reason_default": lane.get("na_reason_default", f"未命中自定义模块 {lid} 触发条件。"),
                "reference_slices": list(lane.get("reference_slices", [])),
                "reference_files": [resolve_ref_path(str(rf), path.parent) for rf in lane.get("reference_files", [])],
                "anti_rationalizations": list(lane.get("anti_rationalizations", [])),
                "rules": rules_norm,
                "source": ov_tag,
            }
            cfg["lanes"].append(new_lane)
            lanes_by_id[lid] = new_lane

        # 4. extend_lanes
        for lid, ext in (ov.get("extend_lanes") or {}).items():
            if lid not in lanes_by_id:
                raise ValueError(f"overlay {ov_tag}: extend_lanes references unknown lane '{lid}'")
            target_lane = lanes_by_id[lid]
            existing_rids = {r["id"] for r in target_lane.get("rules", [])}
            for r in ext.get("add_rules") or []:
                rid = str(r.get("id", "")).strip()
                if not RULE_ID_RE.match(rid):
                    raise ValueError(f"overlay {ov_tag}: invalid rule id '{rid}' in extend_lanes.{lid}")
                if rid in existing_rids:
                    raise ValueError(f"overlay {ov_tag}: duplicate rule id '{rid}' in lane '{lid}'")
                existing_rids.add(rid)
                target_lane["rules"].append({
                    "id": rid,
                    "title": str(r.get("title", rid)),
                    "check": str(r.get("check", "")),
                    "allow_na": bool(r.get("allow_na", True)),
                    **({"trigger_signals": r["trigger_signals"]} if r.get("trigger_signals") else {}),
                    **({"na_reason_default": r["na_reason_default"]} if r.get("na_reason_default") else {}),
                    "source": ov_tag,
                })
            for dep in ext.get("add_depends_on") or []:
                if dep not in target_lane["depends_on"]:
                    target_lane["depends_on"].append(dep)
            target_lane.setdefault("reference_files", [])
            for rf in ext.get("add_reference_files") or []:
                target_lane["reference_files"].append(resolve_ref_path(str(rf), path.parent))
            for ar in ext.get("add_anti_rationalizations") or []:
                target_lane["anti_rationalizations"].append(str(ar))
            if ext.get("trigger_path_patterns"):
                target_lane.setdefault("trigger_path_patterns", [])
                target_lane["trigger_path_patterns"].extend(str(x).lower() for x in ext["trigger_path_patterns"])

        # 5. force_require_lanes / disable_lanes / disable_rules / project_types
        for pt_id, pt_obj in (ov.get("project_types") or {}).items():
            if isinstance(pt_obj, dict):
                cfg.setdefault("project_types", {})
                base_pt = copy.deepcopy(cfg["project_types"].get(pt_id) or {})
                merged_focus = list(base_pt.get("focus_points") or [])
                for fp in pt_obj.get("focus_points") or []:
                    if fp not in merged_focus:
                        merged_focus.append(str(fp))
                base_pt.update(pt_obj)
                if merged_focus:
                    base_pt["focus_points"] = merged_focus
                cfg["project_types"][pt_id] = base_pt
        for lid in ov.get("force_require_lanes") or []:
            if lid not in lanes_by_id:
                raise ValueError(f"overlay {ov_tag}: force_require_lanes references unknown lane '{lid}'")
            force_require_lanes.add(lid)
        for lid, reason in (ov.get("disable_lanes") or {}).items():
            if lid not in lanes_by_id:
                raise ValueError(f"overlay {ov_tag}: disable_lanes references unknown lane '{lid}'")
            if lanes_by_id[lid].get("never_waived"):
                raise ValueError(f"overlay {ov_tag}: cannot disable hard gate lane '{lid}' (never_waived=true)")
            if not str(reason).strip():
                raise ValueError(f"overlay {ov_tag}: disable_lanes.{lid} requires a non-empty reason")
            disabled_lanes[lid] = f"[{ov_tag}] {str(reason).strip()}"
        for rid, reason in (ov.get("disable_rules") or {}).items():
            owner = next((l for l in cfg["lanes"] if any(r["id"] == rid for r in l.get("rules", []))), None)
            if owner is None:
                raise ValueError(f"overlay {ov_tag}: disable_rules references unknown rule '{rid}'")
            rule_obj = next(r for r in owner["rules"] if r["id"] == rid)
            if owner.get("never_waived") and not rule_obj.get("allow_na", True):
                raise ValueError(f"overlay {ov_tag}: cannot disable hard rule '{rid}' on never_waived lane '{owner['id']}'")
            if not str(reason).strip():
                raise ValueError(f"overlay {ov_tag}: disable_rules.{rid} requires a non-empty reason")
            disabled_rules[rid] = f"[{ov_tag}] {str(reason).strip()}"

    for lid in enable_lanes or []:
        if lid not in lanes_by_id:
            raise ValueError(f"--enable-lane unknown lane: {lid}")
        disabled_lanes.pop(lid, None)
        force_require_lanes.add(lid)

    for raw in disable_lanes_cli or []:
        lid, _, reason = raw.partition(":")
        lid = lid.strip()
        reason = reason.strip() or "CLI --disable-lane"
        if lid not in lanes_by_id:
            raise ValueError(f"--disable-lane unknown lane: {lid}")
        if lanes_by_id[lid].get("never_waived"):
            raise ValueError(f"--disable-lane cannot disable hard gate lane '{lid}' (never_waived=true)")
        force_require_lanes.discard(lid)
        disabled_lanes[lid] = f"[cli] {reason}"

    cfg["phases"].sort(key=lambda p: p["order"])
    cfg["signal_patterns"] = signal_patterns
    cfg["applied_overlays"] = applied_overlays
    cfg["force_require_lanes"] = sorted(force_require_lanes)
    cfg["disabled_lanes"] = disabled_lanes
    cfg["disabled_rules"] = disabled_rules
    return cfg


def run_git(target: Path, args: list[str]) -> subprocess.CompletedProcess[str]:
    return subprocess.run(["git", "-C", str(target), *args], capture_output=True, text=True, check=False)


def detect_git_root(target: Path) -> Path | None:
    if not target.exists():
        return None
    proc = run_git(target, ["rev-parse", "--show-toplevel"])
    return Path(proc.stdout.strip()).resolve() if proc.returncode == 0 else None


def detect_git_common_dir(git_root: Path) -> Path | None:
    proc = run_git(git_root, ["rev-parse", "--git-common-dir"])
    if proc.returncode != 0:
        return None
    raw = Path(proc.stdout.strip())
    return raw if raw.is_absolute() else (git_root / raw).resolve()


def resolve_base_ref(git_root: Path, requested_base: str | None) -> str:
    if requested_base:
        return "WORKTREE" if requested_base.upper() == "WORKTREE" else requested_base
    head_sha = run_git(git_root, ["rev-parse", "HEAD"]).stdout.strip()
    for candidate in ("origin/main", "main", "origin/master", "master"):
        check = run_git(git_root, ["rev-parse", "--verify", candidate])
        if check.returncode == 0 and check.stdout.strip() != head_sha:
            return candidate
    if run_git(git_root, ["rev-parse", "--verify", "HEAD~1"]).returncode == 0:
        return "HEAD~1"
    return "WORKTREE"


FINGERPRINT_VERSION = 2
FINGERPRINT_IGNORED_SEGMENTS = {"__pycache__", ".pytest_cache", ".mypy_cache", ".ruff_cache", ".DS_Store"}
FINGERPRINT_IGNORED_PREFIXES = ("output/", ".ee-review/", ".evolution/metrics.jsonl")
FINGERPRINT_MAX_HASHED_BYTES = 2 * 1024 * 1024


def _fingerprint_ignored(rel: str, exclude_dirs: tuple[str, ...]) -> bool:
    if rel.startswith(FINGERPRINT_IGNORED_PREFIXES) or any(rel == d or rel.startswith(d + "/") for d in exclude_dirs):
        return True
    return any(part in FINGERPRINT_IGNORED_SEGMENTS for part in Path(rel).parts)


def compute_workspace_fingerprint(
    git_root: Path | None,
    head_sha: str,
    *,
    exclude_dirs: tuple[str, ...] = (),
    version: int = FINGERPRINT_VERSION,
) -> str:
    """Bind a verdict to the exact code under review: HEAD + tracked diff (+ untracked file contents in v2)."""
    if git_root is None:
        return f"nogit:{head_sha}"
    diff_proc = run_git(git_root, ["diff", "HEAD", "--binary"])
    digest = hashlib.sha256(diff_proc.stdout.encode("utf-8", errors="replace"))
    if version >= 2:
        untracked = run_git(git_root, ["ls-files", "--others", "--exclude-standard", "-z"])
        for rel in sorted(p for p in untracked.stdout.split("\0") if p):
            if _fingerprint_ignored(rel, exclude_dirs):
                continue
            path = git_root / rel
            digest.update(b"\0untracked:" + rel.encode("utf-8", errors="replace") + b"\0")
            try:
                size = path.stat().st_size
                digest.update(path.read_bytes() if size <= FINGERPRINT_MAX_HASHED_BYTES else f"size:{size}".encode())
            except OSError:
                digest.update(b"unreadable")
    return f"{head_sha}:{digest.hexdigest()[:12]}"


def state_dir_exclusions(git_root: Path | None, state_dir: str | Path | None) -> tuple[str, ...]:
    """Run state written inside the repo must not invalidate the run's own fingerprint."""
    if git_root is None or not state_dir:
        return ()
    try:
        rel = Path(state_dir).resolve().relative_to(git_root.resolve())
    except ValueError:
        return ()
    return (rel.as_posix(),) if rel.parts else ()


def parse_git_state(git_root: Path, base_ref: str | None, explicit_files: list[str] | None = None) -> dict[str, Any]:
    head_proc = run_git(git_root, ["rev-parse", "--short=12", "HEAD"])
    head_sha = head_proc.stdout.strip() if head_proc.returncode == 0 else "UNCOMMITTED"
    branch_proc = run_git(git_root, ["rev-parse", "--abbrev-ref", "HEAD"])
    branch = branch_proc.stdout.strip() if branch_proc.returncode == 0 else "HEAD"
    resolved_base = resolve_base_ref(git_root, base_ref)

    changed_files: list[str] = []
    added_lines = 0
    deleted_lines = 0
    diff_text_for_probe = ""

    if explicit_files:
        changed_files = sorted({f.strip() for f in explicit_files if f.strip()})
    else:
        file_set: set[str] = set()
        if resolved_base != "WORKTREE":
            names = run_git(git_root, ["diff", "--name-only", f"{resolved_base}...HEAD"])
            if names.returncode != 0:
                names = run_git(git_root, ["diff", "--name-only", resolved_base, "HEAD"])
            if names.returncode == 0:
                file_set.update(line.strip() for line in names.stdout.splitlines() if line.strip())
            numstat = run_git(git_root, ["diff", "--numstat", f"{resolved_base}...HEAD"])
            if numstat.returncode != 0:
                numstat = run_git(git_root, ["diff", "--numstat", resolved_base, "HEAD"])
            if numstat.returncode == 0:
                for line in numstat.stdout.splitlines():
                    parts = line.split("\t")
                    if len(parts) >= 2 and parts[0].isdigit() and parts[1].isdigit():
                        added_lines += int(parts[0])
                        deleted_lines += int(parts[1])
            patch = run_git(git_root, ["diff", "--unified=0", f"{resolved_base}...HEAD"])
            if patch.returncode == 0:
                diff_text_for_probe += patch.stdout

        wt_names = run_git(git_root, ["diff", "--name-only", "HEAD"])
        if wt_names.returncode == 0:
            file_set.update(line.strip() for line in wt_names.stdout.splitlines() if line.strip())
        wt_numstat = run_git(git_root, ["diff", "--numstat", "HEAD"])
        if wt_numstat.returncode == 0 and (resolved_base == "WORKTREE" or added_lines == 0):
            for line in wt_numstat.stdout.splitlines():
                parts = line.split("\t")
                if len(parts) >= 2 and parts[0].isdigit() and parts[1].isdigit():
                    added_lines += int(parts[0])
                    deleted_lines += int(parts[1])
        wt_patch = run_git(git_root, ["diff", "--unified=0", "HEAD"])
        if wt_patch.returncode == 0:
            diff_text_for_probe += "\n" + wt_patch.stdout
        changed_files = sorted(file_set)

    dirty_files = [line for line in run_git(git_root, ["status", "--short"]).stdout.splitlines() if line.strip()]
    diff_check_proc = run_git(git_root, ["diff", "--check"])
    diff_check_issues = [line for line in diff_check_proc.stdout.splitlines() if line.strip()][:20]
    has_merge_conflicts = any("conflict marker" in line.lower() for line in diff_check_issues)

    secret_clues: list[dict[str, str]] = []
    current_file = ""
    for line in diff_text_for_probe.splitlines():
        if line.startswith("+++ b/"):
            current_file = line[6:]
            continue
        if not line.startswith("+") or line.startswith("+++"):
            continue
        lower_file = current_file.lower()
        if any(m in lower_file for m in (".example", "test", "fixture", "mock", "spec", ".md")):
            continue
        for kind, regex in SECRET_LINE_REGEXES:
            if regex.search(line[1:]):
                secret_clues.append({"file": current_file or "<diff>", "kind": kind})
                if len(secret_clues) >= 10:
                    break
        if len(secret_clues) >= 10:
            break

    total_diff = added_lines + deleted_lines
    if total_diff > 1000:
        size_tier = ">1000 (split required unless approved mechanical migration)"
    elif total_diff > 500:
        size_tier = "500-1000 (split recommended or justify single topic)"
    elif total_diff > 300:
        size_tier = "300-500 (explain single-topic cohesion in PR body)"
    elif total_diff >= 100:
        size_tier = "100-300 (ideal PR range)"
    else:
        size_tier = "<100 (small change)"

    return {
        "is_git_repo": True,
        "git_root": str(git_root),
        "branch": branch,
        "base_ref": resolved_base,
        "head_sha": head_sha,
        "workspace_fingerprint": compute_workspace_fingerprint(git_root, head_sha),
        "changed_files": changed_files,
        "dirty_files": dirty_files,
        "diff_stats": {"files_changed": len(changed_files), "added": added_lines, "deleted": deleted_lines, "total": total_diff, "size_tier": size_tier},
        "pre_probes": {
            "git_diff_check_ok": diff_check_proc.returncode == 0,
            "git_diff_check_issues": diff_check_issues,
            "has_merge_conflicts": has_merge_conflicts,
            "secret_clues": secret_clues,
        },
    }


def load_intent_card_context(intent_card: str | None) -> dict[str, Any]:
    """Load optional journeys/goal/scenario from a JSON Intent Card file if present."""
    if not intent_card:
        return {"journeys": [], "goal": "", "user_and_scenario": ""}
    path = Path(intent_card)
    if not path.is_file():
        return {"journeys": [], "goal": "", "user_and_scenario": ""}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {"journeys": [], "goal": "", "user_and_scenario": ""}
    if not isinstance(data, dict):
        return {"journeys": [], "goal": "", "user_and_scenario": ""}
    raw_journeys = data.get("journeys")
    journeys = [j for j in raw_journeys if isinstance(j, dict)] if isinstance(raw_journeys, list) else []
    return {
        "journeys": journeys,
        "goal": str(data.get("goal") or "").strip(),
        "user_and_scenario": str(data.get("user_and_scenario") or "").strip(),
        "experience_record": data.get("experience_record") if isinstance(data.get("experience_record"), str) else "",
    }


def detect_project_types(
    target: Path,
    changed: list[str],
    prod_files: list[str],
    has_ui_files: bool,
    has_ui_change: bool,
    explicit_types: list[str] | None = None,
) -> dict[str, Any]:
    """Detect repo-level and diff-active project archetypes (multi-label)."""
    cleaned_explicit = [t for t in (explicit_types or []) if t and t != "auto" and t in VALID_PROJECT_TYPES]
    dep_blob_parts: list[str] = []
    repo_types: list[str] = []
    if target.exists() and target.is_dir():
        for fname in ("package.json", "pyproject.toml", "requirements.txt", "Cargo.toml", "go.mod", "pubspec.yaml"):
            p = target / fname
            if p.is_file():
                try:
                    dep_blob_parts.append(p.read_text(encoding="utf-8", errors="replace")[:32000].lower())
                except OSError:
                    pass
        for sub in ("apps", "packages", "services", "src-tauri"):
            sd = target / sub
            if sd.is_dir():
                for child in sorted(sd.glob("*/package.json"))[:6]:
                    try:
                        dep_blob_parts.append(child.read_text(encoding="utf-8", errors="replace")[:16000].lower())
                    except OSError:
                        pass
                if (sd / "Cargo.toml").is_file():
                    try:
                        dep_blob_parts.append((sd / "Cargo.toml").read_text(encoding="utf-8", errors="replace")[:16000].lower())
                    except OSError:
                        pass

    dep_blob = "\n".join(dep_blob_parts)
    has_src_tauri = (target / "src-tauri").is_dir() if target.is_dir() else False
    has_wails = (target / "wails.json").is_file() if target.is_dir() else False
    has_xcode = bool(list(target.glob("*.xcodeproj"))[:1]) if target.is_dir() else False
    has_mobile_manifest = (
        any((target / p).exists() for p in ("pubspec.yaml", "ios/Podfile", "android/app/src/main/AndroidManifest.xml", "miniprogram/app.json"))
        if target.is_dir() else False
    )
    has_skills_dir = (target / "skills").is_dir() and bool(list((target / "skills").glob("*/SKILL.md"))[:1]) if target.is_dir() else False
    has_ext_manifest = False
    if target.is_dir():
        for mf in (target / "manifest.json", target / "public" / "manifest.json", target / "extension" / "manifest.json"):
            if mf.is_file():
                try:
                    mtxt = mf.read_text(encoding="utf-8", errors="replace")[:8000]
                    if '"manifest_version"' in mtxt:
                        has_ext_manifest = True
                        break
                except OSError:
                    pass

    if has_src_tauri or has_wails or any(k in dep_blob for k in ('"electron"', '"@tauri-apps/', "tauri", "pyqt", "pyside", "wxpython")):
        repo_types.append("desktop_app")
    if has_mobile_manifest or any(k in dep_blob for k in ('"react-native"', '"expo"', "flutter")):
        repo_types.append("mobile_app")
    if has_ext_manifest:
        repo_types.append("browser_extension")
    if any(k in dep_blob for k in ("scrapy", "drissionpage", "selenium", "beautifulsoup", "airflow", "crawlee", "puppeteer")):
        repo_types.append("data_automation")
    if any(k in dep_blob for k in ("openai", "anthropic", "google-genai", "langchain", "llama-index", "paddleocr", "ultralytics", '"@modelcontextprotocol/')):
        repo_types.append("ai_agent")
    if any(k in dep_blob for k in ('"react"', '"next"', '"vue"', '"svelte"', '"vite"', '"tailwindcss"')):
        repo_types.append("web_ui")
    if any(k in dep_blob for k in ("fastapi", "django", "flask", '"express"', '"@nestjs/', "sqlalchemy", "alembic", "prisma", "gin-gonic", "spring-boot")):
        repo_types.append("backend_api")
    if has_skills_dir or '"bin"' in dep_blob or "[project.scripts]" in dep_blob or "[[bin]]" in dep_blob:
        repo_types.append("cli_sdk_tool")
    if has_xcode and "mobile_app" not in repo_types and "desktop_app" not in repo_types:
        repo_types.append("desktop_app")

    if cleaned_explicit:
        active = list(dict.fromkeys(cleaned_explicit))
        return {"active": active, "repo_detected": repo_types, "source": "cli"}

    scoped_prod = [strip_monorepo_prefix(f).lower() for f in prod_files]
    all_lower = [f.lower() for f in changed]
    active: list[str] = []

    def _hit(tokens: tuple[str, ...], pool: list[str] | None = None) -> bool:
        src = scoped_prod if pool is None else pool
        return any(any(tok in p for tok in tokens) for p in src)

    if _hit(("electron", "preload", "src-tauri/", "tauri", "wails", "pyqt", "pyside", ".xcodeproj", "tray", "ipc_main", "main_process"), all_lower) or (
        "desktop_app" in repo_types and (not changed or has_ui_change or _hit(("desktop/", "main/", "renderer/", "native/"), all_lower))
    ):
        active.append("desktop_app")

    if _hit(("ios/", "android/", "miniprogram/", "react-native", ".dart", ".kt", "podfile", "androidmanifest.xml"), all_lower) or (
        "mobile_app" in repo_types and (not changed or has_ui_change)
    ):
        active.append("mobile_app")

    if _hit(("manifest.json", "content_script", "content-script", "background.ts", "background.js", "service-worker", "sidepanel", "popup/"), all_lower) and (
        has_ext_manifest or _hit(("content_script", "content-script", "sidepanel", "extension/"), all_lower)
    ):
        active.append("browser_extension")

    if _hit(("crawl", "scrape", "spider", "rpa", "etl", "ingest", "collector", "fetcher", "drission", "scrapy", "selenium", "puppeteer", "playwright", "airflow", "pipeline_dag")) or (
        "data_automation" in repo_types and bool(prod_files) and any(Path(f).suffix.lower() in {".py", ".ts", ".js", ".go"} for f in prod_files)
    ):
        active.append("data_automation")

    if _hit(("prompt", "llm", "agent", "rag", "eval", "mcp", "ocr", "yolo", "vision", "openai", "anthropic", "gemini")) or (
        "ai_agent" in repo_types and bool(prod_files) and any(Path(f).suffix.lower() in {".py", ".ts", ".js", ".go"} for f in prod_files)
    ):
        active.append("ai_agent")

    if has_ui_change and (
        "web_ui" in repo_types
        or (has_ui_files and "mobile_app" not in active)
        or ("desktop_app" not in active and "mobile_app" not in active and "browser_extension" not in active)
    ):
        active.append("web_ui")

    if _hit(("api/", "routes/", "router", "controllers/", "services/", "models", "schema", "migrations/", "alembic", "prisma", "graphql", "grpc", "server/", "backend/", ".sql")) or (
        "backend_api" in repo_types and any(Path(f).suffix.lower() in {".py", ".go", ".java", ".rs", ".ts", ".js", ".sql"} and Path(f).suffix.lower() not in UI_EXTENSIONS for f in prod_files)
    ):
        active.append("backend_api")

    if _hit(("cli", "bin/", "scripts/", "sdk/", "skills/", "skill.md"), all_lower) or (
        "cli_sdk_tool" in repo_types and not has_ui_files and bool(changed)
    ):
        active.append("cli_sdk_tool")

    if _hit(("dockerfile", "docker-compose", ".github/workflows/", "helm/", "k8s/", "kubernetes/", "terraform/", ".tf", "ansible/"), all_lower):
        active.append("infra_devops")

    if not active and repo_types:
        active = list(repo_types[:2])
    if not active and changed:
        active = ["web_ui"] if has_ui_change else ["backend_api"]
    return {"active": list(dict.fromkeys(active)), "repo_detected": repo_types, "source": "auto"}


def detect_repo_and_signals(
    target: Path,
    git_info: dict[str, Any],
    effective_cfg: dict[str, Any],
    mode: str,
    level: str,
    material: str,
    ui_interactive_override: bool | None,
    has_release_flag: bool,
    intent_card: str | None,
    journey_override: bool | None = None,
    profile_arg: str = "auto",
    project_type_args: list[str] | None = None,
) -> dict[str, Any]:
    changed = git_info.get("changed_files", [])
    lower_files = [f.lower() for f in changed]
    prod_files = [f for f in changed if not is_test_file(f)]
    scoped_prod_lower = [strip_monorepo_prefix(f).lower() for f in prod_files]
    sp = effective_cfg["signal_patterns"]
    intent_ctx = load_intent_card_context(intent_card)
    intent_journeys = intent_ctx["journeys"]

    def any_ext(exts: set[str]) -> bool:
        return any(Path(f).suffix.lower() in exts for f in changed)

    def any_pat(bucket: str, *, prod_only: bool = True) -> bool:
        pats = sp.get(bucket, [])
        pool = scoped_prod_lower if prod_only else lower_files
        return any(any(pat in lf for pat in pats) for lf in pool)

    is_react_repo = False
    react_packages: list[str] = []
    if target.exists() and target.is_dir():
        pkg_candidates = [target / "package.json"]
        for sub in ("apps", "packages", "web", "frontend", "client"):
            sub_dir = target / sub
            if sub_dir.is_dir():
                pkg_candidates.extend(sorted(sub_dir.glob("*/package.json"))[:8])
                if (sub_dir / "package.json").exists():
                    pkg_candidates.append(sub_dir / "package.json")
        seen: set[Path] = set()
        for pkg_path in pkg_candidates:
            if not pkg_path.exists() or pkg_path in seen:
                continue
            seen.add(pkg_path)
            try:
                pkg_data = json.loads(pkg_path.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                continue
            deps: dict[str, Any] = {}
            for sec in ("dependencies", "devDependencies", "peerDependencies"):
                if isinstance(pkg_data.get(sec), dict):
                    deps.update(pkg_data[sec])
            if any(k in deps for k in ("react", "react-dom", "next", "react-native", "expo")):
                is_react_repo = True
                try:
                    react_packages.append(str(pkg_path.relative_to(target)))
                except ValueError:
                    react_packages.append(str(pkg_path))

    has_ui_files = any_ext(UI_EXTENSIONS) or any(
        any(tok in lf for tok in ("components/", "pages/", "views/", "screens/", "ui/", "frontend/", "design.md"))
        for lf in lower_files
    )
    has_code_change = bool(changed) and (any_ext(CODE_EXTENSIONS) or mode != "audit")
    if mode == "audit" and not changed:
        has_code_change = False

    has_ui_change = has_ui_files or mode == "audit" or material in ("runnable", "prototype", "screenshot", "video")
    is_react = (
        is_react_repo
        and has_code_change
        and (has_ui_files or any(Path(f).suffix.lower() in {".ts", ".tsx", ".js", ".jsx"} for f in changed))
    ) or any(Path(f).suffix.lower() in {".tsx", ".jsx"} for f in changed)

    resolved_material = ("runnable" if has_ui_change else "code") if material == "auto" else material
    if ui_interactive_override is not None:
        has_complex_ui_flow: bool | str = ui_interactive_override
    elif resolved_material == "screenshot":
        has_complex_ui_flow = False
    elif has_ui_change and any_pat("ui_interactive"):
        has_complex_ui_flow = True
    elif has_ui_change:
        has_complex_ui_flow = "unknown"
    else:
        has_complex_ui_flow = False

    has_security_surface = any_pat("security", prod_only=True)
    has_arch_or_data = any_pat("arch_data", prod_only=True)
    has_release_scope = has_release_flag or mode == "release" or any_pat("release", prod_only=False)
    diff_total = int((git_info.get("diff_stats") or {}).get("total") or 0)
    non_trivial_ui_files = [
        f for f in prod_files
        if (Path(f).suffix.lower() in UI_EXTENSIONS and Path(f).suffix.lower() not in STYLE_ONLY_EXTENSIONS)
        and not any(tok in f.lower() for tok in COPY_ONLY_TOKENS)
    ]
    non_trivial_ui_scoped = [strip_monorepo_prefix(f).lower() for f in non_trivial_ui_files]
    journey_pats = sp.get("journey_surface", []) + sp.get("ui_interactive", [])
    ui_hits_journey_pat = any(any(pat in lf for pat in journey_pats) for lf in non_trivial_ui_scoped)

    if journey_override is not None:
        has_journey_surface = journey_override
    elif intent_journeys:
        has_journey_surface = True
    elif non_trivial_ui_files and ui_hits_journey_pat and (diff_total > 120 or mode in ("delivery", "release")):
        has_journey_surface = True
    else:
        has_journey_surface = False

    effective_level = level
    level_bump_reason = ""
    if has_security_surface and level == "L0":
        effective_level = "L1"
        level_bump_reason = "涉及安全/权限/数据相关改动，按 delivery-gates.md 不得按 L0 处理，自动升至 L1。"

    if profile_arg != "auto":
        effective_profile = profile_arg
        profile_reason = f"CLI 显式指定 --profile {profile_arg}"
    elif mode in ("delivery", "release") or effective_level in ("L2", "L3") or bool(intent_journeys):
        effective_profile = "full"
        profile_reason = "团队交付 / 发布 / L2+ / 声明用户旅程契约，自动启用 full 完整档位"
    elif (
        mode == "pr"
        and effective_level in ("L0", "L1")
        and 0 < diff_total <= 250
        and not has_security_surface
        and not has_arch_or_data
        and not has_journey_surface
        and not has_release_scope
    ):
        effective_profile = "fast"
        profile_reason = f"小体量 PR（{diff_total} 行 <= 250）且无安全/架构/旅程/发布面，自动启用 fast 轻量快检档位"
    else:
        effective_profile = "standard"
        profile_reason = "常规 PR 并行审查，自动启用 standard 标准档位"

    governance_docs: list[str] = []
    if target.exists() and target.is_dir():
        for doc in ("CONSTITUTION.md", "ARCHITECTURE.md", "DESIGN.md", "BRANCHING.md", "AGENTS.md"):
            if (target / doc).exists():
                governance_docs.append(doc)
        active_design = target / "docs" / "design" / "active"
        if active_design.is_dir():
            governance_docs.extend(str(p.relative_to(target)) for p in sorted(active_design.glob("*.md"))[:5])

    private_assets_sources: list[str] = []
    if target.exists() and (target / ".evolution").exists():
        private_assets_sources.append(str((target / ".evolution").resolve()))
    env_assets = os.environ.get("EE_PRIVATE_ASSETS", "").strip()
    if env_assets and Path(env_assets).exists():
        private_assets_sources.append(str(Path(env_assets).resolve()))

    design_principle_docs: list[dict[str, str]] = []
    seen_design_paths: set[Path] = set()

    def _add_design_doc(layer: str, p: Path) -> None:
        if not p.is_file():
            return
        rp = p.resolve()
        if rp in seen_design_paths:
            return
        seen_design_paths.add(rp)
        design_principle_docs.append({"layer": layer, "name": p.name, "path": str(rp)})

    if env_assets:
        priv_root = Path(env_assets).resolve()
        for sub in ("design-principles", "taste"):
            if (priv_root / sub).is_dir():
                for md in sorted((priv_root / sub).glob("*.md")):
                    _add_design_doc("private", md)
        _add_design_doc("private", priv_root / "DESIGN.md")
    if target.exists() and target.is_dir():
        for sub in (".evolution/design-principles", ".evolution/taste"):
            if (target / sub).is_dir():
                for md in sorted((target / sub).glob("*.md")):
                    _add_design_doc("project", md)
        _add_design_doc("project", target / "DESIGN.md")

    pt_info = detect_project_types(
        target=target,
        changed=changed,
        prod_files=prod_files,
        has_ui_files=has_ui_files,
        has_ui_change=has_ui_change,
        explicit_types=project_type_args,
    )
    active_pt = pt_info["active"]
    if ("desktop_app" in active_pt or "mobile_app" in active_pt) and mode == "audit":
        has_ui_change = True

    return {
        "effective_level": effective_level,
        "level_bump_reason": level_bump_reason,
        "profile": effective_profile,
        "profile_reason": profile_reason,
        "project_types": active_pt,
        "project_types_meta": pt_info,
        "material": resolved_material,
        "journeys": intent_journeys,
        "intent_context": intent_ctx,
        "signals": {
            "has_code_change": has_code_change,
            "is_react": is_react,
            "has_ui_change": has_ui_change,
            "has_complex_ui_flow": has_complex_ui_flow,
            "has_journey_surface": has_journey_surface,
            "has_arch_or_data_change": has_arch_or_data,
            "has_security_surface": has_security_surface,
            "has_dx_surface": any_pat("dx", prod_only=False) or ("cli_sdk_tool" in active_pt),
            "has_ai_or_automation": any_pat("ai_automation", prod_only=True) or ("ai_agent" in active_pt) or ("data_automation" in active_pt),
            "is_web_ui": "web_ui" in active_pt,
            "is_desktop_app": "desktop_app" in active_pt,
            "is_mobile_app": "mobile_app" in active_pt,
            "is_data_automation": "data_automation" in active_pt,
            "is_backend_api": "backend_api" in active_pt,
            "is_ai_agent": "ai_agent" in active_pt,
            "is_cli_sdk_tool": "cli_sdk_tool" in active_pt,
            "is_browser_extension": "browser_extension" in active_pt,
            "is_infra_devops": "infra_devops" in active_pt,
            "has_release_scope": has_release_scope,
            "is_team_delivery": mode in ("delivery", "release") or bool(intent_card),
            "high_level": effective_level in ("L2", "L3"),
        },
        "repo_context": {
            "is_react_repo": is_react_repo,
            "react_packages": react_packages,
            "governance_docs": governance_docs,
            "private_assets_sources": private_assets_sources,
            "design_principle_docs": design_principle_docs,
            "verification_kits": discover_verification_kits(target),
            "bombadil_cli_on_path": shutil.which("bombadil"),
        },
        "file_buckets": {
            "code_files": [f for f in changed if Path(f).suffix.lower() in CODE_EXTENSIONS],
            "react_files": [f for f in changed if Path(f).suffix.lower() in {".tsx", ".jsx", ".ts", ".js"}],
            "ui_files": [f for f in changed if Path(f).suffix.lower() in UI_EXTENSIONS or any(t in strip_monorepo_prefix(f).lower() for t in ("components/", "pages/", "views/", "ui/", "design.md"))],
            "security_files": [f for f in prod_files if any(p in strip_monorepo_prefix(f).lower() for p in sp.get("security", []))],
            "arch_dx_ai_files": [f for f in prod_files if any(p in strip_monorepo_prefix(f).lower() for p in sp.get("arch_data", []) + sp.get("dx", []) + sp.get("ai_automation", []))],
            "security_arch_files": [f for f in prod_files if any(p in strip_monorepo_prefix(f).lower() for p in sp.get("security", []) + sp.get("arch_data", []) + sp.get("dx", []) + sp.get("ai_automation", []))],
            "release_files": [f for f in changed if any(p in f.lower() for p in sp.get("release", []))],
        },
    }


def resolve_lane_rules(
    lane_cfg: dict[str, Any],
    signals: dict[str, Any],
    lane_required: bool,
    disabled_rules: dict[str, str],
    profile_allow_rules: set[str] | None = None,
    profile_name: str = "standard",
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    active: list[dict[str, Any]] = []
    auto_na: list[dict[str, Any]] = []
    for rule in lane_cfg.get("rules", []):
        rid = rule["id"]
        if rid in disabled_rules:
            auto_na.append({**rule, "auto_na_reason": f"配置禁用: {disabled_rules[rid]}"})
            continue
        if not lane_required:
            auto_na.append({**rule, "auto_na_reason": lane_cfg.get("na_reason_default", "模块未触发")})
            continue
        if profile_allow_rules is not None and rule.get("source", "base") == "base" and rid not in profile_allow_rules:
            auto_na.append({**rule, "auto_na_reason": f"{profile_name} 轻量档位跳过（高信号核心规则已覆盖）"})
            continue
        r_signals = rule.get("trigger_signals")
        if not r_signals or any(signals.get(sig) is True for sig in r_signals):
            active.append(rule)
        else:
            auto_na.append({**rule, "auto_na_reason": rule.get("na_reason_default") or "未命中触发信号"})
    return active, auto_na


def build_plan(
    effective_cfg: dict[str, Any],
    mode: str,
    signals: dict[str, Any],
    changed_files: list[str],
    profile: str = "standard",
) -> dict[str, Any]:
    """Declaratively build the execution plan from effective_cfg (zero hardcoded lane names)."""
    lower_files = [f.lower() for f in changed_files]
    disabled_lanes = effective_cfg.get("disabled_lanes", {})
    disabled_rules = effective_cfg.get("disabled_rules", {})
    forced_lanes = set(effective_cfg.get("force_require_lanes", []))
    prof_cfg = (effective_cfg.get("profiles") or {}).get(profile) or {}
    raw_allow = prof_cfg.get("allow_rules")
    profile_allow_rules = set(raw_allow) if isinstance(raw_allow, list) and raw_allow else None

    lane_copy_keys = (
        "id", "phase", "title", "dimension_question", "owner_skill", "gate_steps", "review_roles",
        "depends_on", "can_parallel", "allow_na", "never_waived", "validator", "validators",
        "file_bucket", "recheck_policy", "trigger_path_patterns", "source",
    )
    lanes_plan: list[dict[str, Any]] = []
    for lane in effective_cfg["lanes"]:
        lid = lane["id"]
        if lid in disabled_lanes:
            _, auto_na_rules = resolve_lane_rules(lane, signals, False, disabled_rules)
            lanes_plan.append({
                **{k: lane.get(k) for k in lane_copy_keys},
                "required": False,
                "initial_status": "CONFIG_DISABLED",
                "trigger_reasons": [],
                "auto_na_reason": f"配置禁用: {disabled_lanes[lid]}",
                "active_rules": [],
                "auto_na_rules": auto_na_rules,
            })
            continue

        matched_reasons: list[str] = []
        excluded = mode in set(lane.get("exclude_in_modes", []))
        if not excluded:
            if lane.get("always_required") or lid in forced_lanes:
                matched_reasons.append("forced/always_required")
            if mode in set(lane.get("required_in_modes", [])):
                if not lane.get("requires_code_change") or signals.get("has_code_change"):
                    matched_reasons.append(f"mode={mode}")
            for sig in lane.get("trigger_signals", []):
                if signals.get(sig) is True:
                    matched_reasons.append(f"signal:{sig}")
            for pat in lane.get("trigger_path_patterns", []) or []:
                if any(pat in lf for lf in lower_files):
                    matched_reasons.append(f"path:{pat}")

        is_required = bool(matched_reasons)
        active_rules, auto_na_rules = resolve_lane_rules(
            lane, signals, is_required, disabled_rules,
            profile_allow_rules=profile_allow_rules, profile_name=profile,
        )
        if is_required and not active_rules:
            is_required = False

        lanes_plan.append({
            **{k: lane.get(k) for k in lane_copy_keys},
            "required": is_required,
            "initial_status": "PENDING" if is_required else "AUTO_NA",
            "trigger_reasons": matched_reasons,
            "auto_na_reason": "" if is_required else lane.get("na_reason_default", "未命中触发条件"),
            "active_rules": active_rules,
            "auto_na_rules": auto_na_rules,
        })

    return {"phases": effective_cfg["phases"], "lanes": lanes_plan}


def extract_markdown_sections(path: Path, headings: list[str]) -> str:
    if not path.exists():
        return f"_(reference missing: {path})_"
    text = path.read_text(encoding="utf-8")
    if not headings:
        return text.strip()
    lines = text.splitlines()
    selected: list[str] = []
    for target_heading in headings:
        capturing = False
        capture_level = 0
        chunk: list[str] = []
        for line in lines:
            m = re.match(r"^(#{1,6})\s+(.+?)\s*$", line)
            if m:
                lvl = len(m.group(1))
                title = m.group(2).strip()
                if capturing and lvl <= capture_level:
                    break
                if not capturing and (title == target_heading or target_heading in title):
                    capturing = True
                    capture_level = lvl
                    chunk.append(line)
                    continue
            if capturing:
                chunk.append(line)
        if chunk:
            selected.append("\n".join(chunk).strip())
    return "\n\n".join(selected) if selected else text[:2500].strip()


def round_dir(run_dir: Path, round_num: int) -> Path:
    return run_dir / "rounds" / f"r{round_num}"


def lane_result_path(run_dir: Path, round_num: int, lane_id: str) -> Path:
    return round_dir(run_dir, round_num) / "lanes" / f"{lane_id}.json"


def lane_prompt_path(run_dir: Path, round_num: int, lane_id: str) -> Path:
    return round_dir(run_dir, round_num) / "prompts" / f"{lane_id}.md"


def lane_blind_prompt_path(run_dir: Path, round_num: int, lane_id: str) -> Path:
    return round_dir(run_dir, round_num) / "prompts" / f"{lane_id}.blind.md"


def lane_prompt_meta_path(run_dir: Path, round_num: int, lane_id: str) -> Path:
    return round_dir(run_dir, round_num) / "prompts" / f"{lane_id}.meta.json"


def lane_started_path(run_dir: Path, round_num: int, lane_id: str) -> Path:
    return round_dir(run_dir, round_num) / "prompts" / f"{lane_id}.started.json"


def load_run_state(run_dir: Path) -> tuple[dict[str, Any], dict[str, Any], dict[str, Any], dict[str, dict[str, Any]]]:
    manifest_path = run_dir / "manifest.json"
    if not manifest_path.exists():
        raise FileNotFoundError(f"not a review run directory (missing manifest.json): {run_dir}")
    manifest = read_json(manifest_path)
    cfg_path = run_dir / "effective_config.json"
    effective_cfg = read_json(cfg_path) if cfg_path.exists() else load_base_config()
    rnum = int(manifest["current_round"])
    plan = read_json(round_dir(run_dir, rnum) / "plan.json")
    results: dict[str, dict[str, Any]] = {}
    lanes_dir = round_dir(run_dir, rnum) / "lanes"
    if lanes_dir.exists():
        for path in sorted(lanes_dir.glob("*.json")):
            data = read_json(path)
            results[data["lane_id"]] = data
    return manifest, effective_cfg, plan, results


def current_repo_fingerprint(manifest: dict[str, Any]) -> str:
    if not manifest.get("is_git_repo"):
        return str(manifest.get("workspace_fingerprint"))
    git_root = Path(manifest["git_root"])
    if not git_root.exists():
        return str(manifest.get("workspace_fingerprint"))
    head_proc = run_git(git_root, ["rev-parse", "--short=12", "HEAD"])
    head_sha = head_proc.stdout.strip() if head_proc.returncode == 0 else "UNCOMMITTED"
    return compute_workspace_fingerprint(
        git_root, head_sha,
        exclude_dirs=state_dir_exclusions(git_root, manifest.get("state_dir")),
        version=int(manifest.get("fingerprint_version") or 1),
    )


def lane_is_settled(state: str) -> bool:
    return state in ("PASS", "FAIL", "BLOCKED", "N/A", "AUTO_NA", "CONFIG_DISABLED")


def lane_effective_state(run_dir: Path, round_num: int, lane_plan: dict[str, Any], results: dict[str, dict[str, Any]]) -> str:
    lid = lane_plan["id"]
    if not lane_plan["required"]:
        return str(lane_plan.get("initial_status") or "AUTO_NA")
    if lid in results:
        return str(results[lid]["status"])
    if lane_started_path(run_dir, round_num, lid).exists():
        return "RUNNING"
    return "PROMPT_ISSUED" if lane_prompt_meta_path(run_dir, round_num, lid).exists() else "PENDING"


def compute_progress(run_dir: Path, manifest: dict[str, Any], plan: dict[str, Any], results: dict[str, dict[str, Any]]) -> dict[str, Any]:
    rnum = int(manifest["current_round"])
    live_fp = current_repo_fingerprint(manifest)
    expected_fp = manifest.get("workspace_fingerprint")
    stale_workspace = live_fp != expected_fp

    states = {lp["id"]: lane_effective_state(run_dir, rnum, lp, results) for lp in plan["lanes"]}
    phases_summary: list[dict[str, Any]] = []
    active_phase: dict[str, Any] | None = None
    ready_lanes: list[dict[str, Any]] = []

    for phase in sorted(plan["phases"], key=lambda p: p["order"]):
        p_lanes = [lp for lp in plan["lanes"] if lp["phase"] == phase["id"]]
        req_lanes = [lp for lp in p_lanes if lp["required"]]
        done_lanes = [lp for lp in req_lanes if lane_is_settled(states[lp["id"]])]
        p_complete = len(done_lanes) == len(req_lanes)
        phases_summary.append({
            "id": phase["id"],
            "order": phase["order"],
            "title": phase["title"],
            "allow_parallel": phase["allow_parallel"],
            "complete": p_complete,
            "required_count": len(req_lanes),
            "completed_count": len(done_lanes),
            "lanes": [
                {
                    "id": lp["id"],
                    "title": lp["title"],
                    "source": lp.get("source", "base"),
                    "required": lp["required"],
                    "status": states[lp["id"]],
                    "active_rules_count": len(lp.get("active_rules", [])),
                    "checked_rules_count": len(results.get(lp["id"], {}).get("checks", [])),
                    "can_parallel": lp["can_parallel"],
                    "depends_on": lp["depends_on"],
                    "blocking_findings": sum(
                        1 for f in results.get(lp["id"], {}).get("findings", [])
                        if f.get("severity") in BLOCKING_SEVERITIES
                    ),
                }
                for lp in p_lanes
            ],
        })
        if active_phase is None and not p_complete:
            active_phase = phase
            for lp in req_lanes:
                if not lane_is_settled(states[lp["id"]]) and all(lane_is_settled(states.get(d, "AUTO_NA")) for d in lp["depends_on"]):
                    ready_lanes.append(lp)

    total_required = sum(1 for lp in plan["lanes"] if lp["required"])
    total_completed = sum(1 for lp in plan["lanes"] if lp["required"] and lane_is_settled(states[lp["id"]]))
    total_active_rules = sum(len(lp.get("active_rules", [])) for lp in plan["lanes"] if lp["required"])
    total_checked_rules = sum(len(results[lp["id"]].get("checks", [])) for lp in plan["lanes"] if lp["required"] and lp["id"] in results)
    has_blocking = any(
        res.get("status") == "FAIL" or any(f.get("severity") in BLOCKING_SEVERITIES for f in res.get("findings", []))
        for res in results.values()
    )

    return {
        "run_id": manifest["run_id"],
        "round": rnum,
        "mode": manifest["mode"],
        "profile": manifest.get("profile", "standard"),
        "profile_reason": manifest.get("profile_reason", ""),
        "dispatch_mode": manifest.get("dispatch_mode", "bundle"),
        "project_types": manifest.get("project_types", []),
        "project_types_meta": manifest.get("project_types_meta", {}),
        "fast_fail_advisories": manifest.get("fast_fail_advisories", []),
        "level": manifest["level"],
        "head_sha": manifest["head_sha"],
        "workspace_fingerprint": expected_fp,
        "live_fingerprint": live_fp,
        "stale_workspace": stale_workspace,
        "total_required": total_required,
        "total_completed": total_completed,
        "total_active_rules": total_active_rules,
        "total_checked_rules": total_checked_rules,
        "all_complete": total_completed == total_required,
        "has_blocking_findings": has_blocking,
        "active_phase": active_phase,
        "ready_lanes": ready_lanes,
        "phases": phases_summary,
        "states": states,
    }


def render_progress_board(progress: dict[str, Any]) -> str:
    """Compact human-readable live status board showing which steps are done/running/pending."""
    badge = {
        "PASS": "✓ PASS   ",
        "FAIL": "✗ FAIL   ",
        "BLOCKED": "! BLOCKED",
        "N/A": "- N/A    ",
        "RUNNING": "→ RUNNING",
        "PROMPT_ISSUED": "→ READY  ",
        "PENDING": "· PENDING",
        "AUTO_NA": "- AUTO_NA",
        "CONFIG_DISABLED": "- OFF    ",
    }
    lines = [
        f"[R{progress['round']}] Review 进度: {progress['total_completed']}/{progress['total_required']} 模块 · "
        f"{progress['total_checked_rules']}/{progress['total_active_rules']} 规则 "
        f"({progress['mode']}/{progress['level']} @ {progress['head_sha']})"
    ]
    if progress["stale_workspace"]:
        lines.append("  ! WARNING: 工作区代码已变动，旧轮次锁定，请先运行 recheck。")
    for ph in progress["phases"]:
        p_mark = "✓ DONE  " if ph["complete"] else "→ ACTIVE"
        lines.append(f"  [{p_mark}] {ph['title']} ({ph['completed_count']}/{ph['required_count']})")
        for lp in ph["lanes"]:
            st = badge.get(lp["status"], lp["status"])
            rinfo = f" ({lp['checked_rules_count']}/{lp['active_rules_count']})" if lp["required"] else ""
            blk = f" [blocking={lp['blocking_findings']}]" if lp["blocking_findings"] else ""
            src = f" <{lp['source']}>" if lp.get("source") and lp["source"] != "base" else ""
            lines.append(f"      [{st}] {lp['id']:24s}{rinfo}{blk}{src}")
    return "\n".join(lines)


def make_prompt_token(run_id: str, round_num: int, lane_id: str, fp: str) -> str:
    return hashlib.sha256(f"{run_id}|r{round_num}|{lane_id}|{fp}".encode("utf-8")).hexdigest()[:12]


def ui_audit_instructions(run_dir: Path, round_num: int, experience_record: str = "") -> list[str]:
    skill = EE_ROOT / "skills" / "engineering-ui-ux-audit" / "SKILL.md"
    artifacts = round_dir(run_dir, round_num) / "artifacts" / "ui-ux"
    return [
        f"- **必读 Skill**：读取并执行 `{skill}` 的三层评审（O1–O8 正向目标 / 硬门禁 / 方案比较），按本次范围逐条给出 R01–R13 的结论与证据。",
        "- 按 Understand → Observe → Evaluate → Explore → Compare → Decide 执行：先写设计简报并独立推导 PSPS 与预期旅程，再完成适用的无源码盲测和 Bombadil，复用证据进行状态探索和设计核验。局部变更按影响范围裁剪，缺证据标未验证。",
        "- **门禁与质量分开**：只有事实 / 安全 / 功能 / 语义红线和适用范围内的已批准项目契约可判 `FAIL`；设计原则问题标 `finding_kind: quality`，启发式偏好不单独判错。在 `meta.ui_ux_review.strengths` 列出现状中应保留的正确设计。",
        "- **重大改动先比较再决定**：信息架构、核心组件范式、用户旅程或主工作区结构的改动标 `change_scope: major`，先写设计问题，再在 `meta.ui_ux_review.evaluation.decisions[]` 提交现状（`as_is`）、原范式改良（`refine`）与替代范式（`alternative`）候选，事先声明 O1–O8 权重，逐项 1–5 分并附证据；写明 `preserved`、`gains`、`regressions`、`cost_risk`、`recheck`，核心维度退化设 `escalate: true`。不提交综合分。",
        "- 在 `meta.ui_ux_review` 提交范围、状态图、实际与预期旅程、对标和 R01–R13 覆盖，每项引用稳定的状态、证据或发现 ID。同步在 `RV-UI-03` 记录设计审查结论。核心体验缺证据时标 `BLOCKED`。",
        *([f"- 需求卡已明确关联体验决策记录：`{experience_record}`。无引导走查完成后读取；核对是否有当前轮方案和实现记录，不得改称未提供来放行。"] if experience_record else []),
        "- **十项可用性与过程记录（所有档）**：按 ui-ux-heuristics.md 逐项提交 H01–H10（PASS/ISSUE/N/A/UNVERIFIED），每项写业务现象及证据或理由，ISSUE 关联已有 finding_id，未验证写补证方法。不要用 70 条全通过预设填充十项。无引导走查完成后再查既有体验决策记录；在 process_record 说明实际读取的路径、阶段和影响或未提供原因。不补造历史，不把记录缺失当作产品红线。",
        "- **AS-IS / TO-BE**：为每个设计发现填写 `finding_id`、`finding_kind`、`change_scope`，用已有 `RV-UI-*` 或 `UX-*` 作为 `rule_id`，在 `design_rules` 保留全部关联的 R01–R13 编号。写明 `as_is`、`to_be`（重大改动引用决策 ID）、`verification`、严重度依据及影响，优化示意标注未实施、未验证。",
        f"- 状态截图及现状/优化 PNG 放入 `{artifacts}`。以相对 run 目录的路径填写 `meta.ui_ux_review.screenshots`（状态 ID → PNG）及 findings 的 `as_is_image` / `to_be_image`。无法渲染时保留带限制说明的文本线框或流程对照。",
    ]


def _lane_meta_example(
    lane_cfg: dict[str, Any],
    active_rule_ids: set[str],
    material: str,
    *,
    compact: bool = True,
    require_ux_matrix: bool = True,
) -> dict[str, Any]:
    vals = lane_validators(lane_cfg)
    lid = lane_cfg["id"]
    out: dict[str, Any] = {}
    if "bombadil" in vals and any(r.startswith("RV-BOMB-") for r in active_rule_ids):
        out.update({
            "applicability": "applicable | not_applicable",
            "execution_state": "completed_no_violation | violation_found | incomplete | not_applicable",
            "command": "实际运行的 bombadil 命令",
            "budget": "1m",
            "output_path": "./output/bombadil/review-001",
            "exit_code": 0,
        })
    if "react_doctor" in vals and any(r.startswith("RV-REACT-") for r in active_rule_ids):
        out.update({
            "scope": "changed | full | design",
            "no_telemetry": True,
            "no_supply_chain": True,
            "report_path": "path/to/react-doctor.json",
            "new_issues_count": 0,
            "preexisting_debt_count": 0,
            "skipped_files": [],
        })
    if "ui_ux_audit" in vals and any(r.startswith("RV-UI-") for r in active_rule_ids):
        out.update({
            "material_type": material if material in ("runnable", "prototype", "screenshot", "video") else "runnable",
            "unfamiliar_language_check": "PASS | FAIL | N/A | UNVERIFIED",
            "unfamiliar_language_evidence": "原版/陌生语言版及观察者熟悉度说明",
            "company_cases_loaded": False,
            "ui_ux_review": {
                "scope": "角色、入口、版本、视口、材料与交付建议",
                "state_graph": "状态 ID | 作用域 | 截图 ID | 动作 → 下一状态 | 覆盖边界；逐状态主任务、视觉权重、LV 层级及布局契约",
                "journeys": "旅程 ID | PSPS | 预期路径 | 实际状态序列 | 差距 | 成功条件",
                "benchmarks": "对标来源、实际观察、可迁移机制与边界",
                "strengths": "现状中正确表达业务、必须保留的设计",
                "coverage": {"R01": {"status": "PASS | FAIL | N/A | UNVERIFIED", "note": "证据、发现或理由；同样补齐 R02–R13"}},
                "heuristics": {
                    "H01": {"status": "PASS | ISSUE | N/A | UNVERIFIED", "note": "具体用户现象/适用边界",
                            "evidence": "PASS/ISSUE 实际证据", "finding_ids": ["ISSUE 关联已提交 Finding ID"],
                            "recheck": "UNVERIFIED 补证办法"},
                },
                "process_record": {"source": "existing | review_only | missing | local_change",
                                   "path": "existing 时填真实目标内记录路径",
                                   "note": "已读取阶段、方案与实际差异或为何无前置记录"},
                "screenshots": {},
                "evaluation": {"decisions": [{
                    "decision_id": "D01",
                    "question": "仅 change_scope=major 时必填：设计问题（不是修法）",
                    "finding_ids": ["F01"],
                    "weights": {"O1": 3, "O3": 3, "O5": 2},
                    "candidates": [
                        {"candidate_id": "C0", "kind": "as_is", "label": "现状", "strengths": [], "gate_violations": [],
                         "scores": {"O1": {"score": 4, "evidence": "状态/截图/旅程证据"}}},
                        {"candidate_id": "C1", "kind": "refine | alternative", "label": "候选", "gate_violations": [], "scores": {}},
                    ],
                    "chosen": "C1",
                    "preserved": ["从现状保留的正确设计"],
                    "gains": "按维度写增益与证据",
                    "regressions": [{"dimension": "O5", "justification": "取舍理由"}],
                    "cost_risk": "实现、迁移、再学习成本与未验证假设",
                    "escalate": False,
                    "recheck": "可观察的复验条件",
                }]},
            },
        })
        if require_ux_matrix:
            if compact:
                out["ux_coverage_preset"] = "all_pass"
            else:
                out["ux_coverage"] = {
                    prefix: {"passed": total, "failed": 0, "na": 0, "unverified": 0, "failed_ids": [], "unverified_ids": []}
                    for prefix, _, total in UX_GROUPS
                }
    if "journey_walkthrough" in vals and "RV-UI-05" in active_rule_ids:
        out["journey_walkthrough"] = {
            "blind_mode": True,
            "actor": "目标用户角色与背景",
            "goal": "用户要完成的真实目标",
            "actual_steps": ["1. 打开入口页...", "2. 找到主操作..."],
            "observations": {
                key: {"status": "PASS | FAIL | FRICTION | UNVERIFIED | N/A", "note": label}
                for key, label in WALKTHROUGH_OBSERVATION_KEYS
            },
            "friction_points": [],
        }
    if lid in ("business_acceptance", "business_functional"):
        out["acceptance"] = [{"id": "AC1", "expected": "预期结果", "actual": "实测结果", "evidence": ["test://..."], "status": "PASS"}]
    if "journey_review" in vals and "RV-BIZ-05" in active_rule_ids:
        out["journey_review"] = {
            "journeys": [{
                "id": "primary-journey",
                "actor": "目标用户角色",
                "goal": "用户想完成的核心目标",
                "expected_stages": ["阶段 1（不含页面/按钮名）", "阶段 2", "阶段 3"],
                "actual_steps": ["实际步骤 1", "实际步骤 2"],
                "gap_summary": "预期旅程与实际路径的对比结论",
                "anti_patterns_checked": {ap_id: "CLEAR | FOUND | N/A" for ap_id, _ in PRODUCT_ANTI_PATTERNS},
                "verdict": "ALIGNED | FRICTION | NEEDS_REDESIGN | UNVERIFIED",
            }]
        }
    if lid == "release_readiness":
        out.update({"rollout": "放量计划", "rollback": "已验证回滚步骤", "monitoring": "业务与技术指标", "business_readiness": "知会对象与兜底"})
    return out


def stitch_blind_walkthrough_prompt(
    run_dir: Path,
    manifest: dict[str, Any],
    lane_id: str,
    token: str,
) -> str:
    """Physically code-free prompt for Blind User Walkthrough (anti-anchoring).

    Deliberately excludes git diff, changed files, source code paths, component names,
    and internal module architecture so the reviewer experiences the product like a real user.
    """
    rnum = int(manifest["current_round"])
    journeys = manifest.get("journeys") or []
    intent_ctx = manifest.get("intent_context") or {}
    lines: list[str] = [
        f"# Blind User Walkthrough Prompt（无源码盲测）— `{lane_id}`",
        "",
        "## 1. 严格防锚定声明（必读）",
        f"- **Run ID**: `{manifest['run_id']}` (Round `{rnum}`) | **Prompt Token**: `{token}`",
        f"- **审查材料**: `{manifest['material']}`" + (f" | **产品入口 URL**: `{manifest['target_url']}`" if manifest.get("target_url") else ""),
        "- **物理隔离红线**：本阶段你是一名**真实的目标用户**。完成走查记录前，**严禁阅读 git diff、源码文件、组件目录、路由表或任何内部模块说明**。",
        "- **不要脑补成功**：找不到入口、需要猜内部模块、等待被阻塞、返回丢上下文，都要如实记为 `FRICTION` 或 `FAIL`；仅截图无法实操的项标 `UNVERIFIED`。",
        "- **证据边界**：你的观察属于自动化认知筛查代理信号，不冒充真实用户可用性测试。",
        "",
        "## 2. 你的角色与要完成的真实任务",
    ]
    if journeys:
        for idx, j in enumerate(journeys, 1):
            lines.append(f"### 任务 {idx}: `{j.get('id', f'journey-{idx}')}`")
            lines.append(f"- **你的身份（Actor）**: {j.get('actor', '目标用户')}")
            lines.append(f"- **触发场景（Trigger）**: {j.get('trigger', '真实业务触发场景')}")
            lines.append(f"- **你想达成的目标（Goal）**: {j.get('goal', '')}")
            constraints = j.get("experience_constraints") or []
            if constraints:
                lines.append("- **体验底线约束**:")
                for c in constraints:
                    lines.append(f"  - {c}")
            lines.append("")
    else:
        scenario = intent_ctx.get("user_and_scenario") or "请先基于产品公开定位明确目标用户身份与真实使用场景（不看代码）。"
        goal = intent_ctx.get("goal") or "请先明确本次面向用户的核心任务目标，再从正常入口尝试独立完成。"
        lines.append(f"- **用户与场景**: {scenario}")
        lines.append(f"- **核心目标**: {goal}")
        lines.append("")

    lines.extend([
        "## 3. 逐项必须记录的 7 项盲测观察点",
        "打开产品前，先按角色、场景、痛点和目标记录自己预期的任务路径与成功条件。使用任务语言，保持对页面、按钮和实现未知。",
        "实际走查后，必须逐一回答以下 7 项（每项给 `PASS` / `FRICTION` / `FAIL` / `UNVERIFIED` / `N/A` 与一手现象笔记）：",
    ])
    for idx, (key, label) in enumerate(WALKTHROUGH_OBSERVATION_KEYS, 1):
        lines.append(f"{idx}. **`{key}`** — {label}")

    lines.extend([
        "",
        "## 4. 盲测产出契约",
        "完成无引导走查并锁定真实步骤 `actual_steps[]`、7 项 `observations` 与 `friction_points[]` 后，再把该结果并入 `ui_ux_experience` 的 `meta.journey_walkthrough` 一同提交（随后才允许阅读主 Prompt 中的源码/Bombadil/70 条细项审计）。",
        "",
        "```json",
        json.dumps({
            "blind_mode": True,
            "actor": journeys[0].get("actor", "目标用户") if journeys else "目标用户",
            "goal": journeys[0].get("goal", "完成核心任务") if journeys else (intent_ctx.get("goal") or "完成核心任务"),
            "expected_journey": "打开产品前记录的预期路径与成功条件",
            "actual_steps": ["1. 打开正常入口，观察首屏...", "2. ..."],
            "observations": {
                key: {"status": "PASS | FRICTION | FAIL | UNVERIFIED | N/A", "note": "一手观察现象"}
                for key, _ in WALKTHROUGH_OBSERVATION_KEYS
            },
            "friction_points": ["若存在卡点/迷路/丢上下文，逐条列出"],
        }, ensure_ascii=False, indent=2),
        "```",
    ])
    return "\n".join(lines) + "\n"


def _format_project_type_lines(manifest: dict[str, Any], effective_cfg: dict[str, Any]) -> list[str]:
    pt_ids = manifest.get("project_types") or []
    if not pt_ids:
        return []
    pt_cfg = effective_cfg.get("project_types") or {}
    labels = [f"`{pid}` ({(pt_cfg.get(pid) or {}).get('title', pid)})" for pid in pt_ids]
    out = [f"- **项目类型与技术栈**: {', '.join(labels)}"]
    for pid in pt_ids:
        info = pt_cfg.get(pid) or {}
        pts = info.get("focus_points") or []
        if pts:
            out.append(f"  - `{pid}` 专项重点: {'；'.join(pts)}")
    return out


def stitch_lane_prompt(
    run_dir: Path,
    manifest: dict[str, Any],
    effective_cfg: dict[str, Any],
    plan: dict[str, Any],
    results: dict[str, dict[str, Any]],
    lane_id: str,
) -> tuple[str, str]:
    lane_cfg = next(item for item in effective_cfg["lanes"] if item["id"] == lane_id)
    lane_plan = next(item for item in plan["lanes"] if item["id"] == lane_id)
    active_rules = lane_plan.get("active_rules", [])
    auto_na_rules = lane_plan.get("auto_na_rules", [])

    rnum = int(manifest["current_round"])
    token = make_prompt_token(manifest["run_id"], rnum, lane_id, manifest["workspace_fingerprint"])
    runner_path = str((EE_ROOT / "scripts" / "review_runner.py").resolve())

    buckets = manifest["file_buckets"]
    changed_files = manifest["changed_files"]
    bucket_name = lane_cfg.get("file_bucket")
    if bucket_name and buckets.get(bucket_name):
        scoped_files = buckets[bucket_name]
    elif lane_cfg.get("trigger_path_patterns"):
        pats = lane_cfg["trigger_path_patterns"]
        matched = [f for f in changed_files if any(p in f.lower() for p in pats)]
        scoped_files = matched or changed_files
    else:
        scoped_files = changed_files

    lines: list[str] = [
        f"# Review Lane Prompt: `{lane_id}` — {lane_cfg['title']}",
        "",
        "## 1. 任务与独立审查声明",
        f"- **Run ID**: `{manifest['run_id']}` (Round `{rnum}`) | **Prompt Token**: `{token}`",
        f"- **Lane ID**: `{lane_id}` | **来源**: `{lane_cfg.get('source', 'base')}` | **本模块必检规则数**: `{len(active_rules)}` 条",
        f"- **Target**: `{manifest['target']}` | **Mode**: `{manifest['mode']}` | **Profile**: `{manifest.get('profile', 'standard')}` | **Level**: `{manifest['level']}`",
        f"- **Base / Commit**: `{manifest.get('base_ref', 'N/A')}` -> `{manifest['head_sha']}` (Fingerprint: `{manifest['workspace_fingerprint']}`)",
        f"- **Material**: `{manifest['material']}`" + (f" | **Target URL**: `{manifest['target_url']}`" if manifest.get("target_url") else ""),
        "- **独立性纪律**：你是本模块的**独立只读审查者**。不改目标仓库代码；不信“CI 绿/开发说测过”；必须对下方每一条编号规则逐一给出结论与证据。",
    ]
    if manifest.get("fast_fail_advisories"):
        lines.append("- **Stage 0 快返告警**: " + " | ".join(manifest["fast_fail_advisories"]))
    lines.extend(_format_project_type_lines(manifest, effective_cfg))
    lines.extend([
        "",
        "## 2. 本轮范围与前置线索",
    ])
    if manifest.get("intent_card"):
        lines.append(f"- **关联需求卡/Spec**: `{manifest['intent_card']}`")
    if "journey_review" in lane_validators(lane_cfg) and manifest.get("journeys"):
        lines.append(f"- **需求卡声明的预期旅程（Journey Contract，共 {len(manifest['journeys'])} 条，与界面实现解耦）**:")
        for j in manifest["journeys"]:
            stages = " → ".join(str(s) for s in (j.get("stages") or []))
            lines.append(f"  - `{j.get('id', 'journey')}` ({j.get('actor', '')}): 目标={j.get('goal', '')} | 预期阶段: {stages}")
    repo_ctx = manifest["repo_context"]
    if repo_ctx.get("governance_docs"):
        lines.append(f"- **项目治理文档**: {', '.join(f'`{d}`' for d in repo_ctx['governance_docs'])}")
    vals = lane_validators(lane_cfg)
    active_rule_ids = {r["id"] for r in active_rules}
    if "ui_ux_audit" in vals:
        lines.extend(ui_audit_instructions(run_dir, rnum, (manifest.get("intent_context") or {}).get("experience_record", "")))
    if repo_ctx.get("private_assets_sources"):
        lines.append(f"- **私有案例/检查配置**: {', '.join(f'`{p}`' for p in repo_ctx['private_assets_sources'])}")
    elif "ui_ux_audit" in vals:
        lines.append("- **私有案例库**: 未检测到 `.evolution/` 或 `EE_PRIVATE_ASSETS`，请在结论注明“没有加载公司案例”。")
    design_docs = repo_ctx.get("design_principle_docs") or []
    if design_docs and ("ui_ux_audit" in vals or ("journey_review" in vals and "RV-BIZ-05" in active_rule_ids)):
        lines.append(
            "- **自动加载的 UI 设计理念 / 审美基准**: "
            + ", ".join(f"`{d['name']}` ({d['layer']})" for d in design_docs)
            + "（全文已自动注入下方第 6 节；评审时须对照核验并设 `meta.company_cases_loaded = true`）"
        )
    vkits = repo_ctx.get("verification_kits") or []
    if vkits and ("ui_ux_audit" in vals or lane_id in ("engineering_baseline", "baseline_gate")):
        lines.append("- **项目级 Verification Kit（优先用于 Launch / Doctor / Drive / Evidence / Cleanup）**:")
        for k in vkits:
            feats = ", ".join(k.get("features") or []) or "无 feature map"
            state_tag = k.get("state", "draft")
            warn = "（⚠ 仍为 draft/invalid，未实跑前不得冒充已验证工具）" if state_tag != "verified" else "（已实跑验证）"
            lines.append(f"  - `{k['name']}` [{state_tag}]{warn} → `{k['path']}`（features: {feats}）")

    ds = manifest.get("diff_stats", {})
    if ds:
        lines.append(f"- **Diff 规模**: {ds.get('files_changed', 0)} 个文件，+{ds.get('added', 0)} / -{ds.get('deleted', 0)} 行（{ds.get('size_tier', 'N/A')}）")
    if scoped_files:
        lines.append(f"- **重点文件（共 {len(scoped_files)} 个）**: " + ", ".join(f"`{f}`" for f in scoped_files[:25]) + (" ..." if len(scoped_files) > 25 else ""))
    else:
        lines.append("- **重点文件**: 无 git 代码 diff（按指定界面材料审查）。")

    pre_probes = manifest.get("pre_probes", {})
    if lane_id in ("engineering_baseline", "baseline_gate") and pre_probes:
        lines.append(f"- **预探针 `git diff --check`**: {'通过' if pre_probes.get('git_diff_check_ok') else '发现问题'}")
        for issue in pre_probes.get("git_diff_check_issues", [])[:5]:
            lines.append(f"  - `{issue}`")
        if manifest.get("dirty_files"):
            lines.append(f"- **未提交工作区条目**: {len(manifest['dirty_files'])} 条，核实无无关改动混入。")
    if lane_id in ("security_architecture", "security_compliance") and pre_probes:
        clues = pre_probes.get("secret_clues", [])
        lines.append(f"- **预探针密钥线索**: {len(clues)} 条" + ("" if not clues else " -> " + ", ".join(f"`{c['file']}`({c['kind']})" for c in clues)))
    if "bombadil" in vals and any(r.startswith("RV-BOMB-") for r in active_rule_ids):
        lines.append(f"- **交互复杂度初步信号**: `{manifest['signals'].get('has_complex_ui_flow')}` | **PATH 上 bombadil**: `{repo_ctx.get('bombadil_cli_on_path') or '未在 PATH 找到（须再核项目本地安装）'}`")
    if "react_doctor" in vals and any(r.startswith("RV-REACT-") for r in active_rule_ids):
        lines.append(f"- **React packages**: {', '.join(repo_ctx.get('react_packages', [])) or '由 .tsx/.jsx 识别'}")
        lines.append(f"- **建议命令**: `npx --yes react-doctor@latest . --yes --scope changed --base {manifest.get('base_ref', 'origin/main')} --no-telemetry --no-supply-chain --json --json-out {round_dir(run_dir, rnum) / 'artifacts' / 'react-doctor.json'}`")

    # Upstream artifact injection (declarative via upstream_notes)
    upstream_notes = lane_cfg.get("upstream_notes") or {}
    upstream_blocks: list[str] = []
    for dep_id in lane_cfg.get("depends_on", []):
        if dep_id in results:
            dep = results[dep_id]
            blk = [f"### 上游模块 `{dep_id}`（状态: `{dep['status']}`）", f"- 摘要: {dep.get('summary', '')}"]
            if dep.get("evidence"):
                blk.append(f"- 证据: {', '.join(dep['evidence'][:6])}")
            if dep.get("findings"):
                blk.append("- Findings:")
                for f in dep["findings"][:8]:
                    blk.append(f"  - [{f.get('severity')}][{f.get('rule_id', '-')}] `{f.get('location')}`: {f.get('problem')}")
            if dep.get("meta"):
                blk.append(f"- 元数据: `{json.dumps(dep['meta'], ensure_ascii=False)}`")
            if dep_id in upstream_notes:
                blk.append(f"- **交接指令**: {upstream_notes[dep_id]}")
            upstream_blocks.append("\n".join(blk))
    if upstream_blocks:
        lines.extend(["", "## 3. 上游阶段交接证据（自动注入）", *upstream_blocks])

    carryover_path = round_dir(run_dir, rnum) / "carryover_findings.json"
    if carryover_path.exists():
        carryover = read_json(carryover_path)
        prev_for_lane = [f for f in carryover.get("findings", []) if f.get("lane_id") == lane_id or lane_cfg.get("recheck_policy") == "always"]
        if prev_for_lane or carryover.get("fix_files"):
            lines.extend(["", f"## 复审指令（Round {rnum} 增量复验）"])
            if carryover.get("fix_files"):
                lines.append(f"- 修复改动文件: {', '.join(f'`{f}`' for f in carryover['fix_files'][:20])}")
            for pf in prev_for_lane:
                lines.append(f"- 必须实测复验 [{pf.get('severity')}][{pf.get('rule_id', '-')}] `{pf.get('location')}` — {pf.get('problem')}（原建议: {pf.get('fix')}）")

    full_prompts = bool(manifest.get("full_prompts"))
    profile_name = manifest.get("profile", "standard")
    profile_cfg = (effective_cfg.get("profiles") or {}).get(profile_name, {})
    require_ux_matrix = bool(profile_cfg.get("require_ux_coverage_matrix", True))
    inherited_pass = lane_plan.get("inherited_pass_checks") or []
    inherited_ids = {str(c.get("id", "")).strip() for c in inherited_pass if isinstance(c, dict)}
    rules_to_display = [r for r in active_rules if r["id"] not in inherited_ids] if inherited_ids else active_rules

    if inherited_ids:
        lines.extend([
            "",
            f"## 4. 本维度 Delta 复审规则（本次仅需复验 {len(rules_to_display)} 条，已自动继承上轮 PASS 共 {len(inherited_ids)} 条）",
            f"- **已继承上轮 PASS 规则（submit 时脚本自动补齐，无需重复编写）**: {', '.join(f'`{rid}`' for rid in sorted(inherited_ids))}",
            f"- **继承依据**：{(lane_plan.get('inheritance') or {}).get('basis', '未记录')}（验收结论来自 R{(lane_plan.get('inheritance') or {}).get('from_round', '?')} @ `{(lane_plan.get('inheritance') or {}).get('from_head_sha', '?')}`）。",
            "- 若本次修复触及了上述已继承规则，请将其显式加入 `checks[]` 以覆盖继承状态。",
        ])
        dropped = (lane_plan.get("inheritance") or {}).get("dropped") or []
        if dropped:
            lines.append("- **证据失效、必须重新验证的规则**：" + "；".join(f"`{d.get('id')}`（{d.get('reason')}）" for d in dropped))
    else:
        lines.extend(["", f"## 4. 本维度逐条必检规则（共 {len(active_rules)} 条，submit 时 checks[] 必须逐条交账）"])
    last_grp: str | None = None
    for idx, rule in enumerate(rules_to_display, 1):
        grp = rule.get("group")
        if grp and grp != last_grp:
            lines.append(f"### 子分组：{grp}")
            last_grp = grp
        na_tag = "可 N/A（须写理由）" if rule.get("allow_na", True) else "**不可 N/A**"
        src_tag = f" `[来源: {rule['source']}]`" if rule.get("source") and rule["source"] != "base" else ""
        lines.append(f"{idx}. **`{rule['id']}` {rule['title']}**（{na_tag}）{src_tag}")
        lines.append(f"   - 审查要点: {rule['check']}")
    if auto_na_rules:
        lines.append("")
        lines.append(f"以下 {len(auto_na_rules)} 条子规则未命中信号/档位或被配置关闭，已标为 `AUTO_NA`（无需在 checks[] 中提交）：")
        lines.append("- " + ", ".join(f"`{r['id']}`" for r in auto_na_rules))

    lines.extend(["", "## 5. 红线与禁止跳步规则"])
    for item in lane_cfg.get("anti_rationalizations", []) or ["无一手证据不得标 PASS；必须逐条核验全部激活规则。"]:
        lines.append(f"- {item}")

    if full_prompts:
        lines.extend(["", "## 6. 动态注入的规范依据（Full Mode）"])
        for ref_slice in lane_cfg.get("reference_slices", []):
            cond = ref_slice.get("only_when_signal")
            if cond and not manifest["signals"].get(cond):
                continue
            excerpt = extract_markdown_sections(REFERENCES_DIR / ref_slice["file"], ref_slice.get("sections", []))
            lines.extend([f"### 来源: `references/{ref_slice['file']}`", excerpt, ""])
    else:
        lines.extend([
            "",
            "## 6. 规范参考索引（Pointer-First：按需阅读，默认不内联冗长手册以节省上下文）",
        ])
        for ref_slice in lane_cfg.get("reference_slices", []):
            cond = ref_slice.get("only_when_signal")
            if cond and not manifest["signals"].get(cond):
                continue
            ref_abs = REFERENCES_DIR / ref_slice["file"]
            secs = ", ".join(ref_slice.get("sections", [])) or "全文"
            lines.append(f"- **`references/{ref_slice['file']}`**（章节: {secs}）→ `{ref_abs}`")
        lines.append("")

    for custom_ref in lane_cfg.get("reference_files", []) or []:
        ref_path = Path(custom_ref)
        if ref_path.is_file():
            excerpt = ref_path.read_text(encoding="utf-8").strip()
            limit = 4000 if full_prompts else 1500
            if len(excerpt) > limit:
                excerpt = excerpt[:limit].rstrip() + f"\n\n_(已截断前 {limit} 字符，完整版见 `{custom_ref}`)_"
        else:
            excerpt = f"_(custom reference not found: {custom_ref})_"
        lines.extend([f"### 自定义参考: `{custom_ref}`", excerpt, ""])
    already_injected = {str(Path(r).resolve()) for r in (lane_cfg.get("reference_files") or []) if Path(r).exists()}
    if design_docs and ("ui_ux_audit" in vals or ("journey_review" in vals and "RV-BIZ-05" in active_rule_ids)):
        for doc in design_docs[:6]:
            if doc["path"] in already_injected:
                continue
            dpath = Path(doc["path"])
            if not dpath.is_file():
                continue
            raw_txt = dpath.read_text(encoding="utf-8").strip()
            limit = 4000 if full_prompts else 1800
            if len(raw_txt) > limit:
                raw_txt = raw_txt[:limit].rstrip() + f"\n\n_(已截断前 {limit} 字符，完整版见 `{doc['path']}`)_"
            lines.extend([f"### 自动加载的设计理念 ({doc['layer']}): `{doc['name']}`", raw_txt, ""])
    if "ui_ux_audit" in vals:
        lines.append(f"- 完整 70 条界面规则目录: `{REFERENCES_DIR / 'ui-ux-rules.md'}`（精简索引: `{REFERENCES_DIR / 'ui-ux-rules-short.md'}`）。")
        lines.append("")

    sample_rule_id = (rules_to_display[0]["id"] if rules_to_display else (active_rules[0]["id"] if active_rules else "RV-BASE-01"))
    if full_prompts:
        checks_template = [{"id": r["id"], "status": "PASS", "note": f"{r['title']} 核查证据或说明"} for r in rules_to_display]
    else:
        checks_template = [{"id": sample_rule_id, "status": "PASS | FAIL | BLOCKED | N/A", "note": "一手核查证据或说明"}]
    sample_payload = {
        "lane_id": lane_id,
        "prompt_token": token,
        "status": "PASS | FAIL | BLOCKED | N/A",
        "reviewer": manifest.get("reviewer") or "independent-reviewer",
        "summary": "一句话结论",
        "checks": checks_template,
        "evidence": ["具体命令/文件/日志/观测证据（PASS 必填）"],
        "commands_run": ["实际执行的命令及退出码"],
        "findings": [{
            "rule_id": sample_rule_id,
            "severity": "P0 | P1 | P2 | P3",
            "location": "path/to/file:line",
            "problem": "具体问题",
            "impact": "业务或维护影响",
            "fix": "最小修复建议",
            "verification": "复验条件",
            "repro": "P0/P1 必填：可复跑的命令或界面操作步骤",
            "expected": "P0/P1 必填：意图或验收要求的结果",
            "actual": "P0/P1 必填：实际运行看到的结果",
        }],
        "open_questions": [],
        "test_gaps": [],
        "unverified_items": [],
        "unrun_checks": [],
        "residual_risks": [],
        "reason": "当 lane status 为 N/A 或 BLOCKED 时必填",
        "meta": _lane_meta_example(
            lane_cfg,
            active_rule_ids,
            manifest["material"],
            compact=not full_prompts,
            require_ux_matrix=require_ux_matrix,
        ),
    }
    required_id_list = ", ".join(f"`{r['id']}`" for r in rules_to_display)
    ux_hint = (
        f"- **UX 矩阵快捷方式**：若 14 组 70 条 `UX-*` 全部通过，直接在 `meta` 保留 `\"ux_coverage_preset\": \"all_pass\"` 或给 `submit` 加 `--ux-all-pass`（若仅少数分组有 fail/na/unverified，可保留 preset 并在 `meta.ux_coverage` 中仅覆盖变动分组）。"
        if ("ui_ux_audit" in vals and require_ux_matrix)
        else (
            "- **Fast Profile 说明**：当前为 `fast` 档，免交 14 组 `ux_coverage` 矩阵，聚焦核心体验与阻塞问题即可。"
            if ("ui_ux_audit" in vals and not require_ux_matrix)
            else ""
        )
    )
    lines.extend([
        "## 7. 过程日志与提交契约",
        f"- **必交 `checks[]` 规则 ID（{len(rules_to_display)} 条）**: {required_id_list or '（无，全部继承自上轮）'}",
        f"- （可选）开工打点：`python3 \"{runner_path}\" start --run \"{run_dir}\" --lane {lane_id}`",
        "- 完成后提交 JSON（多维度并行收口也可一次 `submit-batch --run <dir> --input -` 提交数组）：",
        "```bash",
        f'python3 "{runner_path}" submit --run "{run_dir}" --lane {lane_id}' + (" [--ux-all-pass]" if ("ui_ux_audit" in vals and require_ux_matrix) else "") + " --input -",
        "```",
    ])
    if ux_hint:
        lines.append(ux_hint)
    lines.extend([
        "```json",
        json.dumps(sample_payload, ensure_ascii=False, indent=2),
        "```",
    ])
    return "\n".join(lines) + "\n", token


def issue_prompt_for_lane(run_dir: Path, manifest: dict[str, Any], effective_cfg: dict[str, Any], plan: dict[str, Any], results: dict[str, dict[str, Any]], lane_id: str) -> dict[str, Any]:
    rnum = int(manifest["current_round"])
    prompt_text, token = stitch_lane_prompt(run_dir, manifest, effective_cfg, plan, results, lane_id)
    p_path = lane_prompt_path(run_dir, rnum, lane_id)
    m_path = lane_prompt_meta_path(run_dir, rnum, lane_id)
    first_issue = not m_path.exists()

    lp = next(x for x in plan["lanes"] if x["id"] == lane_id)
    active_ids = {r["id"] for r in lp.get("active_rules", [])}
    blind_path_str: str | None = None
    if "journey_walkthrough" in lane_validators(lp) and "RV-UI-05" in active_ids:
        b_path = lane_blind_prompt_path(run_dir, rnum, lane_id)
        blind_text = stitch_blind_walkthrough_prompt(run_dir, manifest, lane_id, token)
        atomic_write_text(b_path, blind_text)
        blind_path_str = str(b_path)
        prompt_text = (
            f"> **防锚定前置步骤（Blind Walkthrough）**：请先派发独立只读 Agent 仅读取无源码盲测 Prompt `{blind_path_str}` 完成真实用户走查并锁定观察结果，再继续执行下方全量审查。\n\n"
            + prompt_text
        )

    atomic_write_text(p_path, prompt_text)
    atomic_write_json(m_path, {
        "lane_id": lane_id,
        "round": rnum,
        "prompt_token": token,
        "issued_at": now_iso(),
        "prompt_path": str(p_path),
        "blind_prompt_path": blind_path_str,
        "workspace_fingerprint": manifest["workspace_fingerprint"],
    })
    if first_issue:
        record_event(
            run_dir, "LANE_DISPATCHED",
            f"→ 已解锁并生成 Prompt: {lane_id} ({len(lp.get('active_rules', []))} 条规则)"
            + (" [含无源码盲测 Prompt]" if blind_path_str else ""),
            round_num=rnum, phase_id=lp["phase"], lane_id=lane_id, status="PROMPT_ISSUED",
            details={"token": token, "rules": [r["id"] for r in lp.get("active_rules", [])], "blind_prompt_path": blind_path_str},
        )
    out = {"lane_id": lane_id, "prompt_token": token, "prompt_path": str(p_path), "prompt_text": prompt_text}
    if blind_path_str:
        out["blind_prompt_path"] = blind_path_str
    return out


def bundle_prompt_path(run_dir: Path, round_num: int) -> Path:
    return round_dir(run_dir, round_num) / "prompts" / "bundle_batch.md"


def stitch_bundle_prompt(
    run_dir: Path,
    manifest: dict[str, Any],
    effective_cfg: dict[str, Any],
    plan: dict[str, Any],
    results: dict[str, dict[str, Any]],
    dispatched_items: list[dict[str, Any]],
) -> str:
    """Stitch multiple non-blind ready lanes into ONE single-shot AI prompt + submit-batch contract."""
    rnum = int(manifest["current_round"])
    runner_path = str((EE_ROOT / "scripts" / "review_runner.py").resolve())
    profile_name = manifest.get("profile", "standard")
    profile_cfg = (effective_cfg.get("profiles") or {}).get(profile_name, {})
    require_ux_matrix = bool(profile_cfg.get("require_ux_coverage_matrix", True))
    full_prompts = bool(manifest.get("full_prompts"))
    lane_ids = [d["lane_id"] for d in dispatched_items]
    token_map = {d["lane_id"]: d["prompt_token"] for d in dispatched_items}
    cfg_map = {item["id"]: item for item in effective_cfg["lanes"]}
    plan_map = {item["id"]: item for item in plan["lanes"]}

    total_rules_to_check = 0
    lane_blocks: list[str] = []
    seen_refs: set[tuple[str, tuple[str, ...]]] = set()
    ref_lines: list[str] = []
    seen_custom_refs: set[str] = set()
    custom_ref_blocks: list[str] = []
    seen_deps: set[str] = set()
    upstream_blocks: list[str] = []
    submissions_template: list[dict[str, Any]] = []
    any_ui_or_journey = False

    for lid in lane_ids:
        lcfg = cfg_map[lid]
        lplan = plan_map[lid]
        vals = lane_validators(lcfg)
        active_rules = lplan.get("active_rules", [])
        active_rule_ids = {r["id"] for r in active_rules}
        if "ui_ux_audit" in vals or ("journey_review" in vals and "RV-BIZ-05" in active_rule_ids):
            any_ui_or_journey = True
        inherited_pass = lplan.get("inherited_pass_checks") or []
        inherited_ids = {str(c.get("id", "")).strip() for c in inherited_pass if isinstance(c, dict)}
        rules_to_display = [r for r in active_rules if r["id"] not in inherited_ids] if inherited_ids else active_rules
        total_rules_to_check += len(rules_to_display)

        blk: list[str] = [
            f"### 维度 `{lid}` — {lcfg['title']}（`prompt_token`: `{token_map[lid]}`）",
            f"- **核心问题**: {lcfg.get('dimension_question', '')}",
        ]
        if "ui_ux_audit" in vals:
            blk.extend(ui_audit_instructions(run_dir, rnum, (manifest.get("intent_context") or {}).get("experience_record", "")))
        if inherited_ids:
            blk.append(f"- **Delta 继承上轮 PASS（{len(inherited_ids)} 条，submit-batch 自动补齐）**: {', '.join(f'`{x}`' for x in sorted(inherited_ids))}")
        for idx, rule in enumerate(rules_to_display, 1):
            na_tag = "可 N/A" if rule.get("allow_na", True) else "**不可 N/A**"
            blk.append(f"  {idx}. **`{rule['id']}` {rule['title']}**（{na_tag}）— {rule['check']}")
        anti = lcfg.get("anti_rationalizations") or []
        if anti:
            blk.append(f"- **红线**: {'；'.join(anti[:2])}")
        lane_blocks.append("\n".join(blk))

        for dep_id in lcfg.get("depends_on", []):
            if dep_id in results and dep_id not in seen_deps:
                seen_deps.add(dep_id)
                dep = results[dep_id]
                upstream_blocks.append(f"- 上游 `{dep_id}` (`{dep['status']}`): {dep.get('summary', '')}")

        for ref_slice in lcfg.get("reference_slices", []):
            cond = ref_slice.get("only_when_signal")
            if cond and not manifest["signals"].get(cond):
                continue
            key = (ref_slice["file"], tuple(ref_slice.get("sections", [])))
            if key in seen_refs:
                continue
            seen_refs.add(key)
            ref_abs = REFERENCES_DIR / ref_slice["file"]
            secs = ", ".join(ref_slice.get("sections", [])) or "全文"
            ref_lines.append(f"- **`references/{ref_slice['file']}`**（章节: {secs}）→ `{ref_abs}`")

        for custom_ref in lcfg.get("reference_files", []) or []:
            if custom_ref in seen_custom_refs:
                continue
            seen_custom_refs.add(custom_ref)
            rp = Path(custom_ref)
            if rp.is_file():
                txt = rp.read_text(encoding="utf-8").strip()
                if len(txt) > 1500:
                    txt = txt[:1500].rstrip() + f"\n_(完整版见 `{custom_ref}`)_"
                custom_ref_blocks.append(f"#### 自定义参考 `{custom_ref}`\n{txt}")

        sample_rid = rules_to_display[0]["id"] if rules_to_display else (active_rules[0]["id"] if active_rules else "RV-BASE-01")
        sub_obj: dict[str, Any] = {
            "lane_id": lid,
            "prompt_token": token_map[lid],
            "status": "PASS | FAIL | BLOCKED | N/A",
            "reviewer": manifest.get("reviewer") or "independent-reviewer",
            "summary": "一句话结论",
            "checks": [{"id": sample_rid, "status": "PASS | FAIL | BLOCKED | N/A", "note": f"必须覆盖本维度全部 {len(rules_to_display)} 条: {', '.join(r['id'] for r in rules_to_display)}"}],
            "evidence": ["具体命令/文件/日志证据"],
            "commands_run": ["实际命令及退出码"],
            "findings": [],
            "test_gaps": [],
            "unverified_items": [],
            "meta": _lane_meta_example(lcfg, active_rule_ids, manifest["material"], compact=not full_prompts, require_ux_matrix=require_ux_matrix),
        }
        submissions_template.append(sub_obj)

    repo_ctx = manifest["repo_context"]
    ds = manifest.get("diff_stats", {})
    changed_files = manifest.get("changed_files", [])
    pre_probes = manifest.get("pre_probes", {})

    lines: list[str] = [
        f"# Single-Shot Consolidated Review Batch（单批次合并质检：一次输入，一次输出）",
        "",
        "## 1. 共享审查范围与代码预探针（只读一遍 diff，覆盖全部 1 批次维度）",
        f"- **Run ID**: `{manifest['run_id']}` (Round `{rnum}`) | **Profile**: `{profile_name}` | **Dispatch**: `bundle`（合批维度: {', '.join(f'`{x}`' for x in lane_ids)}，共 `{total_rules_to_check}` 条必检规则）",
        f"- **Target**: `{manifest['target']}` | **Mode**: `{manifest['mode']}` | **Level**: `{manifest['level']}`",
        f"- **Base / Commit**: `{manifest.get('base_ref', 'N/A')}` -> `{manifest['head_sha']}` (Fingerprint: `{manifest['workspace_fingerprint']}`)",
        "- **单批次执行纪律**：你是**独立只读审查者**。不改目标仓库代码；只读一遍 git diff、按需跑一次受影响 build/lint/test（含 React Doctor 若适用），**一次性完成下方所有维度的逐条核验并输出完整 JSON 数组提交 `submit-batch`**，避免按维度重复读文件与多次 API 往返。",
    ]
    if manifest.get("fast_fail_advisories"):
        lines.append("- **Stage 0 快返告警**: " + " | ".join(manifest["fast_fail_advisories"]))
    lines.extend(_format_project_type_lines(manifest, effective_cfg))
    if manifest.get("intent_card"):
        lines.append(f"- **关联需求卡/Spec**: `{manifest['intent_card']}`")
    if repo_ctx.get("governance_docs"):
        lines.append(f"- **项目治理文档**: {', '.join(f'`{d}`' for d in repo_ctx['governance_docs'])}")
    if ds:
        lines.append(f"- **Diff 规模**: {ds.get('files_changed', 0)} 个文件，+{ds.get('added', 0)} / -{ds.get('deleted', 0)} 行（{ds.get('size_tier', 'N/A')}）")
    if changed_files:
        lines.append(f"- **变更文件（共 {len(changed_files)} 个）**: " + ", ".join(f"`{f}`" for f in changed_files[:30]) + (" ..." if len(changed_files) > 30 else ""))
    if pre_probes:
        lines.append(f"- **代码预探针 `git diff --check`**: {'通过' if pre_probes.get('git_diff_check_ok') else '发现问题'}")
        clues = pre_probes.get("secret_clues", [])
        lines.append(f"- **代码预探针密钥线索**: {len(clues)} 条" + ("" if not clues else " -> " + ", ".join(f"`{c['file']}`({c['kind']})" for c in clues)))
    if manifest["signals"].get("is_react") and "code_quality" in lane_ids:
        lines.append(f"- **React Doctor 建议命令**: `npx --yes react-doctor@latest . --yes --scope changed --base {manifest.get('base_ref', 'origin/main')} --no-telemetry --no-supply-chain --json --json-out {round_dir(run_dir, rnum) / 'artifacts' / 'react-doctor.json'}`")
    if upstream_blocks:
        lines.extend(["- **上游已落盘证据**:", *upstream_blocks])

    carryover_path = round_dir(run_dir, rnum) / "carryover_findings.json"
    if carryover_path.exists():
        carryover = read_json(carryover_path)
        rel_findings = [f for f in carryover.get("findings", []) if f.get("lane_id") in lane_ids]
        if rel_findings or carryover.get("fix_files"):
            lines.extend(["", f"## 复审指令（Round {rnum} 增量复验）"])
            if carryover.get("fix_files"):
                lines.append(f"- 修复改动文件: {', '.join(f'`{f}`' for f in carryover['fix_files'][:20])}")
            for pf in rel_findings:
                lines.append(f"- 复验 [{pf.get('lane_id')}][{pf.get('severity')}][{pf.get('rule_id', '-')}] `{pf.get('location')}` — {pf.get('problem')}")

    lines.extend(["", f"## 2. 本批次涵盖维度与必检规则（共 {len(lane_ids)} 维度 / {total_rules_to_check} 条规则）"])
    lines.extend(["\n\n".join(lane_blocks)])

    if ref_lines or custom_ref_blocks:
        lines.extend(["", "## 3. 规范参考索引（Pointer-First 去重列表，按需查阅）", *ref_lines])
        lines.extend(custom_ref_blocks)

    vkits = repo_ctx.get("verification_kits") or []
    if vkits:
        lines.extend(["", "### 项目级 Verification Kit（Launch / Doctor / Drive / Evidence / Cleanup）"])
        for k in vkits:
            state_tag = k.get("state", "draft")
            warn = "（⚠ 仍为 draft/invalid，不可冒充已验证工具）" if state_tag != "verified" else "（已实跑验证）"
            lines.append(f"- `{k['name']}` [{state_tag}]{warn} → `{k['path']}`")

    design_docs = repo_ctx.get("design_principle_docs") or []
    if design_docs and any_ui_or_journey:
        for doc in design_docs[:4]:
            dpath = Path(doc["path"])
            if dpath.is_file():
                raw_txt = dpath.read_text(encoding="utf-8").strip()
                if len(raw_txt) > 1500:
                    raw_txt = raw_txt[:1500].rstrip() + f"\n_(完整版见 `{doc['path']}`)_"
                lines.extend([f"### 自动加载的设计理念 ({doc['layer']}): `{doc['name']}`", raw_txt, ""])

    lines.extend([
        "",
        "## 4. 一次性批量提交契约（`submit-batch`）",
        "- **可复现证据**：每个维度必须带本轮 `prompt_token`；P0/P1 finding 必须附 `repro`（可复跑命令或界面步骤）、`expected`、`actual`；工程底线 PASS 的 `commands_run` 必须写明退出码。",
        "- 审查完毕后，**一次性**将包含全部维度的 JSON 提交给 `submit-batch`（脚本仍会对每个维度执行全部 `checks[]` 与专项 `meta` 硬校验）：",
        "```bash",
        f'python3 "{runner_path}" submit-batch --run "{run_dir}" --input -',
        "```",
        "```json",
        json.dumps({"submissions": submissions_template}, ensure_ascii=False, indent=2),
        "```",
    ])
    return "\n".join(lines) + "\n"


def _nonempty_str(value: Any) -> bool:
    return isinstance(value, str) and bool(value.strip())


def validate_design_evaluation(lane_id: str, review: Any, findings: list[Any]) -> list[str]:
    """Layer 3 contract: major design changes must be compared against the As-Is with anchored O1–O8 scores."""
    errors: list[str] = []
    prefix = f"{lane_id}: meta.ui_ux_review.evaluation"
    finding_ids: set[str] = set()
    major_ids: set[str] = set()
    for idx, finding in enumerate(findings):
        if not isinstance(finding, dict):
            continue
        fid = finding.get("finding_id")
        if _nonempty_str(fid):
            finding_ids.add(fid)
        kind = finding.get("finding_kind")
        if kind is not None and kind not in DESIGN_FINDING_KINDS:
            errors.append(f"{lane_id}: findings[{idx}].finding_kind must be one of {', '.join(DESIGN_FINDING_KINDS)}")
        scope = finding.get("change_scope")
        if scope is not None and scope not in DESIGN_CHANGE_SCOPES:
            errors.append(f"{lane_id}: findings[{idx}].change_scope must be one of {', '.join(DESIGN_CHANGE_SCOPES)}")
        if scope == "major":
            if not _nonempty_str(fid):
                errors.append(f"{lane_id}: findings[{idx}] with change_scope=major requires finding_id")
            else:
                major_ids.add(fid)

    evaluation = review.get("evaluation") if isinstance(review, dict) else None
    if evaluation is None:
        if major_ids:
            errors.append(f"{prefix} is required for major design changes: {', '.join(sorted(major_ids))}")
        return errors
    decisions = evaluation.get("decisions") if isinstance(evaluation, dict) else None
    if not isinstance(decisions, list) or not decisions:
        errors.append(f"{prefix}.decisions must be a non-empty list")
        return errors

    referenced: set[str] = set()
    for didx, decision in enumerate(decisions):
        dp = f"{prefix}.decisions[{didx}]"
        if not isinstance(decision, dict):
            errors.append(f"{dp} must be an object")
            continue
        for key in ("decision_id", "question", "recheck"):
            if not _nonempty_str(decision.get(key)):
                errors.append(f"{dp}.{key} is required")
        linked = decision.get("finding_ids", [])
        if not isinstance(linked, list):
            errors.append(f"{dp}.finding_ids must be a list")
            linked = []
        for fid in linked:
            if fid not in finding_ids:
                errors.append(f"{dp}.finding_ids references unknown finding '{fid}'")
            referenced.add(fid)

        weights = decision.get("weights")
        dims: list[str] = []
        if not isinstance(weights, dict) or not weights:
            errors.append(f"{dp}.weights must declare applicable O1–O8 dimensions before scoring")
            weights = {}
        for dim, weight in weights.items():
            if dim not in DESIGN_OBJECTIVE_IDS:
                errors.append(f"{dp}.weights has unknown dimension '{dim}' (use O1–O8)")
            elif weight not in (1, 2, 3) or isinstance(weight, bool):
                errors.append(f"{dp}.weights.{dim} must be 1, 2 or 3")
            else:
                dims.append(dim)

        candidates = decision.get("candidates")
        if not isinstance(candidates, list) or len(candidates) < 2:
            errors.append(f"{dp}.candidates must include the As-Is and at least one alternative")
            continue
        by_id: dict[str, dict[str, Any]] = {}
        kinds: list[str] = []
        for cidx, cand in enumerate(candidates):
            cp = f"{dp}.candidates[{cidx}]"
            if not isinstance(cand, dict):
                errors.append(f"{cp} must be an object")
                continue
            cid = cand.get("candidate_id")
            if not _nonempty_str(cid) or cid in by_id:
                errors.append(f"{cp}.candidate_id must be a unique non-empty string")
                continue
            by_id[cid] = cand
            kind = cand.get("kind")
            if kind not in DESIGN_CANDIDATE_KINDS:
                errors.append(f"{cp}.kind must be one of {', '.join(DESIGN_CANDIDATE_KINDS)}")
            kinds.append(str(kind))
            for bad in DESIGN_FORBIDDEN_SCORE_KEYS:
                if bad in cand:
                    errors.append(f"{cp}.{bad} is not accepted; the report computes the weighted reference score")
            if not isinstance(cand.get("gate_violations", []), list):
                errors.append(f"{cp}.gate_violations must be a list")
            scores = cand.get("scores")
            if not isinstance(scores, dict):
                errors.append(f"{cp}.scores must score every declared dimension")
                continue
            for dim in sorted(set(scores) - set(dims)):
                errors.append(f"{cp}.scores.{dim} is not a declared weighted dimension")
            for dim in dims:
                entry = scores.get(dim)
                score = entry.get("score") if isinstance(entry, dict) else None
                if not isinstance(score, int) or isinstance(score, bool) or not 1 <= score <= 5:
                    errors.append(f"{cp}.scores.{dim}.score must be an integer 1–5")
                elif not _nonempty_str(entry.get("evidence")):
                    errors.append(f"{cp}.scores.{dim}.evidence is required (anchor-based judgement needs observable evidence)")
        if kinds.count("as_is") != 1:
            errors.append(f"{dp}.candidates must contain exactly one kind=as_is candidate")

        chosen_id = decision.get("chosen")
        chosen = by_id.get(chosen_id) if isinstance(chosen_id, str) else None
        if chosen is None:
            errors.append(f"{dp}.chosen must reference a candidate_id")
            continue
        if chosen.get("gate_violations"):
            errors.append(f"{dp}.chosen candidate '{chosen_id}' violates design gates and cannot be selected")
        if chosen.get("kind") == "alternative" and "refine" not in kinds:
            errors.append(f"{dp} chooses an alternative paradigm without comparing a kind=refine candidate that keeps the As-Is paradigm")
        as_is = next((c for c in by_id.values() if c.get("kind") == "as_is"), None)
        if chosen is as_is:
            continue
        preserved = decision.get("preserved")
        if not isinstance(preserved, list) or not any(_nonempty_str(p) for p in preserved):
            errors.append(f"{dp}.preserved must list what the change keeps from the As-Is")
        if not _nonempty_str(decision.get("gains")):
            errors.append(f"{dp}.gains must state evidence-based improvements over the As-Is")
        if as_is is None:
            continue
        justified = {
            r.get("dimension") for r in decision.get("regressions", []) or []
            if isinstance(r, dict) and _nonempty_str(r.get("justification"))
        }
        core_regressed = []
        for dim in dims:
            try:
                before = as_is["scores"][dim]["score"]
                after = chosen["scores"][dim]["score"]
            except (KeyError, TypeError):
                continue
            if not (isinstance(before, int) and isinstance(after, int)) or after >= before:
                continue
            if dim not in justified:
                errors.append(f"{dp}.regressions must justify {dim} ({before} → {after}) against the As-Is")
            if weights.get(dim) == 3:
                core_regressed.append(dim)
        if core_regressed and decision.get("escalate") is not True:
            errors.append(f"{dp} regresses core dimension(s) {', '.join(core_regressed)}; set escalate=true for a human decision")

    for fid in sorted(major_ids - referenced):
        errors.append(f"{lane_id}: major finding '{fid}' must be compared in meta.ui_ux_review.evaluation.decisions[].finding_ids")
    return errors


def validate_experience_review(lane_id: str, review: Any, findings: list[Any],
                               status: str, target: Path, expected_record: str = "",
                               require_build: bool = True) -> list[str]:
    """Keep heuristic coverage independent of the 70-rule preset."""
    module = load_experience_record_module()
    review = review if isinstance(review, dict) else {}
    ids = {f["finding_id"] for f in findings if isinstance(f, dict)
           and isinstance(f.get("finding_id"), str) and f["finding_id"].strip()}
    errors = [f"{lane_id}: meta.ui_ux_review.heuristics: {e}" for e in module.validate_heuristics(
        review.get("heuristics"), finding_ids=ids, require_observed=status in ("PASS", "FAIL"))]
    record = review.get("process_record")
    if not isinstance(record, dict) or record.get("source") not in ("existing", "review_only", "missing", "local_change"):
        return errors + [f"{lane_id}: meta.ui_ux_review.process_record 必须说明记录来源"]
    if not module.has_text(record.get("note")):
        errors.append(f"{lane_id}: process_record.note 必须说明阶段与实际差异或记录缺失原因")
    record.pop("timeline", None)  # Derived only from the actual linked record, not agent prose.
    if expected_record and status == "PASS" and (
            record["source"] != "existing" or record.get("path") != expected_record):
        errors.append(f"{lane_id}: 需求卡已关联体验记录 {expected_record}，必须如实核对，不得跳过")
    if record["source"] == "existing":
        value = record.get("path")
        if not module.has_text(value):
            errors.append(f"{lane_id}: process_record.path 缺少实际记录路径")
        else:
            base = target.resolve() if target.is_dir() else target.resolve().parent
            try:
                rel = Path(value)
                path = (base / rel).resolve()
                if rel.is_absolute() or not path.is_relative_to(base) or not path.is_file():
                    raise ValueError("必须是目标项目内真实存在的相对路径")
                if path.suffix == ".json":
                    prior = json.loads(path.read_text(encoding="utf-8"))
                    # Linked new work must have reached actual implementation before a
                    # delivery verdict; ordinary historical reviews may only have early records.
                    problems = module.validate_record(prior, through="build" if expected_record and require_build and status == "PASS" else None)
                    if isinstance(prior, dict) and not prior.get("events"):
                        problems.append("记录只有空壳，没有阶段事实")
                    if problems:
                        raise ValueError("; ".join(problems))
                    record["timeline"] = [
                        {k: event[k] for k in ("stage", "recorded_at", "summary", "open_items", "next_step")}
                        for event in prior["events"]
                    ]
                elif not path.read_text(encoding="utf-8").strip():
                    raise ValueError("记录文件为空")
            except (OSError, ValueError, TypeError, RuntimeError) as exc:
                errors.append(f"{lane_id}: process_record.path 无法核查: {exc}")
    return errors

def validate_lane_submission(
    run_dir: Path,
    manifest: dict[str, Any],
    plan: dict[str, Any],
    results: dict[str, dict[str, Any]],
    lane_id: str,
    payload: dict[str, Any],
) -> list[str]:
    errors: list[str] = []
    lane_plan = next((lp for lp in plan["lanes"] if lp["id"] == lane_id), None)
    if lane_plan is None:
        return [f"unknown lane_id: {lane_id}"]
    if not lane_plan["required"]:
        return [f"lane {lane_id} is {lane_plan.get('initial_status', 'AUTO_NA')} in this run; no submission needed"]

    rnum = int(manifest["current_round"])
    progress = compute_progress(run_dir, manifest, plan, results)
    if progress["stale_workspace"]:
        return [f"workspace changed since round {rnum} init ({manifest['workspace_fingerprint']} != {progress['live_fingerprint']}); run recheck first"]

    unmet = [dep for dep in lane_plan["depends_on"] if not lane_is_settled(progress["states"].get(dep, "AUTO_NA"))]
    if unmet:
        return [f"lane {lane_id} is locked; waiting on dependencies: {', '.join(unmet)}"]

    meta_path = lane_prompt_meta_path(run_dir, rnum, lane_id)
    if not meta_path.exists():
        return [f"prompt for lane {lane_id} has not been issued yet; run `next` or `prompt --lane {lane_id}` first"]
    prompt_meta = read_json(meta_path)
    supplied_token = str(payload.get("prompt_token", "")).strip()
    if not supplied_token:
        errors.append(
            f"prompt_token is required for {lane_id}: copy it from the issued prompt; it binds this verdict to "
            f"round {rnum} @ {manifest['workspace_fingerprint']}"
        )
    elif supplied_token != prompt_meta["prompt_token"]:
        errors.append(f"prompt_token mismatch for {lane_id}: expected {prompt_meta['prompt_token']}, got {supplied_token}")

    status = payload.get("status")
    if status not in VALID_LANE_STATUSES:
        errors.append(f"status must be one of {', '.join(VALID_LANE_STATUSES)}")
        return errors

    summary = str(payload.get("summary", "")).strip()
    if not summary:
        errors.append("summary must be a non-empty string")

    evidence = [str(e).strip() for e in (payload.get("evidence") or []) if str(e).strip()] if isinstance(payload.get("evidence", []), list) else []
    if not isinstance(payload.get("evidence", []), list):
        errors.append("evidence must be a list of strings")
    commands_run = payload.get("commands_run", [])
    if not isinstance(commands_run, list):
        errors.append("commands_run must be a list")
        commands_run = []
    reason = str(payload.get("reason", "")).strip()
    findings = payload.get("findings", [])
    if not isinstance(findings, list):
        errors.append("findings must be a list")
        findings = []
    unrun_checks = payload.get("unrun_checks", [])
    if not isinstance(unrun_checks, list):
        errors.append("unrun_checks must be a list")
        unrun_checks = []
    unverified_items = payload.get("unverified_items", [])
    if not isinstance(unverified_items, list):
        errors.append("unverified_items must be a list")
        unverified_items = []
    meta = payload.get("meta", {})
    if not isinstance(meta, dict):
        errors.append("meta must be an object")
        meta = {}
    else:
        expand_ux_coverage_preset(meta)

    active_rules = {r["id"]: r for r in lane_plan.get("active_rules", [])}
    inherited_pass = {
        c["id"]: c for c in (lane_plan.get("inherited_pass_checks") or [])
        if isinstance(c, dict) and c.get("id") in active_rules
    }
    checks = payload.get("checks")
    if isinstance(checks, list) and inherited_pass:
        supplied_ids = {str(c.get("id", "")).strip() for c in checks if isinstance(c, dict)}
        merged_checks = list(checks)
        inheritance = lane_plan.get("inheritance") or {}
        origin = f"R{inheritance.get('from_round', '?')} @ {inheritance.get('from_head_sha', '?')}"
        for rid, prev_c in inherited_pass.items():
            if rid not in supplied_ids:
                merged_checks.append({
                    "id": rid,
                    "status": "PASS",
                    "note": f"[Delta 继承自 {origin}；依据：{inheritance.get('basis', '未记录')}] {prev_c.get('note', 'PASS')}",
                    "inherited_from": {"round": inheritance.get("from_round"), "head_sha": inheritance.get("from_head_sha")},
                })
        checks = merged_checks
        payload["checks"] = merged_checks
    if not isinstance(checks, list):
        errors.append(f"checks must be a list accounting for every active rule: {', '.join(active_rules)}")
        checks = []
    else:
        seen_ids: set[str] = set()
        check_statuses: list[str] = []
        for idx, item in enumerate(checks):
            if not isinstance(item, dict):
                errors.append(f"checks[{idx}] must be an object with id/status/note")
                continue
            rid = str(item.get("id", "")).strip()
            rstatus = item.get("status")
            rnote = str(item.get("note", "")).strip()
            if rid not in active_rules:
                errors.append(f"checks[{idx}].id '{rid}' is not an active rule for lane {lane_id}")
                continue
            if rid in seen_ids:
                errors.append(f"duplicate rule check: {rid}")
                continue
            seen_ids.add(rid)
            if rstatus not in VALID_LANE_STATUSES:
                errors.append(f"check {rid}: status must be one of {', '.join(VALID_LANE_STATUSES)}")
                continue
            check_statuses.append(rstatus)
            if rstatus == "N/A":
                if not active_rules[rid].get("allow_na", True) and status != "N/A":
                    errors.append(f"rule {rid} does not allow N/A")
                if not rnote:
                    errors.append(f"rule {rid} marked N/A requires a non-empty note")
            if rstatus in ("BLOCKED", "PASS") and not rnote:
                errors.append(f"rule {rid} marked {rstatus} requires a non-empty note")

        missing_rules = [rid for rid in active_rules if rid not in seen_ids]
        if missing_rules:
            errors.append(f"missing required rule checks: {', '.join(missing_rules)}")
        if "FAIL" in check_statuses and status != "FAIL":
            errors.append("lane status must be FAIL when one or more checks[] items are FAIL")
        if "BLOCKED" in check_statuses and status == "PASS":
            errors.append("lane status cannot be PASS when one or more checks[] items are BLOCKED")
        if status == "PASS" and check_statuses and all(s == "N/A" for s in check_statuses):
            errors.append("lane status cannot be PASS when all checks[] items are N/A (use N/A)")

    if status == "PASS" and not evidence:
        errors.append("PASS requires non-empty evidence")
    if status == "PASS" and any(isinstance(f, dict) and f.get("severity") in BLOCKING_SEVERITIES for f in findings):
        errors.append("PASS cannot include P0/P1/blocking findings (use FAIL)")
    if status == "N/A":
        if not lane_plan["allow_na"]:
            errors.append(f"lane {lane_id} does not allow N/A")
        if not reason:
            errors.append("N/A requires a non-empty reason")
    if status == "FAIL" and not findings:
        errors.append("FAIL requires at least one structured finding in findings[]")

    for idx, f in enumerate(findings):
        if not isinstance(f, dict):
            errors.append(f"findings[{idx}] must be an object")
            continue
        rid = str(f.get("rule_id", "")).strip()
        if not rid or not RULE_ID_RE.match(rid):
            errors.append(f"findings[{idx}].rule_id must be a valid rule ID (e.g. RV-BUG-01, UX-VIS-09, AP-01, ORG-PAY-01)")
        elif not rid.startswith("UX-") and not rid.startswith("AP-") and rid not in active_rules:
            errors.append(f"findings[{idx}].rule_id '{rid}' is not an active rule in lane {lane_id}")
        elif rid.startswith("AP-") and "RV-BIZ-05" not in active_rules and "RV-UI-05" not in active_rules:
            errors.append(f"findings[{idx}].rule_id '{rid}' requires active journey rule (RV-BIZ-05 or RV-UI-05)")
        if f.get("severity") not in VALID_SEVERITIES:
            errors.append(f"findings[{idx}].severity must be one of {', '.join(VALID_SEVERITIES)}")
        for field in ("location", "problem", "impact", "fix"):
            if not str(f.get(field, "")).strip():
                errors.append(f"findings[{idx}].{field} must be non-empty")
        if f.get("severity") in BLOCKING_SEVERITIES:
            for field, why in (
                ("repro", "exact command or UI steps the orchestrator can re-run"),
                ("expected", "what the intent or acceptance requires"),
                ("actual", "what the run actually showed"),
            ):
                if not str(f.get(field, "")).strip():
                    errors.append(f"findings[{idx}] is blocking ({f.get('severity')}) and requires {field}: {why}")

    if status == "BLOCKED":
        if not reason:
            errors.append("BLOCKED requires a non-empty reason")
        if not unrun_checks:
            errors.append("BLOCKED requires at least one item in unrun_checks[] with check/reason/remediation")
        for idx, item in enumerate(unrun_checks):
            if not isinstance(item, dict) or not str(item.get("check", "")).strip() or not str(item.get("reason", "")).strip():
                errors.append(f"unrun_checks[{idx}] requires check and reason")

    vals = lane_validators(lane_plan)
    checks_map = {str(c.get("id", "")).strip(): c for c in checks if isinstance(c, dict)}

    if "executed_commands" in vals and status == "PASS":
        ran = [str(c).strip() for c in commands_run if str(c).strip()]
        if not ran:
            errors.append(f"{lane_id}: PASS requires commands_run listing the commands actually executed at this head")
        elif not any(EXIT_CODE_RE.search(c) for c in ran):
            errors.append(f"{lane_id}: commands_run must record exit codes (e.g. 'pytest -q (exit 0)'); a PASS needs a real run")

    if "bombadil" in vals and any(r.startswith("RV-BOMB-") for r in active_rules):
        applicability = str(meta.get("applicability", "")).strip()
        exec_state = str(meta.get("execution_state", "")).strip()
        if applicability not in ("applicable", "not_applicable"):
            errors.append(f"{lane_id} requires meta.applicability in ('applicable', 'not_applicable') for Bombadil")
        if exec_state not in ("completed_no_violation", "violation_found", "incomplete", "not_applicable"):
            errors.append(f"{lane_id} requires meta.execution_state in ('completed_no_violation', 'violation_found', 'incomplete', 'not_applicable')")
        bomb_checks = [checks_map[r] for r in active_rules if r.startswith("RV-BOMB-") and r in checks_map]
        bomb_na_notes = " ".join([reason, *(str(c.get("note", "")) for c in bomb_checks if c.get("status") == "N/A")]).lower()
        if status == "N/A" or any(c.get("status") == "N/A" for c in bomb_checks):
            if applicability == "applicable":
                errors.append(f"{lane_id}: Bombadil checks cannot be N/A when applicability is 'applicable' (use BLOCKED)")
            if any(kw in bomb_na_notes for kw in TOOL_UNAVAILABLE_KEYWORDS):
                errors.append(f"{lane_id}: Bombadil tool/isolation/timeout failure must be BLOCKED, not N/A")
        if applicability == "applicable" and bomb_checks and all(c.get("status") == "PASS" for c in bomb_checks):
            if exec_state != "completed_no_violation":
                errors.append(f"{lane_id}: passing Bombadil checks require execution_state='completed_no_violation'")
            if not str(meta.get("command", "")).strip() and not commands_run:
                errors.append(f"{lane_id}: passing Bombadil checks require executed command in meta.command or commands_run")
            if not str(meta.get("budget", "")).strip():
                errors.append(f"{lane_id}: passing Bombadil checks require meta.budget (e.g. '1m')")

    if "react_doctor" in vals and "RV-REACT-01" in active_rules and status in ("PASS", "FAIL"):
        if str(meta.get("scope", "")).strip() not in ("changed", "full", "design"):
            errors.append(f"{lane_id}: React Doctor requires meta.scope in ('changed', 'full', 'design')")
        if meta.get("no_telemetry") is False:
            errors.append(f"{lane_id}: React Doctor must keep no_telemetry=true by default")
        if status == "PASS" and meta.get("skipped_files"):
            errors.append(f"{lane_id}: React Doctor with skipped_files must be BLOCKED (incomplete scan), not PASS")

    if "ui_design_review" in vals and status in ("PASS", "FAIL"):
        review = meta.get("ui_ux_review")
        coverage = review.get("coverage") if isinstance(review, dict) else None
        if not isinstance(coverage, dict):
            errors.append(f"{lane_id}: meta.ui_ux_review.coverage must cover R01–R13")
        else:
            linked_rules = {
                rid for finding in findings
                if isinstance(finding, dict) and isinstance(finding.get("design_rules"), list)
                for rid in finding["design_rules"] if isinstance(rid, str)
            }
            has_design_evidence = False
            for rid in UI_DESIGN_RULE_IDS:
                entry = coverage.get(rid)
                if not isinstance(entry, dict) or entry.get("status") not in UI_DESIGN_STATUSES:
                    errors.append(f"{lane_id}: meta.ui_ux_review.coverage.{rid} requires PASS, FAIL, N/A or UNVERIFIED")
                elif not isinstance(entry.get("note"), str) or not entry["note"].strip():
                    errors.append(f"{lane_id}: meta.ui_ux_review.coverage.{rid} requires an evidence or scope note")
                else:
                    has_design_evidence |= entry["status"] in ("PASS", "FAIL")
                    if entry["status"] == "FAIL" and rid not in linked_rules:
                        errors.append(f"{lane_id}: failed design rule {rid} requires a matching finding in findings[].design_rules")
            if status == "PASS" and not has_design_evidence:
                errors.append(f"{lane_id}: PASS requires observed design evidence (use BLOCKED when evidence is unavailable)")
        errors.extend(validate_design_evaluation(lane_id, review, findings if isinstance(findings, list) else []))

    ui_review = meta.get("ui_ux_review")
    if "ui_ux_audit" in vals and "RV-UI-03" in active_rules and (
            status in ("PASS", "FAIL") or (status == "BLOCKED" and isinstance(ui_review, dict) and "heuristics" in ui_review)):
        errors.extend(validate_experience_review(lane_id, ui_review, findings, status, Path(manifest["target"]),
                                                 (manifest.get("intent_context") or {}).get("experience_record", ""),
                                                 require_build=manifest.get("mode") != "audit"))

    if "ui_ux_audit" in vals and any(r.startswith("RV-UI-") for r in active_rules):
        mat = str(meta.get("material_type", "")).strip()
        if mat not in ("runnable", "prototype", "screenshot", "video"):
            errors.append(f"{lane_id} requires meta.material_type in ('runnable', 'prototype', 'screenshot', 'video')")
        ulc = str(meta.get("unfamiliar_language_check", "")).strip()
        if ulc not in ("PASS", "FAIL", "N/A", "UNVERIFIED"):
            errors.append(f"{lane_id} requires meta.unfamiliar_language_check in ('PASS', 'FAIL', 'N/A', 'UNVERIFIED')")
        if mat == "screenshot" and status == "PASS" and not unverified_items:
            errors.append(f"{lane_id} on screenshot-only material must list non-provable interactions in unverified_items[]")
        loaded_design_docs = (manifest.get("repo_context") or {}).get("design_principle_docs") or []
        ui04_chk = checks_map.get("RV-UI-04")
        if loaded_design_docs and status in ("PASS", "FAIL") and (ui04_chk is None or ui04_chk.get("status") == "PASS"):
            if meta.get("company_cases_loaded") is not True:
                doc_names = ", ".join(d["name"] for d in loaded_design_docs)
                errors.append(
                    f"{lane_id}: design principle docs were auto-loaded ({doc_names}); "
                    "confirm review against them by setting meta.company_cases_loaded=true"
                )

        # 14-group structured 70-rule UX coverage guard (RV-UI-03; optional in fast profile)
        if "RV-UI-03" in active_rules and status in ("PASS", "FAIL") and manifest.get("profile") != "fast":
            ux_cov = meta.get("ux_coverage")
            if not isinstance(ux_cov, dict):
                errors.append(f"{lane_id}: RV-UI-03 requires structured meta.ux_coverage covering all 14 UX groups (70 rules total)")
            else:
                finding_rule_ids = {str(f.get("rule_id", "")).strip() for f in findings if isinstance(f, dict)}
                missing_groups = [prefix for prefix, _, _ in UX_GROUPS if prefix not in ux_cov]
                if missing_groups:
                    errors.append(f"{lane_id}: meta.ux_coverage missing UX groups: {', '.join(missing_groups)}")
                for prefix, _, expected_total in UX_GROUPS:
                    if prefix not in ux_cov:
                        continue
                    g_obj = ux_cov[prefix]
                    if not isinstance(g_obj, dict):
                        errors.append(f"{lane_id}: meta.ux_coverage.{prefix} must be an object with passed/failed/na/unverified counts")
                        continue
                    counts: dict[str, int] = {}
                    bad_cnt = False
                    for k in ("passed", "failed", "na", "unverified"):
                        v = g_obj.get(k, 0)
                        if isinstance(v, bool) or not isinstance(v, int) or v < 0:
                            errors.append(f"{lane_id}: meta.ux_coverage.{prefix}.{k} must be a non-negative integer")
                            bad_cnt = True
                        else:
                            counts[k] = v
                    if not bad_cnt and sum(counts.values()) != expected_total:
                        errors.append(
                            f"{lane_id}: meta.ux_coverage.{prefix} counts sum to {sum(counts.values())}, expected {expected_total}"
                        )
                    failed_ids = g_obj.get("failed_ids", [])
                    if not isinstance(failed_ids, list):
                        errors.append(f"{lane_id}: meta.ux_coverage.{prefix}.failed_ids must be a list")
                        failed_ids = []
                    if not bad_cnt and len(failed_ids) != counts["failed"]:
                        errors.append(f"{lane_id}: meta.ux_coverage.{prefix}.failed_ids length ({len(failed_ids)}) must match failed count ({counts['failed']})")
                    for fid in failed_ids:
                        sfid = str(fid).strip()
                        if not UX_RULE_ID_RE.match(sfid) or not sfid.startswith(f"{prefix}-"):
                            errors.append(f"{lane_id}: meta.ux_coverage.{prefix}.failed_ids contains invalid ID '{sfid}'")
                        elif sfid not in finding_rule_ids:
                            errors.append(f"{lane_id}: failed UX rule '{sfid}' in meta.ux_coverage.{prefix} must have a matching entry in findings[]")

                    unverified_ids = g_obj.get("unverified_ids", [])
                    if not isinstance(unverified_ids, list):
                        errors.append(f"{lane_id}: meta.ux_coverage.{prefix}.unverified_ids must be a list")
                        unverified_ids = []
                    if not bad_cnt and len(unverified_ids) != counts["unverified"]:
                        errors.append(f"{lane_id}: meta.ux_coverage.{prefix}.unverified_ids length ({len(unverified_ids)}) must match unverified count ({counts['unverified']})")
                    for uid in unverified_ids:
                        suid = str(uid).strip()
                        if not UX_RULE_ID_RE.match(suid) or not suid.startswith(f"{prefix}-"):
                            errors.append(f"{lane_id}: meta.ux_coverage.{prefix}.unverified_ids contains invalid ID '{suid}'")

    # Journey Review validator (business_acceptance RV-BIZ-05)
    biz05_chk = checks_map.get("RV-BIZ-05")
    if "journey_review" in vals and "RV-BIZ-05" in active_rules and status in ("PASS", "FAIL") and (biz05_chk is None or biz05_chk.get("status") != "N/A"):
        jr = meta.get("journey_review")
        if not isinstance(jr, dict) or not isinstance(jr.get("journeys"), list) or not jr["journeys"]:
            errors.append(f"{lane_id}: RV-BIZ-05 requires meta.journey_review.journeys[] with Expected vs Actual journey gap analysis")
        else:
            finding_rule_ids = {str(f.get("rule_id", "")).strip() for f in findings if isinstance(f, dict)}
            found_aps: set[str] = set()
            for idx, j in enumerate(jr["journeys"]):
                if not isinstance(j, dict):
                    errors.append(f"{lane_id}: meta.journey_review.journeys[{idx}] must be an object")
                    continue
                if not str(j.get("id", "")).strip():
                    errors.append(f"{lane_id}: meta.journey_review.journeys[{idx}].id must be non-empty")
                if not isinstance(j.get("expected_stages"), list) or not [s for s in j["expected_stages"] if str(s).strip()]:
                    errors.append(f"{lane_id}: meta.journey_review.journeys[{idx}].expected_stages must be a non-empty list")
                if not isinstance(j.get("actual_steps"), list) or not [s for s in j["actual_steps"] if str(s).strip()]:
                    errors.append(f"{lane_id}: meta.journey_review.journeys[{idx}].actual_steps must be a non-empty list")
                if not str(j.get("gap_summary", "")).strip():
                    errors.append(f"{lane_id}: meta.journey_review.journeys[{idx}].gap_summary must be non-empty")
                if str(j.get("verdict", "")).strip() not in ("ALIGNED", "FRICTION", "NEEDS_REDESIGN", "UNVERIFIED"):
                    errors.append(f"{lane_id}: meta.journey_review.journeys[{idx}].verdict must be one of ALIGNED, FRICTION, NEEDS_REDESIGN, UNVERIFIED")
                apc = j.get("anti_patterns_checked")
                if not isinstance(apc, dict):
                    errors.append(f"{lane_id}: meta.journey_review.journeys[{idx}].anti_patterns_checked must cover AP-01..AP-08")
                else:
                    missing_aps = [ap_id for ap_id, _ in PRODUCT_ANTI_PATTERNS if ap_id not in apc]
                    if missing_aps:
                        errors.append(f"{lane_id}: meta.journey_review.journeys[{idx}].anti_patterns_checked missing {', '.join(missing_aps)}")
                    for ap_id, _ in PRODUCT_ANTI_PATTERNS:
                        if ap_id in apc:
                            val = str(apc[ap_id]).strip()
                            if val not in ("CLEAR", "FOUND", "N/A"):
                                errors.append(f"{lane_id}: anti_patterns_checked.{ap_id} must be CLEAR, FOUND, or N/A")
                            elif val == "FOUND":
                                found_aps.add(ap_id)
            if found_aps and not (finding_rule_ids & ({"RV-BIZ-05"} | found_aps)):
                errors.append(f"{lane_id}: anti-patterns marked FOUND ({', '.join(sorted(found_aps))}) must be recorded in findings[] with matching AP-* or RV-BIZ-05 rule_id")

    # Blind User Walkthrough validator (ui_ux_experience RV-UI-05)
    ui05_chk = checks_map.get("RV-UI-05")
    if "journey_walkthrough" in vals and "RV-UI-05" in active_rules and status in ("PASS", "FAIL") and (ui05_chk is None or ui05_chk.get("status") != "N/A"):
        jw = meta.get("journey_walkthrough")
        if not isinstance(jw, dict):
            errors.append(f"{lane_id}: RV-UI-05 requires meta.journey_walkthrough with blind_mode, actor, goal, actual_steps, and 7 observations")
        else:
            if not isinstance(jw.get("blind_mode"), bool):
                errors.append(f"{lane_id}: meta.journey_walkthrough.blind_mode must be a boolean")
            if not str(jw.get("actor", "")).strip():
                errors.append(f"{lane_id}: meta.journey_walkthrough.actor must be non-empty")
            if not str(jw.get("goal", "")).strip():
                errors.append(f"{lane_id}: meta.journey_walkthrough.goal must be non-empty")
            if not isinstance(jw.get("actual_steps"), list) or not [s for s in jw["actual_steps"] if str(s).strip()]:
                errors.append(f"{lane_id}: meta.journey_walkthrough.actual_steps must be a non-empty list")
            if not isinstance(jw.get("friction_points", []), list):
                errors.append(f"{lane_id}: meta.journey_walkthrough.friction_points must be a list")
            obs = jw.get("observations")
            if not isinstance(obs, dict):
                errors.append(f"{lane_id}: meta.journey_walkthrough.observations must cover all 7 walkthrough observation keys")
            else:
                missing_obs = [k for k, _ in WALKTHROUGH_OBSERVATION_KEYS if k not in obs]
                if missing_obs:
                    errors.append(f"{lane_id}: meta.journey_walkthrough.observations missing keys: {', '.join(missing_obs)}")
                for k, _ in WALKTHROUGH_OBSERVATION_KEYS:
                    if k not in obs:
                        continue
                    v = obs[k]
                    ost = str(v.get("status", "")).strip() if isinstance(v, dict) else str(v).strip()
                    if ost not in VALID_OBSERVATION_STATUSES:
                        errors.append(f"{lane_id}: meta.journey_walkthrough.observations.{k} status must be one of {', '.join(VALID_OBSERVATION_STATUSES)}")

    return errors


def build_evidence_package(
    manifest: dict[str, Any],
    plan: dict[str, Any],
    results: dict[str, dict[str, Any]],
    approvals: list[dict[str, Any]],
    exceptions: list[dict[str, Any]],
) -> dict[str, Any]:
    step_ids = ("D", "G0", "G1", "G2", "G3", "G4", "CR", "R")
    step_lanes: dict[str, list[dict[str, Any]]] = {sid: [] for sid in step_ids}
    for lp in plan["lanes"]:
        for sid in lp.get("gate_steps") or []:
            if sid in step_lanes:
                step_lanes[sid].append(lp)

    steps_out: list[dict[str, Any]] = []
    unrun_checks: list[dict[str, str]] = []
    residual_risks: list[str] = []
    acceptance: list[dict[str, Any]] = []
    release_info: dict[str, str] = {"rollout": "", "rollback": "", "monitoring": ""}

    for res in results.values():
        for uc in res.get("unrun_checks", []):
            if isinstance(uc, dict) and uc.get("check"):
                unrun_checks.append({"check": str(uc["check"]), "reason": str(uc.get("reason", ""))})
        for uv in res.get("unverified_items", []):
            if str(uv).strip():
                unrun_checks.append({"check": str(uv).strip(), "reason": f"unverified in {res['lane_id']}"})
        for rr in res.get("residual_risks", []):
            if str(rr).strip():
                residual_risks.append(str(rr).strip())
        ac_list = res.get("meta", {}).get("acceptance", [])
        if isinstance(ac_list, list):
            acceptance.extend(i for i in ac_list if isinstance(i, dict) and i.get("id") and i.get("status"))
        rmeta = res.get("meta", {})
        for k in ("rollout", "rollback", "monitoring"):
            if isinstance(rmeta.get(k), str) and rmeta[k].strip():
                release_info[k] = rmeta[k].strip()

    for lp in plan["lanes"]:
        if lp["required"] and lp["id"] not in results:
            unrun_checks.append({"check": f"lane:{lp['id']} ({lp['title']})", "reason": "未执行（提前阻断或尚未完成）"})

    biz_res = results.get("business_acceptance") or results.get("business_functional")
    if not acceptance and biz_res:
        if biz_res["status"] in ("PASS", "FAIL", "BLOCKED"):
            acceptance.append({"id": "AC1", "expected": "主业务闭环与验收标准达成", "actual": biz_res.get("summary", ""), "evidence": biz_res.get("evidence", []), "status": biz_res["status"]})

    for sid in step_ids:
        linked = step_lanes[sid]
        if sid == "D":
            any_required = any(
                lp["required"] and any(r["id"].startswith("RV-ARCH-") for r in lp.get("active_rules", []))
                for lp in linked
            )
        else:
            any_required = any(lp["required"] for lp in linked)
        if not any_required:
            na_reasons = [lp["auto_na_reason"] for lp in linked if lp.get("auto_na_reason")]
            steps_out.append({"id": sid, "required": False, "status": "N/A", "evidence": [], "reason": "; ".join(na_reasons) or "not applicable"})
            continue

        agg_evidence: list[str] = []
        agg_reasons: list[str] = []
        statuses_seen: list[str] = []
        for lp in linked:
            if not lp["required"]:
                continue
            res = results.get(lp["id"])
            if res is None:
                statuses_seen.append("BLOCKED")
                agg_reasons.append(f"{lp['id']} not executed")
                continue
            statuses_seen.append(res["status"])
            agg_evidence.extend(res.get("evidence", []))
            carried = res.get("carried_from") if isinstance(res.get("carried_from"), dict) else None
            if carried:
                agg_evidence.append(
                    f"[carried {lp['id']} from R{carried.get('round', '?')} @ {carried.get('head_sha', '?')}: {carried.get('basis', 'unchanged')}]"
                )
            if res.get("reason"):
                agg_reasons.append(f"{lp['id']}: {res['reason']}")

        step_status = "FAIL" if "FAIL" in statuses_seen else ("BLOCKED" if "BLOCKED" in statuses_seen else ("PASS" if "PASS" in statuses_seen else "N/A"))
        ui_res = results.get("ui_ux_experience") or results.get("ui_ux_audit")
        if sid == "G2" and ui_res:
            if ui_res.get("meta", {}).get("material_type") == "screenshot" and step_status == "PASS":
                step_status = "BLOCKED"
                agg_reasons.append("只有静态截图，交互/焦点/提交/性能等未验证")

        steps_out.append({
            "id": sid,
            "required": True,
            "status": step_status,
            "evidence": agg_evidence,
            "commit": manifest["head_sha"],
            "reason": "; ".join(agg_reasons),
            "method": ",".join(lp["id"] for lp in linked if lp["required"]),
        })

    reviewer = str(manifest.get("reviewer") or "").strip()
    if not reviewer:
        reviewers = [str(r.get("reviewer", "")).strip() for r in results.values() if str(r.get("reviewer", "")).strip()]
        reviewer = reviewers[0] if reviewers else ""

    return {
        "schema_version": "1",
        "task_id": manifest.get("task_id") or manifest["run_id"],
        "intent_revision": 1,
        "authorization_level": manifest["level"],
        "dri": manifest.get("dri") or "",
        "reviewer": reviewer,
        "commit": manifest["head_sha"],
        "environment": manifest.get("target_url") or manifest.get("target") or "",
        "acceptance": acceptance,
        "steps": steps_out,
        "unrun_checks": unrun_checks,
        "residual_risks": residual_risks,
        "release": release_info,
        "approvals": approvals,
        "exceptions": exceptions,
    }


def render_final_report(
    run_dir: Path,
    manifest: dict[str, Any],
    plan: dict[str, Any],
    results: dict[str, dict[str, Any]],
    verdict: str,
    verdict_zh: str,
    gate_result: dict[str, Any] | None,
    early_stop_reason: str | None,
) -> str:
    all_findings: list[dict[str, Any]] = []
    all_questions: list[str] = []
    all_test_gaps: list[str] = []
    all_unrun: list[str] = []
    all_risks: list[str] = []

    for lp in plan["lanes"]:
        lid = lp["id"]
        if lid in results:
            res = results[lid]
            for f in res.get("findings", []):
                all_findings.append({**f, "lane_id": lid})
            all_questions.extend(str(q).strip() for q in res.get("open_questions", []) if str(q).strip())
            all_test_gaps.extend(str(g).strip() for g in res.get("test_gaps", []) if str(g).strip())
            for uv in res.get("unverified_items", []):
                if str(uv).strip():
                    all_unrun.append(f"[{lid}] 未验证: {uv}")
            for uc in res.get("unrun_checks", []):
                if isinstance(uc, dict) and uc.get("check"):
                    rem = f"（补证: {uc['remediation']}）" if uc.get("remediation") else ""
                    all_unrun.append(f"[{lid}] {uc['check']}: {uc.get('reason', '')}{rem}")
            all_risks.extend(str(r).strip() for r in res.get("residual_risks", []) if str(r).strip())
        elif lp["required"]:
            all_unrun.append(f"[{lid}] {lp['title']}: 尚未执行（提前阻断）")

    all_findings.sort(key=lambda item: SEVERITY_RANK.get(str(item.get("severity")), 9))

    def format_rule_coverage() -> list[str]:
        out: list[str] = []
        for lp in plan["lanes"]:
            lid = lp["id"]
            if not lp["required"]:
                out.append(f"- {lp['title']} (`{lid}`): {lp.get('initial_status', 'AUTO_NA')}（{lp['auto_na_reason']}）")
                continue
            if lid not in results:
                out.append(f"- {lp['title']} (`{lid}`): 未执行")
                continue
            res = results[lid]
            out.append(f"- {lp['title']} (`{lid}`): **{res['status']}** — {res.get('summary', '')}")
            for chk in res.get("checks", []):
                out.append(f"  - `{chk['id']}` [{chk['status']}] {chk.get('note', '')}")
            for na_r in lp.get("auto_na_rules", []):
                out.append(f"  - `{na_r['id']}` [AUTO_NA] {na_r.get('auto_na_reason', '')}")
        return out

    mode = manifest["mode"]
    lines: list[str] = []
    if mode in ("delivery", "release", "audit"):
        lines.append(f"交付结论: {verdict_zh}")
        if early_stop_reason:
            lines.append(f"提前阻断说明: {early_stop_reason}（未执行的计划检查已在下方单列，不宣称全量验证完成）")
        lines.extend(["", "Findings:"])
        lines.extend([f"- [{f['severity']}][{f.get('rule_id', '-')}] {f['location']} ({f['lane_id']}) - {f['problem']} | 影响: {f['impact']} | 建议: {f['fix']}" for f in all_findings] or ["- 无阻断或显著发现。"])
        lines.extend(["", "证据（逐条规则核验记录）:", *format_rule_coverage(), "", "上线准备:"])
        if "release_readiness" in results:
            rr = results["release_readiness"]
            lines.append(f"- {rr.get('summary', '')}")
            rmeta = rr.get("meta", {})
            for label, key in (("放量", "rollout"), ("回滚", "rollback"), ("监控", "monitoring"), ("业务就绪", "business_readiness")):
                if rmeta.get(key):
                    lines.append(f"- {label}: {rmeta[key]}")
        else:
            lines.append("- 本次未进入生产发布准备或已提前阻断。")
        lines.extend(["", "未运行检查及原因:", *([f"- {i}" for i in all_unrun] or ["- 无。"])])
        lines.extend(["", "剩余风险:", *([f"- {i}" for i in all_risks] or ["- 无额外未覆盖风险（仍受各测试方法固有边界限制）。"])])
    else:
        lines.append(f"结论: {verdict_zh} ({verdict})")
        if early_stop_reason:
            lines.append(f"提前阻断说明: {early_stop_reason}（以下已单列尚未执行的计划检查）")
        lines.extend(["", "Findings:"])
        lines.extend([f"- [{f['severity']}][{f.get('rule_id', '-')}] {f['location']} ({f['lane_id']}) - {f['problem']} | 影响: {f['impact']} | 建议: {f['fix']}" for f in all_findings] or ["- 无发现阻塞问题。"])
        lines.extend(["", "Open Questions:", *([f"- {q}" for q in all_questions] or ["- 无。"])])
        lines.extend(["", "Test Gaps:", *([f"- {g}" for g in (all_test_gaps + all_unrun)] or ["- 无显著未覆盖缺口。"])])
        ds = manifest.get("diff_stats", {})
        lines.extend([
            "",
            "Change Summary:",
            f"- Scope: `{manifest.get('base_ref', 'N/A')}..{manifest['head_sha']}`，{ds.get('files_changed', 0)} 个文件 (+{ds.get('added', 0)}/-{ds.get('deleted', 0)}，{ds.get('size_tier', 'N/A')})。",
            *format_rule_coverage(),
            "",
            "Residual risk:",
            *([f"- {r}" for r in all_risks] or ["- 无额外记录；受所选验证方法边界限制。"]),
        ])

    if "ui_ux_experience" in results:
        rv = (results["ui_ux_experience"].get("meta") or {}).get("ui_ux_review") or {}
        hr = rv.get("heuristics") if isinstance(rv.get("heuristics"), dict) else {}
        record = rv.get("process_record") if isinstance(rv.get("process_record"), dict) else {}
        m = load_experience_record_module()
        lines.extend(["", "体验过程与十项可用性检查："])
        if record:
            lines.append(f"- 过程来源：{m.PROCESS_LABELS.get(record.get('source'), '未提供')}；"
                         f"{record.get('note', '')} {record.get('path', '')}")
        else:
            lines.append("- 过程记录未提供，不代表已完成研究和设计。")
        for event in record.get("timeline") or []:
            lines.append(f"- {m.STAGES.get(event.get('stage'), '工作记录')}（{event.get('recorded_at', '')}）："
                         f"{event.get('summary', '')}；下一步：{event.get('next_step', '')}")
        for hid, label in m.HEURISTICS.items():
            row = hr.get(hid) if isinstance(hr.get(hid), dict) else {}
            lines.append(f"- {label}：{m.STATUS_LABELS.get(row.get('status'), '未核查')}；"
                         f"{row.get('note', '')} {row.get('evidence', '')} {row.get('recheck', '')}"
                         f" {'、'.join(row.get('finding_ids') or [])}")

    if gate_result and gate_result.get("problems"):
        lines.extend(["", "门禁机检问题（gate_check）:", *[f"- {p}" for p in gate_result["problems"]]])

    events = read_events(run_dir)
    if events:
        lines.extend(["", "过程日志（Timeline）:"])
        for ev in events[-20:]:
            lines.append(f"- [{short_ts(ev['ts'])}][R{ev['round']}] {ev['message']}")
    return "\n".join(lines) + "\n"


def cmd_catalog(args: argparse.Namespace) -> int:
    target = Path(args.target).resolve() if args.target else None
    try:
        cfg = merge_effective_config(target, args.overlay, args.no_auto_overlays, args.enable_lane, args.disable_lane)
    except ValueError as exc:
        print(f"review_runner catalog: {exc}", file=sys.stderr)
        return 2

    phases = sorted(cfg["phases"], key=lambda p: p["order"])
    lanes = cfg["lanes"]
    if args.phase:
        phases = [p for p in phases if p["id"] == args.phase]
    if args.lane:
        lanes = [l for l in lanes if l["id"] == args.lane]

    if args.json:
        print(json.dumps({
            "schema_version": cfg["schema_version"],
            "applied_overlays": cfg["applied_overlays"],
            "disabled_lanes": cfg["disabled_lanes"],
            "disabled_rules": cfg["disabled_rules"],
            "phases": phases,
            "lanes": [{"id": l["id"], "phase": l["phase"], "title": l["title"], "source": l.get("source", "base"), "rules": l.get("rules", [])} for l in lanes],
            "total_lanes": len(lanes),
            "total_rules": sum(len(l.get("rules", [])) for l in lanes),
        }, ensure_ascii=False, indent=2))
        return 0

    total_rules = sum(len(l.get("rules", [])) for l in lanes)
    ov_note = f" (叠加 {len(cfg['applied_overlays'])} 个配置层)" if cfg["applied_overlays"] else ""
    print(f"Engineering Everything Review Catalog — {len(lanes)} 模块, {total_rules} 条原子规则{ov_note}\n")
    for ov in cfg["applied_overlays"]:
        print(f"  + Overlay [{ov['layer']}] {ov['name']} ({ov['path']})")
    if cfg["applied_overlays"]:
        print()
    for p in phases:
        p_lanes = [l for l in lanes if l["phase"] == p["id"]]
        if not p_lanes:
            continue
        print(f"=== {p['title']} ({'可并发' if p['allow_parallel'] else '串行门禁'}) ===")
        for l in p_lanes:
            dis = f" [DISABLED: {cfg['disabled_lanes'][l['id']]}]" if l["id"] in cfg["disabled_lanes"] else ""
            src = f" <{l['source']}>" if l.get("source") and l["source"] != "base" else ""
            print(f"\n[{l['id']}] {l['title']} ({len(l.get('rules', []))} 条){src}{dis}")
            for idx, r in enumerate(l.get("rules", []), 1):
                na = "可N/A" if r.get("allow_na", True) else "必检"
                rsrc = f" <{r['source']}>" if r.get("source") and r["source"] != "base" else ""
                rdis = f" [OFF: {cfg['disabled_rules'][r['id']]}]" if r["id"] in cfg["disabled_rules"] else ""
                print(f"  {idx:2d}. {r['id']} {r['title']} [{na}]{rsrc}{rdis} — {r['check']}")
        print()
    return 0


def cmd_init(args: argparse.Namespace) -> int:
    target = Path(args.target).resolve()
    git_root = detect_git_root(target)
    try:
        effective_cfg = merge_effective_config(git_root or target, args.overlay, args.no_auto_overlays, args.enable_lane, args.disable_lane)
    except ValueError as exc:
        if args.json:
            print(json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False, indent=2))
        else:
            print(f"review_runner init: {exc}", file=sys.stderr)
        return 2

    explicit_files = [f.strip() for f in args.files.split(",") if f.strip()] if args.files else None
    if git_root is not None:
        git_info = parse_git_state(git_root, args.base, explicit_files)
    else:
        commit_label = args.commit or "SNAPSHOT"
        git_info = {
            "is_git_repo": False,
            "git_root": None,
            "branch": None,
            "base_ref": args.base or "NONE",
            "head_sha": commit_label,
            "workspace_fingerprint": f"nogit:{commit_label}",
            "changed_files": explicit_files or [],
            "dirty_files": [],
            "diff_stats": {"files_changed": len(explicit_files or []), "added": 0, "deleted": 0, "total": 0, "size_tier": "non-git"},
            "pre_probes": {},
        }

    ui_override: bool | None = True if args.ui_interactive else (False if args.no_ui_interactive else None)
    journey_override: bool | None = True if args.journey else (False if args.no_journey else None)
    material = args.material
    if material == "auto" and (args.target_url or ui_override is True):
        material = "runnable"
    detected = detect_repo_and_signals(
        target=git_root or target,
        git_info=git_info,
        effective_cfg=effective_cfg,
        mode=args.mode,
        level=args.level,
        material=material,
        ui_interactive_override=ui_override,
        has_release_flag=args.has_release,
        intent_card=args.intent_card,
        journey_override=journey_override,
        profile_arg=args.profile,
        project_type_args=args.project_type,
    )
    plan = build_plan(effective_cfg, args.mode, detected["signals"], git_info["changed_files"], profile=detected["profile"])
    fast_fail_advisories: list[str] = []
    if (git_info.get("pre_probes") or {}).get("has_merge_conflicts"):
        fast_fail_advisories.append("检测到合并冲突标记（conflict markers），建议直接阻断并先解冲突，无需跑全量评审。")
    if args.draft:
        fast_fail_advisories.append("已标记为 Draft PR（--draft），建议仅做轻量反馈或直接暂缓合并，避免全量重度审查。")

    if args.mode in ("pr", "delivery", "release") and not git_info["changed_files"] and detected["material"] == "code":
        msg = "no diff, changed files, or UI material detected; pass --base, --files, or --material"
        if args.json:
            print(json.dumps({"ok": False, "error": msg}, ensure_ascii=False, indent=2))
        else:
            print(f"review_runner init: {msg}", file=sys.stderr)
        return 2

    stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
    short_hash = hashlib.sha256(
        f"{target}|{git_info['workspace_fingerprint']}|{args.mode}|{detected['profile']}|{stamp}|{os.urandom(4).hex()}".encode()
    ).hexdigest()[:6]
    run_id = args.run_id or f"rev-{stamp}-{short_hash}"

    if args.state_dir:
        run_dir = Path(args.state_dir).resolve()
    elif git_root is not None:
        common = detect_git_common_dir(git_root)
        run_dir = (common / "ee-review" / run_id) if common else (Path(tempfile.gettempdir()) / "ee-review" / run_id)
    else:
        run_dir = Path(tempfile.gettempdir()) / "ee-review" / run_id
    run_dir.mkdir(parents=True, exist_ok=True)

    manifest = {
        "schema_version": "2",
        "run_id": run_id,
        "created_at": now_iso(),
        "current_round": 1,
        "target": str(target),
        "mode": args.mode,
        "profile": detected["profile"],
        "profile_reason": detected["profile_reason"],
        "dispatch_mode": resolve_dispatch_mode(getattr(args, "dispatch", "auto"), detected["profile"]),
        "project_types": detected["project_types"],
        "project_types_meta": detected["project_types_meta"],
        "full_prompts": bool(args.full_prompts),
        "is_draft": bool(args.draft),
        "fast_fail_advisories": fast_fail_advisories,
        "level": detected["effective_level"],
        "level_bump_reason": detected["level_bump_reason"],
        "material": detected["material"],
        "task_id": args.task_id or run_id,
        "dri": args.dri or "",
        "reviewer": args.reviewer or "",
        "intent_card": args.intent_card or "",
        "journeys": detected["journeys"],
        "intent_context": detected["intent_context"],
        "target_url": args.target_url or "",
        "applied_overlays": effective_cfg["applied_overlays"],
        **git_info,
        "signals": detected["signals"],
        "repo_context": detected["repo_context"],
        "file_buckets": detected["file_buckets"],
    }
    manifest["state_dir"] = str(run_dir)
    manifest["fingerprint_version"] = FINGERPRINT_VERSION
    if manifest.get("is_git_repo"):
        manifest["workspace_fingerprint"] = current_repo_fingerprint(manifest)
    atomic_write_json(run_dir / "manifest.json", manifest)
    atomic_write_json(run_dir / "effective_config.json", effective_cfg)
    atomic_write_json(round_dir(run_dir, 1) / "plan.json", plan)

    required_lanes = [lp["id"] for lp in plan["lanes"] if lp["required"]]
    active_rule_ids = {lp["id"]: [r["id"] for r in lp["active_rules"]] for lp in plan["lanes"] if lp["required"]}
    total_active = sum(len(v) for v in active_rule_ids.values())
    ov_names = [o["name"] for o in effective_cfg["applied_overlays"]]
    record_event(
        run_dir, "RUN_INIT",
        f"✓ 初始化完成: {manifest['mode']}/{manifest['level']} @ {manifest['head_sha']} — 激活 {len(required_lanes)} 模块 / {total_active} 条规则"
        + (f"（叠加配置: {', '.join(ov_names)}）" if ov_names else ""),
        round_num=1, status="INIT",
        details={"required_lanes": required_lanes, "total_active_rules": total_active, "overlays": ov_names},
    )

    progress = compute_progress(run_dir, manifest, plan, {})
    auto_na_lanes = {lp["id"]: lp["auto_na_reason"] for lp in plan["lanes"] if not lp["required"]}
    runner_path = str((EE_ROOT / "scripts" / "review_runner.py").resolve())
    next_cmd = f'python3 "{runner_path}" next --run "{run_dir}" --emit-prompts'

    result = {
        "ok": True,
        "run_id": run_id,
        "run_dir": str(run_dir),
        "round": 1,
        "mode": manifest["mode"],
        "profile": manifest.get("profile", "standard"),
        "profile_reason": manifest.get("profile_reason", ""),
        "dispatch_mode": manifest.get("dispatch_mode", "bundle"),
        "project_types": manifest.get("project_types", []),
        "project_types_meta": manifest.get("project_types_meta", {}),
        "fast_fail_advisories": manifest.get("fast_fail_advisories", []),
        "level": manifest["level"],
        "level_bump_reason": manifest["level_bump_reason"],
        "applied_overlays": effective_cfg["applied_overlays"],
        "head_sha": manifest["head_sha"],
        "base_ref": manifest["base_ref"],
        "workspace_fingerprint": manifest["workspace_fingerprint"],
        "diff_stats": manifest["diff_stats"],
        "signals": manifest["signals"],
        "required_lanes": required_lanes,
        "active_rule_ids": active_rule_ids,
        "total_active_rules": total_active,
        "auto_na_lanes": auto_na_lanes,
        "progress_log_path": str(run_dir / "progress.log"),
        "next_command": next_cmd,
    }
    if args.json:
        print(json.dumps(result, ensure_ascii=False, indent=2))
    else:
        print(f"[LOG {short_ts()}][R1] ✓ Stage 0 初始化完成: {run_id}")
        if ov_names:
            print(f"  Overlays:  {', '.join(ov_names)}")
        if manifest["level_bump_reason"]:
            print(f"  LevelBump: {manifest['level_bump_reason']}")
        print(f"  Run dir:   {run_dir}")
        print(f"  Log file:  {run_dir / 'progress.log'}")
        print()
        print(render_progress_board(progress))
        print(f"\nNext step:\n  {next_cmd}")
    return 0


def cmd_status(args: argparse.Namespace) -> int:
    run_dir = Path(args.run).resolve()
    try:
        manifest, _, plan, results = load_run_state(run_dir)
    except (FileNotFoundError, json.JSONDecodeError) as exc:
        print(f"review_runner status: {exc}", file=sys.stderr)
        return 2
    progress = compute_progress(run_dir, manifest, plan, results)
    if args.json:
        print(json.dumps(progress, ensure_ascii=False, indent=2))
    else:
        print(render_progress_board(progress))
    return 0


def cmd_log(args: argparse.Namespace) -> int:
    run_dir = Path(args.run).resolve()
    try:
        manifest, _, plan, results = load_run_state(run_dir)
    except (FileNotFoundError, json.JSONDecodeError) as exc:
        print(f"review_runner log: {exc}", file=sys.stderr)
        return 2
    events = read_events(run_dir)
    if args.tail and args.tail > 0:
        events = events[-args.tail:]
    progress = compute_progress(run_dir, manifest, plan, results)
    if args.json:
        print(json.dumps({"run_id": manifest["run_id"], "round": manifest["current_round"], "events": events, "progress": progress}, ensure_ascii=False, indent=2))
    else:
        print(render_progress_board(progress))
        print("\n过程日志 (events.jsonl):")
        for ev in events:
            print(f"  [{short_ts(ev['ts'])}][R{ev['round']}] {ev['message']}")
    return 0


def cmd_start(args: argparse.Namespace) -> int:
    run_dir = Path(args.run).resolve()
    try:
        manifest, _, plan, results = load_run_state(run_dir)
    except (FileNotFoundError, json.JSONDecodeError) as exc:
        print(f"review_runner start: {exc}", file=sys.stderr)
        return 2
    rnum = int(manifest["current_round"])
    lp = next((x for x in plan["lanes"] if x["id"] == args.lane), None)
    if lp is None or not lp["required"]:
        print(f"review_runner start: lane '{args.lane}' is not a required lane", file=sys.stderr)
        return 2
    if not lane_prompt_meta_path(run_dir, rnum, args.lane).exists():
        print(f"review_runner start: prompt not issued for '{args.lane}'; run next first", file=sys.stderr)
        return 2
    started = {"lane_id": args.lane, "round": rnum, "started_at": now_iso(), "worker": args.worker or ""}
    atomic_write_json(lane_started_path(run_dir, rnum, args.lane), started)
    evt = record_event(
        run_dir, "LANE_STARTED",
        f"→ 开始执行: {args.lane}" + (f" (worker={args.worker})" if args.worker else ""),
        round_num=rnum, phase_id=lp["phase"], lane_id=args.lane, status="RUNNING",
    )
    if args.json:
        print(json.dumps({"ok": True, "event": evt}, ensure_ascii=False, indent=2))
    else:
        print(f"[LOG {short_ts(evt['ts'])}][R{rnum}] {evt['message']}")
    return 0


def cmd_next(args: argparse.Namespace) -> int:
    run_dir = Path(args.run).resolve()
    try:
        manifest, effective_cfg, plan, results = load_run_state(run_dir)
    except (FileNotFoundError, json.JSONDecodeError) as exc:
        print(f"review_runner next: {exc}", file=sys.stderr)
        return 2
    progress = compute_progress(run_dir, manifest, plan, results)
    runner_path = str((EE_ROOT / "scripts" / "review_runner.py").resolve())

    if progress["stale_workspace"]:
        msg = f"Workspace changed since Round {progress['round']} init ({progress['workspace_fingerprint']} -> {progress['live_fingerprint']}). Run `python3 \"{runner_path}\" recheck --run \"{run_dir}\"`."
        if args.json:
            print(json.dumps({"ok": False, "stale_workspace": True, "message": msg}, ensure_ascii=False, indent=2))
        else:
            print(f"review_runner next: {msg}", file=sys.stderr)
        return 2

    if progress["all_complete"]:
        finalize_cmd = f'python3 "{runner_path}" finalize --run "{run_dir}"'
        payload = {"ok": True, "action": "finalize", "progress": f"{progress['total_completed']}/{progress['total_required']}", "finalize_command": finalize_cmd}
        if args.json:
            print(json.dumps(payload, ensure_ascii=False, indent=2))
        else:
            print(render_progress_board(progress))
            print(f"\n[LOG {short_ts()}][R{progress['round']}] ★ 全部必检模块与规则已完成，可执行最终裁决：\n  {finalize_cmd}")
        return 0

    ready = progress["ready_lanes"]
    if args.lane:
        ready = [lp for lp in ready if lp["id"] == args.lane]
        if not ready:
            print(f"review_runner next: lane '{args.lane}' is not currently ready/unlocked", file=sys.stderr)
            return 2

    dispatched: list[dict[str, Any]] = []
    for lp in ready:
        info = issue_prompt_for_lane(run_dir, manifest, effective_cfg, plan, results, lp["id"])
        item = {
            "lane_id": lp["id"],
            "title": lp["title"],
            "owner_skill": lp["owner_skill"],
            "can_parallel": lp["can_parallel"],
            "active_rule_ids": [r["id"] for r in lp.get("active_rules", [])],
            "prompt_token": info["prompt_token"],
            "prompt_path": info["prompt_path"],
            "submit_command": f'python3 "{runner_path}" submit --run "{run_dir}" --lane {lp["id"]} --input -',
            "prompt_text": info["prompt_text"] if args.inline else None,
        }
        if info.get("blind_prompt_path"):
            item["blind_prompt_path"] = info["blind_prompt_path"]
        dispatched.append(item)

    progress = compute_progress(run_dir, manifest, plan, results)
    active_phase = progress["active_phase"]
    can_run_concurrently = len(dispatched) > 1 and all(d["can_parallel"] for d in dispatched)
    eff_dispatch = resolve_dispatch_mode(
        getattr(args, "dispatch", None) or manifest.get("dispatch_mode", "auto"),
        manifest.get("profile", "standard"),
    )
    bundleable = [d for d in dispatched if not d.get("blind_prompt_path")]
    standalone = [d for d in dispatched if d.get("blind_prompt_path")]
    bundle_info: dict[str, Any] | None = None
    if eff_dispatch == "bundle" and len(bundleable) >= 2 and not args.lane:
        rnum = int(manifest["current_round"])
        b_text = stitch_bundle_prompt(run_dir, manifest, effective_cfg, plan, results, bundleable)
        b_path = bundle_prompt_path(run_dir, rnum)
        atomic_write_text(b_path, b_text)
        b_lane_ids = [d["lane_id"] for d in bundleable]
        b_total_rules = sum(len(d["active_rule_ids"]) for d in bundleable)
        record_event(
            run_dir, "BUNDLE_DISPATCHED",
            f"→ 已合批生成单批次 Prompt: {', '.join(b_lane_ids)} ({b_total_rules} 条规则 -> 1 次 AI 质检)",
            round_num=rnum, phase_id=active_phase["id"] if active_phase else None, status="BUNDLE_ISSUED",
            details={"lane_ids": b_lane_ids, "total_rules": b_total_rules, "prompt_path": str(b_path)},
        )
        bundle_info = {
            "lane_ids": b_lane_ids,
            "total_rules": b_total_rules,
            "prompt_path": str(b_path),
            "submit_command": f'python3 "{runner_path}" submit-batch --run "{run_dir}" --input -',
            "prompt_text": b_text if args.inline else None,
        }
        dispatch_directive = (
            f"当前启用单批次合批模式（bundle）：请直接读取合并 Prompt `{b_path}`，"
            f"只读一遍 diff 一次性完成 {', '.join(b_lane_ids)} 共 {len(b_lane_ids)} 个维度（{b_total_rules} 条规则），"
            "然后一次调用 submit-batch 提交全部维度 JSON 数组。"
            + (f"（另需独立执行物理隔离盲测维度: {', '.join(d['lane_id'] for d in standalone)}）" if standalone else "")
        )
        effective_mode_label = "bundle"
    else:
        dispatch_directive = (
            f"当前有 {len(dispatched)} 个就绪维度可并行：必须按「1 维度 = 1 独立只读 subagent」并发派发，"
            "禁止把多个维度塞给同一子 Agent 串行执行；且任一维度完成后可随时 submit，engineering_baseline 落盘后立刻再跑 next 解锁 ui_ux_experience。"
            if can_run_concurrently else ""
        )
        effective_mode_label = "parallel" if can_run_concurrently else "single"

    out = {
        "ok": True,
        "action": "execute_lanes",
        "run_id": progress["run_id"],
        "round": progress["round"],
        "profile": manifest.get("profile", "standard"),
        "dispatch_mode": effective_mode_label,
        "progress": f"{progress['total_completed']}/{progress['total_required']}",
        "rules_progress": f"{progress['total_checked_rules']}/{progress['total_active_rules']}",
        "active_phase": active_phase,
        "can_run_concurrently": can_run_concurrently,
        "dispatch_directive": dispatch_directive,
        "early_stop_available": progress["has_blocking_findings"],
        "ready_lanes": [{k: v for k, v in d.items() if k != "prompt_text" or args.inline} for d in dispatched],
    }
    if bundle_info is not None:
        out["bundle"] = {k: v for k, v in bundle_info.items() if k != "prompt_text" or args.inline}
        out["standalone_lanes"] = [{k: v for k, v in d.items() if k != "prompt_text" or args.inline} for d in standalone]

    if args.json:
        print(json.dumps(out, ensure_ascii=False, indent=2))
    else:
        print(render_progress_board(progress))
        mode_zh = "单批次合批（一次输入一次输出）" if bundle_info else ("可并发派发" if can_run_concurrently else "执行就绪模块")
        print(f"\n[LOG {short_ts()}][R{progress['round']}] → 当前阶段: {active_phase['title']} ({mode_zh})")
        if progress["has_blocking_findings"]:
            print(f'  Early-stop: python3 "{runner_path}" finalize --run "{run_dir}" --early-stop --reason "..."')
        if bundle_info:
            print(f"  ★ 合并批次 Prompt ({len(bundle_info['lane_ids'])} 维度 / {bundle_info['total_rules']} 条规则): {bundle_info['prompt_path']}")
            print(f"    批量提交: {bundle_info['submit_command']}")
        for d in dispatched:
            print(f"  - {d['lane_id']} ({d['title']}) [token={d['prompt_token']}]")
            print(f"    Rules:  {', '.join(d['active_rule_ids'])}")
            print(f"    Prompt: {d['prompt_path']}")
            print(f"    Submit: {d['submit_command']}")
        if args.inline or (len(dispatched) == 1 and not args.emit_prompts):
            if bundle_info:
                print("\n" + "=" * 72)
                print(bundle_info["prompt_text"] or Path(bundle_info["prompt_path"]).read_text(encoding="utf-8"))
            else:
                for d in dispatched:
                    print("\n" + "=" * 72)
                    print(d["prompt_text"] or Path(d["prompt_path"]).read_text(encoding="utf-8"))
    return 0


def cmd_prompt(args: argparse.Namespace) -> int:
    args.inline = True
    args.emit_prompts = False
    args.json = False
    return cmd_next(args)


def cmd_submit(args: argparse.Namespace) -> int:
    run_dir = Path(args.run).resolve()
    try:
        manifest, _, plan, results = load_run_state(run_dir)
    except (FileNotFoundError, json.JSONDecodeError) as exc:
        print(f"review_runner submit: {exc}", file=sys.stderr)
        return 2

    if args.input:
        try:
            raw = sys.stdin.read() if args.input == "-" else Path(args.input).read_text(encoding="utf-8")
            parsed = json.loads(raw)
        except (OSError, json.JSONDecodeError) as exc:
            print(f"review_runner submit: invalid JSON input: {exc}", file=sys.stderr)
            return 2
        if not isinstance(parsed, dict):
            print("review_runner submit: input JSON must be an object", file=sys.stderr)
            return 2
        payload = parsed
    else:
        payload = {
            "lane_id": args.lane,
            "prompt_token": args.token or "",
            "status": args.status,
            "reviewer": args.reviewer or manifest.get("reviewer") or "",
            "summary": args.summary or "",
            "checks": [json.loads(c) for c in (args.check_json or [])],
            "evidence": list(args.evidence or []),
            "commands_run": list(args.cmd_run or []),
            "reason": args.reason or "",
            "findings": [json.loads(f) for f in (args.finding_json or [])],
            "unrun_checks": [json.loads(u) for u in (args.unrun_json or [])],
            "unverified_items": list(args.unverified or []),
            "test_gaps": list(args.test_gap or []),
            "open_questions": list(args.question or []),
            "residual_risks": list(args.risk or []),
            "meta": json.loads(args.meta_json) if args.meta_json else {},
        }

    payload["lane_id"] = args.lane
    if getattr(args, "ux_all_pass", False):
        payload.setdefault("meta", {})
        if isinstance(payload["meta"], dict) and "ux_coverage" not in payload["meta"]:
            payload["meta"]["ux_coverage_preset"] = "all_pass"
    errors = validate_lane_submission(run_dir, manifest, plan, results, args.lane, payload)
    if errors:
        if args.json:
            print(json.dumps({"ok": False, "lane_id": args.lane, "errors": errors}, ensure_ascii=False, indent=2))
        else:
            print(f"review_runner submit: rejected submission for '{args.lane}':", file=sys.stderr)
            for err in errors:
                print(f"  - {err}", file=sys.stderr)
        return 2

    rnum = int(manifest["current_round"])
    prev_progress = compute_progress(run_dir, manifest, plan, results)
    prev_phase_done = {p["id"]: p["complete"] for p in prev_progress["phases"]}

    record = {
        "lane_id": args.lane,
        "round": rnum,
        "head_sha": manifest["head_sha"],
        "verified_head_sha": manifest["head_sha"],
        "workspace_fingerprint": manifest["workspace_fingerprint"],
        "prompt_token": str(payload["prompt_token"]).strip(),
        "status": payload["status"],
        "reviewer": str(payload.get("reviewer", "")).strip(),
        "summary": str(payload.get("summary", "")).strip(),
        "checks": payload["checks"],
        "evidence": [str(e).strip() for e in payload.get("evidence", []) if str(e).strip()],
        "commands_run": [str(c).strip() for c in payload.get("commands_run", []) if str(c).strip()],
        "findings": payload.get("findings", []),
        "open_questions": [str(q).strip() for q in payload.get("open_questions", []) if str(q).strip()],
        "test_gaps": [str(g).strip() for g in payload.get("test_gaps", []) if str(g).strip()],
        "unverified_items": [str(u).strip() for u in payload.get("unverified_items", []) if str(u).strip()],
        "unrun_checks": payload.get("unrun_checks", []),
        "residual_risks": [str(r).strip() for r in payload.get("residual_risks", []) if str(r).strip()],
        "reason": str(payload.get("reason", "")).strip(),
        "meta": payload.get("meta", {}),
        "recorded_at": now_iso(),
    }
    atomic_write_json(lane_result_path(run_dir, rnum, args.lane), record)

    results[args.lane] = record
    progress = compute_progress(run_dir, manifest, plan, results)
    lp = next(x for x in plan["lanes"] if x["id"] == args.lane)

    sym = {"PASS": "✓", "FAIL": "✗", "BLOCKED": "!", "N/A": "-"}[record["status"]]
    pass_cnt = sum(1 for c in record["checks"] if c["status"] == "PASS")
    done_evt = record_event(
        run_dir, "LANE_DONE",
        f"{sym} 模块已完成: {args.lane} [{record['status']}] ({pass_cnt}/{len(record['checks'])} 规则通过, findings={len(record['findings'])}) — {record['summary']}",
        round_num=rnum, phase_id=lp["phase"], lane_id=args.lane, status=record["status"],
        details={"rules_checked": len(record["checks"]), "findings_count": len(record["findings"])},
    )

    milestone_logs = [f"[LOG {short_ts(done_evt['ts'])}][R{rnum}] {done_evt['message']}"]
    for ph in progress["phases"]:
        if ph["id"] == lp["phase"] and ph["complete"] and not prev_phase_done.get(ph["id"], False):
            nxt_hint = f"下一步解锁: {progress['active_phase']['title']}" if progress["active_phase"] else "所有阶段完成，可执行 finalize"
            ph_evt = record_event(
                run_dir, "PHASE_DONE",
                f"★ 阶段已完成: {ph['title']} ({ph['completed_count']}/{ph['required_count']}) -> {nxt_hint}",
                round_num=rnum, phase_id=ph["id"], status="DONE",
            )
            milestone_logs.append(f"[LOG {short_ts(ph_evt['ts'])}][R{rnum}] {ph_evt['message']}")

    runner_path = str((EE_ROOT / "scripts" / "review_runner.py").resolve())
    next_action = "finalize" if progress["all_complete"] else "next"
    next_cmd = f'python3 "{runner_path}" {next_action} --run "{run_dir}"'

    resp = {
        "ok": True,
        "lane_id": args.lane,
        "status": record["status"],
        "rules_checked": len(record["checks"]),
        "progress": f"{progress['total_completed']}/{progress['total_required']}",
        "rules_progress": f"{progress['total_checked_rules']}/{progress['total_active_rules']}",
        "all_complete": progress["all_complete"],
        "milestone_logs": milestone_logs,
        "next_action": next_action,
        "next_command": next_cmd,
    }
    if args.json:
        print(json.dumps(resp, ensure_ascii=False, indent=2))
    else:
        for line in milestone_logs:
            print(line)
        print()
        print(render_progress_board(progress))
        print(f"\nNext step: {next_cmd}")
    return 0


def cmd_finalize(args: argparse.Namespace) -> int:
    run_dir = Path(args.run).resolve()
    try:
        manifest, _, plan, results = load_run_state(run_dir)
    except (FileNotFoundError, json.JSONDecodeError) as exc:
        print(f"review_runner finalize: {exc}", file=sys.stderr)
        return 2

    progress = compute_progress(run_dir, manifest, plan, results)
    if progress["stale_workspace"]:
        msg = "workspace changed since round init; run `recheck` before finalizing"
        if args.json:
            print(json.dumps({"ok": False, "error": msg}, ensure_ascii=False, indent=2))
        else:
            print(f"review_runner finalize: {msg}", file=sys.stderr)
        return 2

    missing_lanes = [lp["id"] for lp in plan["lanes"] if lp["required"] and lp["id"] not in results]
    if missing_lanes:
        if not args.early_stop:
            msg = f"cannot finalize: required lanes incomplete: {', '.join(missing_lanes)}"
            if args.json:
                print(json.dumps({"ok": False, "error": msg, "missing_lanes": missing_lanes}, ensure_ascii=False, indent=2))
            else:
                print(f"review_runner finalize: {msg}", file=sys.stderr)
            return 2
        if not progress["has_blocking_findings"]:
            msg = "--early-stop is only allowed after recording a FAIL lane or P0/P1/blocking finding"
            if args.json:
                print(json.dumps({"ok": False, "error": msg}, ensure_ascii=False, indent=2))
            else:
                print(f"review_runner finalize: {msg}", file=sys.stderr)
            return 2
        if not str(args.reason or "").strip():
            msg = "--early-stop requires --reason"
            if args.json:
                print(json.dumps({"ok": False, "error": msg}, ensure_ascii=False, indent=2))
            else:
                print(f"review_runner finalize: {msg}", file=sys.stderr)
            return 2

    approvals = json.loads(Path(args.approvals).read_text(encoding="utf-8")) if args.approvals else []
    exceptions = json.loads(Path(args.exceptions).read_text(encoding="utf-8")) if args.exceptions else []

    evidence_pkg = build_evidence_package(manifest, plan, results, approvals, exceptions)
    if getattr(args, "ci", None):
        evidence_pkg["ci"] = json.loads(Path(args.ci).read_text(encoding="utf-8"))
    gate_mod = load_gate_check_module()
    shape_errors = gate_mod.validate_shape(evidence_pkg)
    if shape_errors:
        print(f"review_runner finalize: internal evidence package invalid: {shape_errors}", file=sys.stderr)
        return 2
    enforce_gate = manifest["mode"] in ("delivery", "release")
    repo = gate_mod.repo_state(Path(manifest["git_root"])) if enforce_gate and manifest.get("is_git_repo") else None
    gate_result = gate_mod.evaluate(evidence_pkg, repo)

    has_fail = any(
        res["status"] == "FAIL" or any(f.get("severity") in BLOCKING_SEVERITIES for f in res.get("findings", []))
        for res in results.values()
    )
    has_blocked = any(res["status"] == "BLOCKED" for res in results.values())
    screenshot_only = any(res.get("meta", {}).get("material_type") == "screenshot" for res in results.values())

    if has_fail or args.early_stop:
        verdict, verdict_zh, exit_code = "NOT_READY", "还不能交付（存在阻断问题，请按各维度优化建议修复）", 1
    elif has_blocked or screenshot_only or (enforce_gate and not gate_result["releasable"]):
        verdict, verdict_zh, exit_code = "INSUFFICIENT_EVIDENCE", "缺证据没法判断（存在未完成检查或缺少必需审批/独立验收人）", 1
    else:
        verdict, verdict_zh, exit_code = "READY", "可以交付（所有必检维度与逐条规则已有对应版本证据且无阻断问题）", 0

    rnum = int(manifest["current_round"])
    record_event(
        run_dir, "RUN_FINALIZED",
        f"★ 总决完成: {verdict} ({progress['total_completed']}/{progress['total_required']} 维度, {progress['total_checked_rules']}/{progress['total_active_rules']} 规则)"
        + (f" [early-stop: {args.reason}]" if args.early_stop else ""),
        round_num=rnum, status=verdict,
    )

    pkg_path = round_dir(run_dir, rnum) / "evidence-package.json"
    report_path = round_dir(run_dir, rnum) / "report.md"
    html_path = Path(args.html_out).resolve() if getattr(args, "html_out", None) else (round_dir(run_dir, rnum) / "report.html")
    atomic_write_json(pkg_path, evidence_pkg)
    report_text = render_final_report(run_dir, manifest, plan, results, verdict, verdict_zh, gate_result if enforce_gate else None, args.reason if args.early_stop else None)
    atomic_write_text(report_path, report_text)

    events_now = read_events(run_dir)
    html_mod = load_html_renderer_module()
    html_text = html_mod.render_html_report(
        manifest, plan, results, events_now,
        verdict=verdict,
        verdict_zh=verdict_zh,
        gate_result=gate_result if enforce_gate else None,
        early_stop_reason=args.reason if args.early_stop else None,
        run_dir=run_dir,
    )
    atomic_write_text(html_path, html_text)

    metrics_entry = build_metrics_entry(
        manifest, results, events_now, progress, verdict,
        early_stop=bool(args.early_stop),
        founder_interventions=getattr(args, "founder_interventions", None),
        founder_minutes=getattr(args, "founder_minutes", None),
    )
    metrics_entry_path = round_dir(run_dir, rnum) / "metrics_entry.json"
    atomic_write_json(metrics_entry_path, metrics_entry)
    ledger_path: Path | None = None
    if getattr(args, "metrics_ledger", None):
        ledger_path = Path(args.metrics_ledger).resolve()
    else:
        target_evo = Path(manifest["target"]) / ".evolution"
        if target_evo.is_dir():
            ledger_path = target_evo / "metrics.jsonl"
    if ledger_path is not None:
        append_jsonl(ledger_path, metrics_entry)

    if args.json:
        print(json.dumps({
            "ok": True,
            "run_id": manifest["run_id"],
            "round": rnum,
            "verdict": verdict,
            "verdict_zh": verdict_zh,
            "early_stop": bool(args.early_stop),
            "missing_lanes": missing_lanes,
            "rules_checked": progress["total_checked_rules"],
            "rules_active": progress["total_active_rules"],
            "evidence_package_path": str(pkg_path),
            "report_path": str(report_path),
            "report_html_path": str(html_path),
            "progress_log_path": str(run_dir / "progress.log"),
            "metrics_entry_path": str(metrics_entry_path),
            "metrics_ledger_path": str(ledger_path) if ledger_path else None,
            "gate_check": gate_result,
            "report": report_text,
        }, ensure_ascii=False, indent=2))
    else:
        print(report_text)
        print(f"Artifacts saved:\n  HTML:     {html_path}\n  Markdown: {report_path}\n  Evidence: {pkg_path}\n  Log:      {run_dir / 'progress.log'}")
    return exit_code


def _parse_iso_ts(value: str) -> datetime | None:
    if not value:
        return None
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None


def build_metrics_entry(
    manifest: dict[str, Any],
    results: dict[str, dict[str, Any]],
    events: list[dict[str, Any]],
    progress: dict[str, Any],
    verdict: str,
    *,
    early_stop: bool = False,
    founder_interventions: int | None = None,
    founder_minutes: float | None = None,
) -> dict[str, Any]:
    """Build one append-only metrics ledger entry for a finalized review run."""
    rounds = int(manifest.get("current_round", 1))
    reopen_count = sum(1 for ev in events if ev.get("event") == "ROUND_RECHECK")
    sev_counts = {"P0": 0, "P1": 0, "P2": 0, "P3": 0, "other": 0}
    blocking = 0
    for res in results.values():
        for f in res.get("findings", []) or []:
            if not isinstance(f, dict):
                continue
            sev = str(f.get("severity", ""))
            if sev in sev_counts:
                sev_counts[sev] += 1
            elif sev == "blocking":
                sev_counts["P1"] += 1
            else:
                sev_counts["other"] += 1
            if sev in BLOCKING_SEVERITIES:
                blocking += 1

    ts_list = [dt for ev in events if (dt := _parse_iso_ts(str(ev.get("ts", "")))) is not None]
    wall_seconds = round(max(0.0, (ts_list[-1] - ts_list[0]).total_seconds()), 2) if len(ts_list) >= 2 else 0.0

    entry: dict[str, Any] = {
        "schema_version": "1",
        "entry_type": "review_run",
        "recorded_at": now_iso(),
        "run_id": manifest["run_id"],
        "task_id": manifest.get("task_id") or manifest["run_id"],
        "head_sha": manifest.get("head_sha", ""),
        "mode": manifest.get("mode", ""),
        "level": manifest.get("level", ""),
        "profile": manifest.get("profile", ""),
        "dispatch_mode": manifest.get("dispatch_mode", ""),
        "verdict": verdict,
        "rounds": rounds,
        "reopen_count": reopen_count,
        "first_pass": rounds == 1 and verdict == "READY" and not early_stop,
        "early_stop": early_stop,
        "rules_checked": progress.get("total_checked_rules", 0),
        "rules_active": progress.get("total_active_rules", 0),
        "findings_by_severity": sev_counts,
        "blocking_findings": blocking,
        "wall_seconds": wall_seconds,
    }
    if founder_interventions is not None:
        entry["founder_interventions"] = founder_interventions
    if founder_minutes is not None:
        entry["founder_minutes"] = founder_minutes
    return entry


def append_jsonl(path: Path, record: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(record, ensure_ascii=False) + "\n")


def summarize_metrics_ledger(ledger_path: Path, *, enforcers_path: Path | None = None) -> dict[str, Any]:
    """Aggregate an append-only .evolution/metrics.jsonl ledger into EE evolution KPIs."""
    runs: list[dict[str, Any]] = []
    escaped: list[dict[str, Any]] = []
    if ledger_path.is_file():
        for raw in ledger_path.read_text(encoding="utf-8").splitlines():
            if not raw.strip():
                continue
            row = json.loads(raw)
            if row.get("entry_type") == "escaped_defect":
                escaped.append(row)
            else:
                runs.append(row)

    total = len(runs)
    ready = [r for r in runs if r.get("verdict") == "READY"]
    not_ready = [r for r in runs if r.get("verdict") == "NOT_READY"]
    insuff = [r for r in runs if r.get("verdict") == "INSUFFICIENT_EVIDENCE"]
    first_pass = [r for r in runs if r.get("first_pass") is True]
    reopened = [r for r in runs if int(r.get("reopen_count", 0)) > 0]

    sev_totals = {"P0": 0, "P1": 0, "P2": 0, "P3": 0, "other": 0}
    for r in runs:
        for k, v in (r.get("findings_by_severity") or {}).items():
            sev_totals[k if k in sev_totals else "other"] += int(v)

    fi_tracked = [r for r in ready if isinstance(r.get("founder_interventions"), int)]
    autonomous = [r for r in fi_tracked if r["founder_interventions"] == 0]
    fi_total = sum(int(r["founder_interventions"]) for r in runs if isinstance(r.get("founder_interventions"), int))
    fm_total = round(sum(float(r["founder_minutes"]) for r in runs if isinstance(r.get("founder_minutes"), (int, float))), 2)
    escaped_total = sum(int(e.get("count", 1)) for e in escaped)

    summary: dict[str, Any] = {
        "ledger": str(ledger_path),
        "total_runs": total,
        "ready_runs": len(ready),
        "not_ready_runs": len(not_ready),
        "insufficient_evidence_runs": len(insuff),
        "first_pass_runs": len(first_pass),
        "first_pass_acceptance_rate": round(len(first_pass) / total, 4) if total else None,
        "avg_rounds": round(sum(int(r.get("rounds", 1)) for r in runs) / total, 2) if total else None,
        "reopen_rate": round(len(reopened) / total, 4) if total else None,
        "avg_wall_seconds": round(sum(float(r.get("wall_seconds", 0.0)) for r in runs) / total, 2) if total else None,
        "findings_by_severity": sev_totals,
        "founder_interventions_total": fi_total,
        "founder_minutes_total": fm_total,
        "autonomous_delivery_rate": round(len(autonomous) / len(fi_tracked), 4) if fi_tracked else None,
        "escaped_defects_total": escaped_total,
        "escaped_defect_rate": round(escaped_total / len(ready), 4) if ready else None,
    }
    if enforcers_path is not None and enforcers_path.is_file():
        script = EE_ROOT / "scripts" / "correct_check.py"
        if script.is_file():
            spec = importlib.util.spec_from_file_location("ee_correct_check", script)
            if spec and spec.loader:
                mod = importlib.util.module_from_spec(spec)
                spec.loader.exec_module(mod)
                _, stats = mod.validate_enforcers_table(json.loads(enforcers_path.read_text(encoding="utf-8")), source=str(enforcers_path))
                summary["enforcers"] = stats
    return summary


def cmd_metrics(args: argparse.Namespace) -> int:
    ledger = Path(args.ledger).resolve()
    if getattr(args, "record_escaped", None):
        rec = {
            "schema_version": "1",
            "entry_type": "escaped_defect",
            "recorded_at": now_iso(),
            "head_sha": str(args.record_escaped).strip(),
            "count": int(args.count),
            "note": str(args.note or "").strip(),
        }
        append_jsonl(ledger, rec)
        if args.json:
            print(json.dumps({"ok": True, "recorded": rec, "ledger": str(ledger)}, ensure_ascii=False, indent=2))
        else:
            print(f"Recorded {rec['count']} escaped defect(s) for {rec['head_sha']} in {ledger}")
        return 0

    enforcers = Path(args.enforcers).resolve() if getattr(args, "enforcers", None) else None
    summary = summarize_metrics_ledger(ledger, enforcers_path=enforcers)
    if args.json:
        print(json.dumps({"ok": True, **summary}, ensure_ascii=False, indent=2))
    else:
        fp = f"{summary['first_pass_acceptance_rate']:.0%}" if summary["first_pass_acceptance_rate"] is not None else "n/a"
        auto = f"{summary['autonomous_delivery_rate']:.0%}" if summary["autonomous_delivery_rate"] is not None else "n/a"
        print(
            f"Metrics ({summary['total_runs']} runs, {summary['ready_runs']} READY): "
            f"first-pass={fp}, avg_rounds={summary['avg_rounds']}, autonomous={auto}, "
            f"escaped={summary['escaped_defects_total']}, founder_interventions={summary['founder_interventions_total']}"
        )
        if "enforcers" in summary:
            e = summary["enforcers"]
            print(f"Enforcers: {e['enforced_active_rules']}/{e['active_rules']} active rules enforced ({e['enforced_ratio']:.0%})")
    return 0


def cmd_render(args: argparse.Namespace) -> int:
    run_dir = Path(args.run).resolve()
    try:
        manifest, _, plan, results = load_run_state(run_dir)
    except (FileNotFoundError, json.JSONDecodeError) as exc:
        print(f"review_runner render: {exc}", file=sys.stderr)
        return 2
    rnum = int(manifest["current_round"])
    progress = compute_progress(run_dir, manifest, plan, results)
    has_fail = any(
        res["status"] == "FAIL" or any(f.get("severity") in BLOCKING_SEVERITIES for f in res.get("findings", []))
        for res in results.values()
    )
    has_blocked = any(res["status"] == "BLOCKED" for res in results.values())
    screenshot_only = any(res.get("meta", {}).get("material_type") == "screenshot" for res in results.values())
    if not progress["all_complete"]:
        verdict, verdict_zh = "IN_PROGRESS", f"质检进行中（已完成 {progress['total_completed']}/{progress['total_required']} 维度）"
    elif has_fail:
        verdict, verdict_zh = "NOT_READY", "还不能交付（存在阻断问题）"
    elif has_blocked or screenshot_only:
        verdict, verdict_zh = "INSUFFICIENT_EVIDENCE", "缺证据没法判断"
    else:
        verdict, verdict_zh = "READY", "可以交付"

    html_path = Path(args.out).resolve() if args.out else (round_dir(run_dir, rnum) / "report.html")
    html_mod = load_html_renderer_module()
    html_text = html_mod.render_html_report(
        manifest, plan, results, read_events(run_dir),
        verdict=verdict, verdict_zh=verdict_zh, run_dir=run_dir,
    )
    atomic_write_text(html_path, html_text)
    if args.json:
        print(json.dumps({"ok": True, "run_id": manifest["run_id"], "round": rnum, "verdict": verdict, "report_html_path": str(html_path)}, ensure_ascii=False, indent=2))
    else:
        print(f"HTML report rendered: {html_path} ({verdict})")
    return 0


NON_BEHAVIORAL_SUFFIXES = {".md", ".mdx", ".rst", ".txt", ".adoc"}
LINT_CONFIG_PREFIXES = (
    ".eslintrc", "eslint.config", ".prettierrc", "prettier.config", ".stylelintrc", "stylelint.config",
    "ruff.toml", ".ruff.toml", ".flake8", ".editorconfig", ".markdownlint", ".golangci", "biome.json",
)
REQUIREMENT_PATH_TOKENS = ("intent", "acceptance", "requirement", "prd", "specs/", "spec.md", "journey")


def is_non_behavioral_file(path: str) -> bool:
    """Test, doc or lint-config files: changing only these keeps a prior verdict's build equivalent."""
    name = Path(path).name.lower()
    if any(tok in path.lower() for tok in REQUIREMENT_PATH_TOKENS):
        return False
    return is_test_file(path) or Path(path).suffix.lower() in NON_BEHAVIORAL_SUFFIXES or name.startswith(LINT_CONFIG_PREFIXES)


def file_cited(text: str, path: str) -> bool:
    """Conservative citation match: full path, or a distinctive basename (more invalidation is the safe side)."""
    if not text or not path:
        return False
    if path in text:
        return True
    name = Path(path).name
    return len(name) >= 6 and "." in name and name in text


def cited_files(obj: Any, files: list[str]) -> list[str]:
    text = json.dumps(obj, ensure_ascii=False) if not isinstance(obj, str) else obj
    return [f for f in files if file_cited(text, f)]


def _lane_touched_by_files(lane_plan: dict[str, Any], effective_cfg: dict[str, Any], files: list[str]) -> bool:
    """Declarative recheck invalidation based on lane.recheck_policy + file_bucket/patterns."""
    policy = lane_plan.get("recheck_policy") or "on_file_match"
    if policy == "always":
        return True
    if not files:
        return False
    if policy == "on_any_fix":
        return True
    if policy == "on_failure_only":
        return False
    if policy == "on_behavior_change":
        return any(not is_non_behavioral_file(f) for f in files)

    lower = [f.lower() for f in files]
    sp = effective_cfg.get("signal_patterns", DEFAULT_SIGNAL_PATTERNS)
    bucket = lane_plan.get("file_bucket")
    if bucket == "code_files":
        return any(Path(f).suffix.lower() in CODE_EXTENSIONS for f in files)
    if bucket == "react_files":
        return any(Path(f).suffix.lower() in {".tsx", ".jsx", ".ts", ".js"} for f in files)
    if bucket == "ui_files":
        return any(Path(f).suffix.lower() in UI_EXTENSIONS or any(t in strip_monorepo_prefix(lf) for t in ("components/", "pages/", "views/", "ui/", "design.md")) for f, lf in zip(files, lower))
    if bucket == "security_files":
        return any(not is_test_file(f) and any(p in strip_monorepo_prefix(lf) for p in sp.get("security", [])) for f, lf in zip(files, lower))
    if bucket == "arch_dx_ai_files":
        return any(not is_test_file(f) and any(p in strip_monorepo_prefix(lf) for p in sp.get("arch_data", []) + sp.get("dx", []) + sp.get("ai_automation", [])) for f, lf in zip(files, lower))
    if bucket == "security_arch_files":
        return any(not is_test_file(f) and any(p in strip_monorepo_prefix(lf) for p in sp.get("security", []) + sp.get("arch_data", []) + sp.get("dx", []) + sp.get("ai_automation", [])) for f, lf in zip(files, lower))
    if bucket == "release_files":
        return any(any(p in lf for p in sp.get("release", [])) for lf in lower)
    pats = lane_plan.get("trigger_path_patterns") or []
    if pats:
        return any(any(p in lf for p in pats) for lf in lower)
    return True


def plan_pass_inheritance(
    prev: dict[str, Any],
    lane_plan: dict[str, Any],
    effective_cfg: dict[str, Any],
    fix_files: list[str],
    prev_round: int,
) -> dict[str, Any]:
    """Decide which prior PASS checks stay valid at the new head (patch-equivalence, shipping.md-style).

    A PASS check is inherited only when the fix stays inside the failing area (files cited by the prior
    non-PASS checks or findings) or touches only test/doc/lint files, and the check's own evidence does not
    cite any changed file. Anything broader re-verifies the whole lane.
    """
    checks = [c for c in (prev.get("checks") or []) if isinstance(c, dict)]
    prev_pass = [c for c in checks if c.get("status") == "PASS"]
    failing_scope = [c for c in checks if c.get("status") != "PASS"] + list(prev.get("findings") or [])
    verified_head = prev.get("verified_head_sha") or prev.get("head_sha")
    out: dict[str, Any] = {"inherited": [], "dropped": [], "basis": "", "from_round": prev_round, "from_head_sha": verified_head}
    if not prev_pass or not failing_scope:
        out["basis"] = "nothing to inherit (no prior PASS or no failing scope)"
        return out
    in_scope = set(cited_files(failing_scope, fix_files))
    spread = [
        f for f in fix_files
        if f not in in_scope and not is_non_behavioral_file(f) and _lane_touched_by_files(lane_plan, effective_cfg, [f])
    ]
    if spread:
        out["basis"] = "fix spreads beyond the failing area; full lane re-verification: " + ", ".join(spread[:8])
        out["dropped"] = [{"id": c.get("id"), "reason": "fix spread beyond failing area"} for c in prev_pass]
        return out
    out["basis"] = (
        "fix confined to the failing area or test/doc/lint files" if fix_files else "no code change since the verified head"
    )
    for check in prev_pass:
        hits = cited_files(check, fix_files)
        if hits:
            out["dropped"].append({"id": check.get("id"), "reason": "evidence cites changed files: " + ", ".join(hits[:5])})
        else:
            out["inherited"].append(check)
    return out


def cmd_recheck(args: argparse.Namespace) -> int:
    run_dir = Path(args.run).resolve()
    try:
        manifest, effective_cfg, prev_plan, prev_results = load_run_state(run_dir)
    except (FileNotFoundError, json.JSONDecodeError) as exc:
        print(f"review_runner recheck: {exc}", file=sys.stderr)
        return 2

    prev_round = int(manifest["current_round"])
    new_round = prev_round + 1
    prev_head = manifest["head_sha"]

    fix_files: list[str] = []
    if manifest.get("is_git_repo"):
        git_root = Path(manifest["git_root"])
        new_git = parse_git_state(git_root, manifest.get("base_ref"))
        if prev_head and prev_head != "UNCOMMITTED":
            # Exclude merge commits (e.g., `git merge origin/dev`) so upstream noise doesn't force 100% lane reopen
            no_merge = run_git(git_root, ["log", "--no-merges", "--name-only", "--pretty=format:", f"{prev_head}..HEAD"])
            if no_merge.returncode == 0 and no_merge.stdout.strip():
                fix_files.extend(line.strip() for line in no_merge.stdout.splitlines() if line.strip())
            else:
                delta = run_git(git_root, ["diff", "--name-only", prev_head, "HEAD"])
                if delta.returncode == 0:
                    pr_set = set(new_git.get("changed_files") or [])
                    fix_files.extend(line.strip() for line in delta.stdout.splitlines() if line.strip() and (not pr_set or line.strip() in pr_set))
        wt = run_git(git_root, ["diff", "--name-only", "HEAD"])
        if wt.returncode == 0:
            fix_files.extend(line.strip() for line in wt.stdout.splitlines() if line.strip())
        fix_files = sorted(set(fix_files))
        manifest.update({k: new_git[k] for k in ("head_sha", "workspace_fingerprint", "changed_files", "dirty_files", "diff_stats", "pre_probes")})
        manifest["workspace_fingerprint"] = current_repo_fingerprint(manifest)
    else:
        new_label = args.commit or f"{prev_head}-r{new_round}"
        manifest["head_sha"] = new_label
        manifest["workspace_fingerprint"] = f"nogit:{new_label}"

    force_lanes = {s.strip() for s in (args.force_lanes or "").split(",") if s.strip()}
    full_recheck = bool(getattr(args, "full_recheck", False))
    carryover_findings = [{**f, "lane_id": lid} for lid, res in prev_results.items() for f in res.get("findings", [])]

    new_plan = copy.deepcopy(prev_plan)
    carried_forward: list[str] = []
    reopened: list[str] = []
    delta_lanes: list[str] = []
    new_results: dict[str, dict[str, Any]] = {}
    reopen_reasons: dict[str, str] = {}
    for lp in new_plan["lanes"]:
        lid = lp["id"]
        lp.pop("inherited_pass_checks", None)
        lp.pop("inheritance", None)
        if not lp["required"]:
            continue
        prev = prev_results.get(lid)
        evidence_hits = cited_files(prev, fix_files) if prev is not None else []
        if lid in force_lanes:
            reopen_reasons[lid] = "forced"
        elif prev is None:
            reopen_reasons[lid] = "no prior result"
        elif prev["status"] in ("FAIL", "BLOCKED"):
            reopen_reasons[lid] = f"prior status {prev['status']}"
        elif _lane_touched_by_files(lp, effective_cfg, fix_files):
            reopen_reasons[lid] = f"fix touches lane scope ({lp.get('file_bucket') or lp.get('recheck_policy')})"
        elif evidence_hits:
            reopen_reasons[lid] = f"prior evidence cites changed files: {', '.join(evidence_hits[:5])}"
        if lid in reopen_reasons:
            reopened.append(lid)
            if not full_recheck and prev is not None and lp.get("recheck_policy") != "always":
                inheritance = plan_pass_inheritance(prev, lp, effective_cfg, fix_files, prev_round)
                if inheritance["inherited"]:
                    lp["inherited_pass_checks"] = inheritance["inherited"]
                    delta_lanes.append(lid)
                lp["inheritance"] = {k: v for k, v in inheritance.items() if k != "inherited"} | {
                    "inherited_ids": [c["id"] for c in inheritance["inherited"]],
                }
        else:
            verified_head = prev.get("verified_head_sha") or prev.get("head_sha")
            if not fix_files:
                basis = "no code change since the verified head"
            elif all(is_non_behavioral_file(f) for f in fix_files):
                basis = "fix touches only test/doc/lint files: " + ", ".join(fix_files[:8])
            else:
                basis = (
                    f"fix files are outside lane scope ({lp.get('file_bucket') or lp.get('recheck_policy')}) "
                    "and not cited by its evidence"
                )
            carried = {
                **prev,
                "round": new_round,
                "carried_from_round": prev_round,
                "verified_head_sha": verified_head,
                "head_sha": manifest["head_sha"],
                "workspace_fingerprint": manifest["workspace_fingerprint"],
                "carried_from": {
                    "round": prev_round,
                    "head_sha": verified_head,
                    "workspace_fingerprint": prev.get("workspace_fingerprint"),
                    "basis": basis,
                    "fix_files": fix_files,
                },
            }
            atomic_write_json(lane_result_path(run_dir, new_round, lid), carried)
            carried_forward.append(lid)
            new_results[lid] = carried

    manifest["current_round"] = new_round
    atomic_write_json(run_dir / "manifest.json", manifest)
    atomic_write_json(round_dir(run_dir, new_round) / "plan.json", new_plan)
    atomic_write_json(round_dir(run_dir, new_round) / "carryover_findings.json", {"from_round": prev_round, "fix_files": fix_files, "findings": carryover_findings})

    record_event(
        run_dir, "ROUND_RECHECK",
        f"↻ 启动复审 Round {new_round} @ {manifest['head_sha']} — 重开 {len(reopened)} 维度 ({', '.join(reopened)}), 结转 {len(carried_forward)} 维度"
        + (f" [Delta 模式: {', '.join(delta_lanes)}]" if delta_lanes else ""),
        round_num=new_round, status="RECHECK",
        details={"reopened": reopened, "reopen_reasons": reopen_reasons, "carried_forward": carried_forward, "delta_lanes": delta_lanes, "fix_files": fix_files},
    )

    progress = compute_progress(run_dir, manifest, new_plan, new_results)
    runner_path = str((EE_ROOT / "scripts" / "review_runner.py").resolve())
    next_cmd = f'python3 "{runner_path}" next --run "{run_dir}" --emit-prompts'
    out = {
        "ok": True,
        "run_id": manifest["run_id"],
        "round": new_round,
        "head_sha": manifest["head_sha"],
        "workspace_fingerprint": manifest["workspace_fingerprint"],
        "fix_files": fix_files,
        "reopened_lanes": reopened,
        "reopen_reasons": reopen_reasons,
        "carried_forward_lanes": carried_forward,
        "delta_lanes": delta_lanes,
        "carryover_findings_count": len(carryover_findings),
        "next_command": next_cmd,
    }
    if args.json:
        print(json.dumps(out, ensure_ascii=False, indent=2))
    else:
        print(f"[LOG {short_ts()}][R{new_round}] ↻ 增量复审已启动: 重开 {reopened}, 结转 {carried_forward}")
        print()
        print(render_progress_board(progress))
        print(f"\nNext step:\n  {next_cmd}")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Script-driven composable post-development review runner.")
    sub = parser.add_subparsers(dest="action", required=True)

    p_cat = sub.add_parser("catalog", help="List effective phases, modules, and numbered rules (with optional overlays).")
    p_cat.add_argument("--target", default=None, help="Optional project path to auto-discover .evolution overlays.")
    p_cat.add_argument("--overlay", action="append", help="Overlay JSON path (repeatable).")
    p_cat.add_argument("--no-auto-overlays", action="store_true")
    p_cat.add_argument("--enable-lane", action="append")
    p_cat.add_argument("--disable-lane", action="append")
    p_cat.add_argument("--phase", default=None)
    p_cat.add_argument("--lane", default=None)
    p_cat.add_argument("--json", action="store_true")

    p_init = sub.add_parser("init", help="Inspect target repo/diff, compose overlays, and initialize a review run.")
    p_init.add_argument("--target", default=".")
    p_init.add_argument("--base", default=None)
    p_init.add_argument("--mode", choices=VALID_MODES, default="pr")
    p_init.add_argument("--profile", choices=VALID_PROFILES, default="auto", help="Review depth profile: auto (default), fast (small PR <=250 lines), standard, or full.")
    p_init.add_argument("--dispatch", choices=VALID_DISPATCH_MODES, default="auto", help="AI execution dispatch: auto (bundle for fast/standard, parallel for full), bundle (single-shot batch), or parallel (1 subagent per lane).")
    p_init.add_argument("--project-type", action="append", choices=VALID_PROJECT_TYPES, default=None, help="Override detected project/tech-stack archetype (repeatable, e.g. --project-type desktop_app --project-type ai_agent).")
    p_init.add_argument("--full-prompts", action="store_true", help="Inline full reference manuals into prompts instead of pointer-first slim prompts.")
    p_init.add_argument("--draft", action="store_true", help="Mark PR as Draft to emit Stage 0 fast-fail advisory.")
    p_init.add_argument("--level", choices=VALID_LEVELS, default="L1")
    p_init.add_argument("--material", choices=VALID_MATERIALS, default="auto")
    p_init.add_argument("--overlay", action="append", help="Dynamic review overlay JSON path (repeatable).")
    p_init.add_argument("--no-auto-overlays", action="store_true", help="Ignore .evolution/ and EE_PRIVATE_ASSETS overlays.")
    p_init.add_argument("--enable-lane", action="append", help="Force-enable a lane ID for this run.")
    p_init.add_argument("--disable-lane", action="append", help="Disable an optional lane: <lane_id>:<reason>.")
    p_init.add_argument("--ui-interactive", action="store_true")
    p_init.add_argument("--no-ui-interactive", action="store_true")
    p_init.add_argument("--journey", action="store_true", help="Force-enable User Journey / Product Cognition review (RV-BIZ-05 & RV-UI-05).")
    p_init.add_argument("--no-journey", action="store_true", help="Explicitly disable User Journey review for pure copy/visual tweaks.")
    p_init.add_argument("--has-release", action="store_true")
    p_init.add_argument("--task-id", default=None)
    p_init.add_argument("--dri", default=None)
    p_init.add_argument("--reviewer", default=None)
    p_init.add_argument("--intent-card", default=None)
    p_init.add_argument("--target-url", default=None, help="Runnable UI entry URL; activates UI review when material is auto.")
    p_init.add_argument("--files", default=None)
    p_init.add_argument("--commit", default=None)
    p_init.add_argument("--run-id", default=None)
    p_init.add_argument("--state-dir", default=None)
    p_init.add_argument("--json", action="store_true")

    p_status = sub.add_parser("status", help="Show live visual progress board for phases, modules, and rules.")
    p_status.add_argument("--run", required=True)
    p_status.add_argument("--json", action="store_true")

    p_log = sub.add_parser("log", help="Show chronological process log timeline and current progress board.")
    p_log.add_argument("--run", required=True)
    p_log.add_argument("--tail", type=int, default=0, help="Show last N events (0 = all).")
    p_log.add_argument("--json", action="store_true")

    p_start = sub.add_parser("start", help="Mark a dispatched lane as RUNNING in the process log.")
    p_start.add_argument("--run", required=True)
    p_start.add_argument("--lane", required=True)
    p_start.add_argument("--worker", default=None, help="Optional worker/subagent identifier.")
    p_start.add_argument("--json", action="store_true")

    p_next = sub.add_parser("next", help="Unlock ready lanes and dynamically stitch itemized prompts.")
    p_next.add_argument("--run", required=True)
    p_next.add_argument("--lane", default=None)
    p_next.add_argument("--dispatch", choices=VALID_DISPATCH_MODES, default=None, help="Override dispatch mode (bundle or parallel) for this next call.")
    p_next.add_argument("--emit-prompts", action="store_true")
    p_next.add_argument("--inline", action="store_true")
    p_next.add_argument("--json", action="store_true")

    p_prompt = sub.add_parser("prompt", help="Print the dynamically stitched prompt for one ready lane.")
    p_prompt.add_argument("--run", required=True)
    p_prompt.add_argument("--lane", required=True)

    p_submit = sub.add_parser("submit", help="Validate per-rule checks[], record lane result, and emit milestone logs.")
    p_submit.add_argument("--run", required=True)
    p_submit.add_argument("--lane", required=True)
    p_submit.add_argument("--input", default=None)
    p_submit.add_argument("--token", default=None)
    p_submit.add_argument("--status", choices=VALID_LANE_STATUSES, default=None)
    p_submit.add_argument("--reviewer", default=None)
    p_submit.add_argument("--summary", default=None)
    p_submit.add_argument("--reason", default=None)
    p_submit.add_argument("--check-json", action="append")
    p_submit.add_argument("--evidence", action="append")
    p_submit.add_argument("--command", dest="cmd_run", action="append")
    p_submit.add_argument("--finding-json", action="append")
    p_submit.add_argument("--unrun-json", action="append")
    p_submit.add_argument("--unverified", action="append")
    p_submit.add_argument("--test-gap", action="append")
    p_submit.add_argument("--question", action="append")
    p_submit.add_argument("--risk", action="append")
    p_submit.add_argument("--meta-json", default=None)
    p_submit.add_argument("--ux-all-pass", action="store_true", help="Shortcut: auto-expand 14-group 70-rule meta.ux_coverage as all-pass (combinable with meta.ux_overrides).")
    p_submit.add_argument("--json", action="store_true")

    p_sbatch = sub.add_parser("submit-batch", help="Atomically validate and submit multiple lane results in a single CLI call.")
    p_sbatch.add_argument("--run", required=True)
    p_sbatch.add_argument("--input", required=True, help="JSON file or '-' containing {'submissions': [{'lane_id': ..., ...}]}.")
    p_sbatch.add_argument("--json", action="store_true")

    p_fin = sub.add_parser("finalize", help="Verify all lanes/rules, run gate_check, and emit HTML + Markdown report.")
    p_fin.add_argument("--run", required=True)
    p_fin.add_argument("--early-stop", action="store_true")
    p_fin.add_argument("--reason", default=None)
    p_fin.add_argument("--approvals", default=None)
    p_fin.add_argument("--exceptions", default=None)
    p_fin.add_argument("--ci", default=None, help="JSON file with the CI result for this head: {head_sha, conclusion, run_id|url}.")
    p_fin.add_argument("--metrics-ledger", default=None, help="Append finalized run metrics JSONL to this path (auto-uses <target>/.evolution/metrics.jsonl if .evolution/ exists).")
    p_fin.add_argument("--founder-interventions", type=int, default=None, help="Optional count of founder interventions for this delivery.")
    p_fin.add_argument("--founder-minutes", type=float, default=None, help="Optional founder minutes spent on this delivery.")
    p_fin.add_argument("--html-out", default=None, help="Optional custom output path for report.html.")
    p_fin.add_argument("--json", action="store_true")

    p_met = sub.add_parser("metrics", help="Aggregate an .evolution/metrics.jsonl ledger or record an escaped defect.")
    p_met.add_argument("--ledger", required=True, help="Path to metrics.jsonl ledger.")
    p_met.add_argument("--enforcers", default=None, help="Optional Rule -> Enforcer JSON table to include enforced_ratio.")
    p_met.add_argument("--record-escaped", default=None, help="Record an escaped defect linked to a previously passed head_sha.")
    p_met.add_argument("--count", type=int, default=1, help="Number of escaped defects (with --record-escaped).")
    p_met.add_argument("--note", default=None, help="Short description of the escaped defect.")
    p_met.add_argument("--json", action="store_true")

    p_ren = sub.add_parser("render", help="Render HTML visual report (supports in-progress live snapshot or final).")
    p_ren.add_argument("--run", required=True)
    p_ren.add_argument("--out", default=None, help="Optional custom output path for report.html.")
    p_ren.add_argument("--json", action="store_true")

    p_re = sub.add_parser("recheck", help="Start next incremental review round after fixes (Delta mode by default).")
    p_re.add_argument("--run", required=True)
    p_re.add_argument("--force-lanes", default=None)
    p_re.add_argument("--full-recheck", action="store_true", help="Re-check every active rule instead of inheriting previously passed rules.")
    p_re.add_argument("--commit", default=None)
    p_re.add_argument("--json", action="store_true")

    return parser


def cmd_submit_batch(args: argparse.Namespace) -> int:
    run_dir = Path(args.run).resolve()
    try:
        raw = sys.stdin.read() if args.input == "-" else Path(args.input).read_text(encoding="utf-8")
        parsed = json.loads(raw)
    except (OSError, json.JSONDecodeError) as exc:
        print(f"review_runner submit-batch: invalid JSON input: {exc}", file=sys.stderr)
        return 2
    subs = parsed.get("submissions") if isinstance(parsed, dict) else parsed
    if not isinstance(subs, list) or not subs:
        print("review_runner submit-batch: input must contain a non-empty 'submissions' list", file=sys.stderr)
        return 2
    results_out: list[dict[str, Any]] = []
    any_error = False
    for item in subs:
        if not isinstance(item, dict) or not str(item.get("lane_id", "")).strip():
            results_out.append({"ok": False, "errors": ["each submission item requires a non-empty lane_id"]})
            any_error = True
            continue
        lid = str(item["lane_id"]).strip()
        sub_args = argparse.Namespace(
            run=str(run_dir), lane=lid, input=None, token=None, status=None, reviewer=None, summary=None,
            reason=None, check_json=None, evidence=None, cmd_run=None, finding_json=None, unrun_json=None,
            unverified=None, test_gap=None, question=None, risk=None, meta_json=None, ux_all_pass=False, json=True,
        )
        # Validate and persist directly via stdin capture
        buf = io.StringIO()
        err_buf = io.StringIO()
        old_in = sys.stdin
        sys.stdin = io.StringIO(json.dumps(item, ensure_ascii=False))
        sub_args.input = "-"
        try:
            from contextlib import redirect_stdout, redirect_stderr
            with redirect_stdout(buf), redirect_stderr(err_buf):
                rc = cmd_submit(sub_args)
        finally:
            sys.stdin = old_in
        parsed_resp = json.loads(buf.getvalue()) if buf.getvalue().strip() else {"ok": False, "lane_id": lid, "errors": [err_buf.getvalue().strip()]}
        results_out.append(parsed_resp)
        if rc != 0:
            any_error = True
    if args.json:
        print(json.dumps({"ok": not any_error, "count": len(results_out), "results": results_out}, ensure_ascii=False, indent=2))
    else:
        for r in results_out:
            print(f"{'✓' if r.get('ok') else '✗'} {r.get('lane_id')}: {r.get('status') or r.get('errors')}")
    return 2 if any_error else 0


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    dispatch = {
        "catalog": cmd_catalog,
        "init": cmd_init,
        "status": cmd_status,
        "log": cmd_log,
        "start": cmd_start,
        "next": cmd_next,
        "prompt": cmd_prompt,
        "submit": cmd_submit,
        "submit-batch": cmd_submit_batch,
        "finalize": cmd_finalize,
        "metrics": cmd_metrics,
        "render": cmd_render,
        "recheck": cmd_recheck,
    }
    return dispatch[args.action](args)


if __name__ == "__main__":
    raise SystemExit(main())
