#!/usr/bin/env python3
"""Validate the Engineering Everything package before install or release."""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path


SKILL_NAME = "engineering-everything"
USING_SKILL_NAME = "using-engineering-everything"
OLD_SKILL_NAMES = ["software-dev-workflow", "cto-copilot-skill"]
MAX_SKILL_LINES = 200
BASE_LIBRARY_SKILLS = {
    SKILL_NAME,
    USING_SKILL_NAME,
}


@dataclass
class Finding:
    level: str
    message: str


def repo_root() -> Path:
    package = Path(__file__).resolve().parents[1]
    if package.parent.name == "skills" and package.parent.parent.name in {".agents", ".codex"}:
        return package.parent
    if (package / "README.md").exists():
        return package
    return package.parent


def skill_dir(root: Path) -> Path:
    if (root / ".codex-plugin/plugin.json").exists():
        return root
    return root / SKILL_NAME


def is_installed_layout(root: Path, package: Path) -> bool:
    return (
        package.parent == root
        and root.name == "skills"
        and root.parent.name in {".agents", ".codex"}
    )


def read_text(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def parse_frontmatter(text: str) -> dict[str, str]:
    if not text.startswith("---\n"):
        return {}
    end = text.find("\n---\n", 4)
    if end == -1:
        return {}
    result: dict[str, str] = {}
    for line in text[4:end].splitlines():
        if ":" not in line:
            continue
        key, value = line.split(":", 1)
        result[key.strip()] = value.strip().strip('"')
    return result


def parse_yaml_scalar(text: str, key: str) -> str | None:
    pattern = re.compile(rf"^{re.escape(key)}:\s*(.+)$", re.MULTILINE)
    match = pattern.search(text)
    if not match:
        return None
    return match.group(1).strip().strip('"')


def parse_inline_strings(block: str, key: str) -> list[str]:
    match = re.search(rf"^\s+{re.escape(key)}:\s*\[(.*?)\]\s*$", block, re.MULTILINE)
    if not match:
        return []
    return re.findall(r'"([^"]+)"', match.group(1))


def parse_route_scalar(block: str, key: str) -> str | None:
    match = re.search(rf"^\s+{re.escape(key)}:\s*([^\s#]+)\s*$", block, re.MULTILINE)
    if not match:
        return None
    return match.group(1).strip().strip('"')


def add(findings: list[Finding], level: str, message: str) -> None:
    findings.append(Finding(level, message))


def safe_relative(path: Path, root: Path) -> str:
    try:
        return str(path.relative_to(root))
    except ValueError:
        return str(path)


def skill_packages(package: Path) -> list[Path]:
    skills_dir = package / "skills"
    if not skills_dir.exists():
        return []
    return [path for path in sorted(skills_dir.iterdir()) if (path / "SKILL.md").exists()]


def markdown_files(package: Path) -> list[Path]:
    files: list[Path] = []
    if (package / "docs").exists():
        files.extend(sorted((package / "docs").glob("**/*.md")))
    if (package / "references").exists():
        files.extend(sorted((package / "references").glob("*.md")))
    for skill_package in skill_packages(package):
        for path in [skill_package / "SKILL.md", *sorted((skill_package / "references").glob("*.md"))]:
            if path.exists():
                files.append(path)
    return files


def reference_base(path: Path, package: Path) -> Path:
    relative = path.relative_to(package)
    if relative.parts and relative.parts[0] == "skills" and len(relative.parts) >= 2:
        return package / relative.parts[0] / relative.parts[1]
    return package


def check_required_files(root: Path, package: Path, findings: list[Finding]) -> None:
    required = [
        package / ".codex-plugin/plugin.json",
        package / "skills/engineering-everything/SKILL.md",
        package / "skills/using-engineering-everything/SKILL.md",
        package / "skills/engineering-project-inheritance/SKILL.md",
        package / "skills/engineering-project-inheritance/references/inheriting-projects.md",
        package / "agents/openai.yaml",
        package / "scripts/install.py",
        package / "scripts/skill_doctor.py",
        package / "scripts/sync_references.py",
        package / "scripts/eval_scenarios.py",
        package / "scripts/lesson.py",
        package / "scripts/self_evolve.py",
        package / "schemas/lesson.schema.json",
        package / "schemas/pattern.schema.json",
        package / "data/routes.yaml",
        package / "data/reference_distribution.yaml",
        package / "data/review_roles.yaml",
        package / "data/validation_commands.yaml",
        package / "docs/testing.md",
        package / "references/engineering-scenarios.md",
        package / "references/engineering-scenario-map.md",
        package / "references/output-contracts.md",
        package / "references/route-contract.md",
        package / "references/codex-tools.md",
        package / "references/psps-framework.md",
        package / "references/refactoring-rules.md",
        package / "references/self-evolution-harness.md",
    ]
    required.extend(sorted((package / "evals/scenarios").glob("*.md")))
    required.extend(
        [
            package / "evals/scenarios/route-before-building.md",
            package / "evals/scenarios/no-spec-no-architecture.md",
            package / "evals/scenarios/no-validation-no-refactor.md",
            package / "evals/scenarios/dissatisfaction-issue-first.md",
            package / "evals/scenarios/review-findings-first.md",
            package / "evals/scenarios/session-resume.md",
            package / "evals/scenarios/task-switch-reroute.md",
        ]
    )
    if not is_installed_layout(root, package):
        required.insert(0, root / "README.md")
    for path in required:
        if not path.exists():
            add(findings, "error", f"missing required file: {path.relative_to(root)}")


def check_skill_metadata(root: Path, package: Path, findings: list[Finding]) -> str | None:
    root_skill = package / "SKILL.md"
    if root_skill.exists():
        add(findings, "error", "root SKILL.md must not exist; runtime skills live under skills/")
    return plugin_manifest_version(package, findings)


def plugin_manifest_version(package: Path, findings: list[Finding]) -> str | None:
    path = package / ".codex-plugin/plugin.json"
    if not path.exists():
        add(findings, "error", "missing .codex-plugin/plugin.json")
        return None
    try:
        manifest = json.loads(read_text(path))
    except json.JSONDecodeError as exc:
        add(findings, "error", f"invalid plugin manifest: {exc}")
        return None
    version = manifest.get("version")
    if not version or not re.match(r"^\d+\.\d+\.\d+$", str(version)):
        add(findings, "error", ".codex-plugin/plugin.json version must be semver-like, for example 0.12.0")
        return None
    return str(version)


def check_one_skill_metadata(
    root: Path,
    package: Path,
    expected_name: str,
    findings: list[Finding],
) -> str | None:
    path = package / "SKILL.md"
    if not path.exists():
        return None
    text = read_text(path)
    frontmatter = parse_frontmatter(text)
    version = frontmatter.get("version")
    if frontmatter.get("name") != expected_name:
        add(findings, "error", f"{safe_relative(path, root)} name must be {expected_name}")
    description = frontmatter.get("description")
    if not description:
        add(findings, "error", f"{safe_relative(path, root)} missing description")
    elif len(description) > 1024:
        add(findings, "error", f"{safe_relative(path, root)} description exceeds 1024 characters")
    elif not description.startswith("Use when"):
        add(findings, "warning", f"{safe_relative(path, root)} description should start with 'Use when'")
    if not version or not re.match(r"^\d+\.\d+\.\d+$", version):
        add(findings, "error", f"{safe_relative(path, root)} version must be semver-like, for example 0.9.0")
    line_count = len(text.splitlines())
    if line_count > MAX_SKILL_LINES:
        add(findings, "error", f"{safe_relative(path, root)} has {line_count} lines; soft limit is {MAX_SKILL_LINES}")
    if expected_name == SKILL_NAME and "references/output-contracts.md" not in text and "工程路由:" not in text:
        add(findings, "error", f"{safe_relative(path, root)} must reference the engineering output contract")
    return version


def check_plugin_manifest(root: Path, package: Path, version: str | None, findings: list[Finding]) -> None:
    path = package / ".codex-plugin/plugin.json"
    if not path.exists():
        add(findings, "error", "missing .codex-plugin/plugin.json")
        return
    try:
        manifest = json.loads(read_text(path))
    except json.JSONDecodeError as exc:
        add(findings, "error", f"invalid plugin manifest: {exc}")
        return
    if manifest.get("name") != SKILL_NAME:
        add(findings, "error", f".codex-plugin/plugin.json name must be {SKILL_NAME}")
    if version and manifest.get("version") != version:
        add(findings, "error", f".codex-plugin/plugin.json version {manifest.get('version')} != package version {version}")
    if manifest.get("skills") != "./skills/":
        add(findings, "error", ".codex-plugin/plugin.json skills must be ./skills/")


def check_skill_library(root: Path, package: Path, version: str | None, findings: list[Finding]) -> None:
    packages = skill_packages(package)
    names = [path.name for path in packages]
    required_skills = BASE_LIBRARY_SKILLS | route_skill_names(package)
    for required in sorted(required_skills - set(names)):
        add(findings, "error", f"missing library skill: skills/{required}/SKILL.md")
    if len(names) != len(set(names)):
        add(findings, "error", "duplicate skill package names in skills/")
    for skill_package in packages:
        skill_version = check_one_skill_metadata(root, skill_package, skill_package.name, findings)
        if version and skill_version and skill_version != version:
            add(
                findings,
                "error",
                f"{safe_relative(skill_package / 'SKILL.md', root)} version {skill_version} != plugin package version {version}",
            )
        if skill_package.name not in (SKILL_NAME, USING_SKILL_NAME) and not list((skill_package / "references").glob("*.md")):
            add(
                findings,
                "error",
                f"{safe_relative(skill_package, root)} must include self-contained references/*.md",
            )


def check_agent_manifest(package: Path, version: str | None, findings: list[Finding]) -> None:
    path = package / "agents/openai.yaml"
    if not path.exists():
        return
    text = read_text(path)
    if parse_yaml_scalar(text, "skill") != SKILL_NAME:
        add(findings, "error", f"agents/openai.yaml skill must be {SKILL_NAME}")
    manifest_version = parse_yaml_scalar(text, "version")
    if version and manifest_version != version:
        add(findings, "error", f"agents/openai.yaml version {manifest_version} != plugin package version {version}")
    if f"${SKILL_NAME}" not in text and f"${USING_SKILL_NAME}" not in text:
        add(findings, "error", "agents/openai.yaml default_prompt must use the bootloader or direct router trigger")


def check_readme(root: Path, version: str | None, findings: list[Finding]) -> None:
    path = root / "README.md"
    if not path.exists():
        return
    text = read_text(path)
    required = [
        f"${USING_SKILL_NAME}",
        f"${SKILL_NAME}",
        f"~/.codex/skills/{USING_SKILL_NAME}",
        f"~/.codex/skills/{SKILL_NAME}",
        f"~/.agents/skills/{USING_SKILL_NAME}",
        f"~/.agents/skills/{SKILL_NAME}",
        "~/.codex/skills/engineering-project-inheritance",
        "~/.agents/skills/engineering-project-inheritance",
        ".codex-plugin/plugin.json",
        '"skills": "./skills/"',
        "skills/engineering-everything/SKILL.md",
        "skills/using-engineering-everything/SKILL.md",
        "skills/engineering-project-inheritance/SKILL.md",
        "python3 scripts/install.py",
        "python3 scripts/install.py list",
        "scripts/sync_references.py",
        "scripts/eval_scenarios.py",
        "docs/testing.md",
        "scripts/self_evolve.py",
        "references/psps-framework.md",
        "references/refactoring-rules.md",
        "references/output-contracts.md",
        "references/self-evolution-harness.md",
    ]
    for needle in required:
        if needle not in text:
            add(findings, "error", f"README.md missing {needle}")
    if version:
        current_version_mentions = re.findall(r"当前版本：`([^`]+)`", text)
        if not current_version_mentions:
            add(findings, "warning", f"README.md does not mention current version {version}")
        for mentioned_version in current_version_mentions:
            if mentioned_version != version:
                add(
                    findings,
                    "error",
                    f"README.md current version {mentioned_version} != plugin package version {version}",
                )
    for old_name in OLD_SKILL_NAMES:
        forbidden = [
            f"${old_name}",
            f"~/.codex/skills/{old_name}",
            f"~/.agents/skills/{old_name}",
        ]
        for needle in forbidden:
            if needle in text:
                add(findings, "error", f"README.md still contains old install/trigger string {needle}")


def check_markdown(package: Path, findings: list[Finding]) -> None:
    for path in markdown_files(package):
        text = read_text(path)
        if text.count("```") % 2:
            add(findings, "error", f"unbalanced fenced code block: {safe_relative(path, package.parent)}")


def check_reference_links(package: Path, findings: list[Finding]) -> None:
    for path in markdown_files(package):
        text = read_text(path)
        for match in re.finditer(r"`(references/[^`]+?\.md)`", text):
            base = reference_base(path, package)
            target = base / match.group(1)
            if not target.exists():
                add(
                    findings,
                    "error",
                    f"missing referenced file {match.group(1)} from {safe_relative(path, package.parent)}",
                )


def parse_route_blocks(text: str) -> dict[str, str]:
    matches = list(re.finditer(r"^  - id:\s*([a-z0-9-]+)\s*$", text, re.MULTILINE))
    blocks: dict[str, str] = {}
    for index, match in enumerate(matches):
        end = matches[index + 1].start() if index + 1 < len(matches) else len(text)
        blocks[match.group(1)] = text[match.start() : end]
    return blocks


def route_skill_names(package: Path) -> set[str]:
    path = package / "data/routes.yaml"
    if not path.exists():
        return set()
    skills = re.findall(r"^\s+skill:\s*([a-z0-9-]+)\s*$", read_text(path), re.MULTILINE)
    return set(skills)


def eval_scenario_ids(package: Path) -> set[str]:
    scenarios_dir = package / "evals/scenarios"
    return {path.stem for path in scenarios_dir.glob("*.md")} if scenarios_dir.exists() else set()


def parse_aliases(block: str) -> list[str]:
    return parse_inline_strings(block, "aliases")


def check_route_seeds(package: Path, findings: list[Finding]) -> None:
    path = package / "data/routes.yaml"
    if not path.exists():
        return
    text = read_text(path)
    blocks = parse_route_blocks(text)
    required_routes = {
        "product",
        "architecture",
        "inherit",
        "execution-plan",
        "build",
        "refactor",
        "review-release",
        "learn",
        "automation",
        "talent",
        "onboarding",
        "organization-system",
        "project-ops",
        "non-software-development",
    }
    required_aliases = {
        "talent": {"/interview", "/hire", "/scorecard"},
        "automation": {"/automation", "/rpa", "/ocr", "/llm"},
        "refactor": {"/refactor", "/cleanup", "/modularize"},
        "onboarding": {"/onboard", "/training", "/bootcamp"},
        "organization-system": {"/org", "/company", "/sop"},
        "project-ops": {"/estimate", "/wbs", "/project"},
        "non-software-development": {"/artifact", "/nonsoftware", "/workspace"},
    }
    for route_id in sorted(required_routes - set(blocks)):
        add(findings, "error", f"data/routes.yaml missing required route: {route_id}")

    alias_owner: dict[str, str] = {}
    scenario_ids = eval_scenario_ids(package)
    route_ids = set(blocks)
    required_contract_fields = [
        "priority",
        "direct_call_allowed",
        "aliases",
        "signals",
        "fuzzy_examples",
        "stages",
        "references",
        "conflicts",
        "fallback",
        "handoff_to",
        "eval_cases",
    ]
    for route_id, block in blocks.items():
        for field in required_contract_fields:
            if re.search(rf"^\s+{re.escape(field)}:", block, re.MULTILINE) is None:
                add(findings, "error", f"route {route_id} missing contract field: {field}")
        priority = parse_route_scalar(block, "priority")
        if priority is not None and not priority.isdigit():
            add(findings, "error", f"route {route_id} priority must be an integer")
        direct_call = parse_route_scalar(block, "direct_call_allowed")
        if direct_call is not None and direct_call not in {"true", "false"}:
            add(findings, "error", f"route {route_id} direct_call_allowed must be true or false")
        fallback = parse_route_scalar(block, "fallback")
        if fallback and fallback not in route_ids:
            add(findings, "error", f"route {route_id} fallback points to unknown route: {fallback}")
        for key in ["conflicts", "handoff_to"]:
            for linked_route in parse_inline_strings(block, key):
                if linked_route not in route_ids:
                    add(findings, "error", f"route {route_id} {key} points to unknown route: {linked_route}")
        eval_cases = parse_inline_strings(block, "eval_cases")
        if not eval_cases:
            add(findings, "error", f"route {route_id} must define eval_cases")
        for eval_case in eval_cases:
            if eval_case not in scenario_ids:
                add(findings, "error", f"route {route_id} eval_case points to missing scenario: {eval_case}")
        aliases = parse_aliases(block)
        if not aliases:
            add(findings, "error", f"route {route_id} must define slash aliases")
        if "fuzzy_examples:" not in block:
            add(findings, "error", f"route {route_id} must define fuzzy_examples")
        if "signals:" not in block:
            add(findings, "error", f"route {route_id} must define signals")
        for alias in aliases:
            if not alias.startswith("/"):
                add(findings, "error", f"route {route_id} alias must start with /: {alias}")
            if alias in alias_owner:
                add(findings, "error", f"alias {alias} duplicated in routes {alias_owner[alias]} and {route_id}")
            alias_owner[alias] = route_id
        missing_aliases = required_aliases.get(route_id, set()) - set(aliases)
        if missing_aliases:
            add(findings, "error", f"route {route_id} missing aliases: {', '.join(sorted(missing_aliases))}")
        route_references = re.findall(r"^\s+-\s+((?:references|skills)/[^\s#]+\.md)\s*$", block, re.MULTILINE)
        for reference in route_references:
            if not (package / reference).exists():
                add(findings, "error", f"route {route_id} references missing file: {reference}")
        skill_match = re.search(r"^\s+skill:\s*([a-z0-9-]+)\s*$", block, re.MULTILINE)
        if skill_match:
            skill_name = skill_match.group(1)
            if not (package / "skills" / skill_name / "SKILL.md").exists():
                add(findings, "error", f"route {route_id} points to missing skill: {skill_name}")
            expected_prefix = f"skills/{skill_name}/references/"
            for reference in route_references:
                if reference.startswith("references/"):
                    add(findings, "error", f"route {route_id} still references root reference: {reference}")
                elif not reference.startswith(expected_prefix):
                    add(
                        findings,
                        "error",
                        f"route {route_id} reference {reference} must live under {expected_prefix}",
                    )


def run_local_gate(package: Path, command: list[str], label: str, findings: list[Finding]) -> None:
    if not (package / command[0]).exists():
        add(findings, "error", f"{label} script missing: {command[0]}")
        return
    proc = subprocess.run(
        [sys.executable, *command],
        cwd=package,
        capture_output=True,
        text=True,
        check=False,
    )
    if proc.returncode:
        output = (proc.stdout + proc.stderr).strip().splitlines()
        detail = output[0] if output else f"exit code {proc.returncode}"
        add(findings, "error", f"{label} failed: {detail}")


def check_contract_gates(package: Path, findings: list[Finding]) -> None:
    run_local_gate(package, ["scripts/sync_references.py", "--check", "--json"], "reference distribution gate", findings)
    run_local_gate(package, ["scripts/eval_scenarios.py", "validate", "--json"], "eval scenario gate", findings)


def check_old_names(root: Path, package: Path, findings: list[Finding]) -> None:
    allow = {
        root / ".git",
    }
    del allow
    paths = [
        root / "README.md",
        package / "agents/openai.yaml",
        package / ".codex-plugin/plugin.json",
        *[skill_package / "SKILL.md" for skill_package in skill_packages(package)],
    ]
    for path in paths:
        if not path.exists():
            continue
        text = read_text(path)
        for old_name in OLD_SKILL_NAMES:
            if old_name in text:
                add(findings, "error", f"old skill name {old_name} remains in {path.relative_to(root)}")


def check_json_schemas(package: Path, findings: list[Finding]) -> None:
    for path in sorted((package / "schemas").glob("*.json")):
        try:
            json.loads(read_text(path))
        except json.JSONDecodeError as exc:
            add(findings, "error", f"invalid JSON schema {path.relative_to(package.parent)}: {exc}")


def check_self_evolution_harness(package: Path, findings: list[Finding]) -> None:
    skill_paths = [
        package / "skills" / SKILL_NAME / "SKILL.md",
    ]
    routes_path = package / "data/routes.yaml"
    for skill_path in skill_paths:
        if not skill_path.exists():
            continue
        skill_text = read_text(skill_path)
        for needle in ["scripts/self_evolve.py", "references/self-evolution-harness.md"]:
            if needle not in skill_text:
                add(findings, "error", f"{safe_relative(skill_path, package.parent)} missing self-evolution reference: {needle}")
        dissatisfaction_needles = ["用户不满意", "GitHub lesson issue", "不因为用户不满意就把主任务改路由"]
        for needle in dissatisfaction_needles:
            if needle not in skill_text:
                add(
                    findings,
                    "error",
                    f"{safe_relative(skill_path, package.parent)} missing dissatisfaction lesson issue prompt rule: {needle}",
                )
    if routes_path.exists():
        routes_text = read_text(routes_path)
        learn_block = parse_route_blocks(routes_text).get("learn", "")
        if "/self-evolve" not in learn_block:
            add(findings, "error", "learn route missing /self-evolve alias")
        if "references/self-evolution-harness.md" not in learn_block:
            add(findings, "error", "learn route missing references/self-evolution-harness.md")
        signals_match = re.search(r"^\s+signals:\s*\[(.*?)\]\s*$", learn_block, re.MULTILINE)
        learn_signals = signals_match.group(1) if signals_match else ""
        for forbidden_signal in ["不对", "纠偏"]:
            if forbidden_signal in learn_signals:
                add(
                    findings,
                    "error",
                    f"learn route must not use dissatisfaction signal as primary route: {forbidden_signal}",
                )


HARNESS_BLOCK = re.compile(r"<!-- evozeus-harness-entry:v1 -->.*?<!-- /evozeus-harness-entry -->", re.DOTALL)
EAGER_READ = re.compile(r"(MUST|必须|先|再)[^\n`]{0,12}读取[^\n]{0,20}`references/")


def entry_depth_problems(skill_name: str, text: str) -> list[str]:
    """Keep the path from entry to work short: entry files load no references up front,
    and every reference a skill lists says when to read it."""
    problems: list[str] = []
    body = HARNESS_BLOCK.sub("", text)
    if skill_name in (USING_SKILL_NAME, SKILL_NAME):
        for line in body.splitlines():
            if EAGER_READ.search(line):
                problems.append(f"{skill_name}: entry must not require reading references up front: {line.strip()[:60]}")
    if skill_name == USING_SKILL_NAME and "`references/" in body:
        problems.append(f"{skill_name}: bootloader must hand off to {SKILL_NAME} without loading references")
    section = re.search(r"^## (References|参考文件)[^\n]*\n(.*?)(?=^## |\Z)", body, re.MULTILINE | re.DOTALL)
    if section:
        for line in section.group(2).splitlines():
            if "references/" in line and line.lstrip().startswith(("-", "|")) and not any(w in line for w in ("时", "就读")):
                problems.append(f"{skill_name}: reference listed without when to read it: {line.strip()[:60]}")
    return problems


def check_entry_depth(package: Path, findings: list[Finding]) -> None:
    for skill_package in skill_packages(package):
        path = skill_package / "SKILL.md"
        if path.exists():
            for problem in entry_depth_problems(skill_package.name, read_text(path)):
                add(findings, "error", problem)
    router = package / "skills" / SKILL_NAME / "SKILL.md"
    if router.exists():
        listed = set(re.findall(r"\| `(engineering-[a-z-]+)` \|", read_text(router)))
        routed = route_skill_names(package) - {SKILL_NAME}
        if listed != routed:
            add(findings, "error", f"router table drifted from data/routes.yaml: missing {sorted(routed - listed)}, extra {sorted(listed - routed)}")


FALLBACK_MARKER = "本目录没有的参考文件"
NAMED_REFERENCE = re.compile(r"`references/([a-z0-9-]+\.md)`")


def unresolved_reference_names(skill_package: Path, root_references: set[str]) -> list[str]:
    """Names a skill mentions that exist neither in its own references/ nor in the source repo."""
    local_dir = skill_package / "references"
    local = {p.name for p in local_dir.glob("*.md")} if local_dir.exists() else set()
    files = [skill_package / "SKILL.md", *sorted(local_dir.glob("*.md"))] if local else [skill_package / "SKILL.md"]
    missing: list[str] = []
    for path in files:
        for name in NAMED_REFERENCE.findall(read_text(path)):
            if name not in local and name not in root_references:
                missing.append(f"{path.name} -> {name}")
    return missing


def check_reference_resolution(package: Path, findings: list[Finding]) -> None:
    root_references = {p.name for p in (package / "references").glob("*.md")}
    if not root_references:
        return  # installed layout without the source library; nothing to resolve against
    for skill_package in skill_packages(package):
        text = read_text(skill_package / "SKILL.md")
        if skill_package.name != USING_SKILL_NAME and FALLBACK_MARKER not in text:
            add(findings, "error", f"{skill_package.name}: SKILL.md must say where to find references not shipped in this skill")
        for item in unresolved_reference_names(skill_package, root_references):
            add(findings, "error", f"{skill_package.name}: mentions a reference that exists nowhere: {item}")


PIPELINE_RV_COUNT_RE = re.compile(
    r"(?P<num>\d+)\s*条(?:稳定编号|编号|原子)(?:原子)?规则"
    r"|(?P<num2>\d+)\s*条\s*`?RV-\*`?"
    r"|全量\s*(?P<num3>\d+)\s*条规则"
)


def check_pipeline_doc_consistency_texts(
    pipeline_cfg: dict,
    doc_texts: dict[str, str],
    reference_texts: dict[str, str] | None = None,
) -> list[str]:
    """Pure checker so tests can prove this gate fails on real historical commits (e.g. e4c19db, a0f4e04)."""
    errors: list[str] = []
    actual_rv = sum(len(lane.get("rules", [])) for lane in pipeline_cfg.get("lanes", []) if isinstance(lane, dict))

    for rel_path, text in doc_texts.items():
        for line_no, line in enumerate(text.splitlines(), 1):
            for m in PIPELINE_RV_COUNT_RE.finditer(line):
                raw = m.group("num") or m.group("num2") or m.group("num3")
                if not raw:
                    continue
                val = int(raw)
                # Ignore profile-specific counts (e.g. fast 17 条) or explicit sub-breakdowns (50 条核心 + 5 条专项)
                ctx = line[max(0, m.start() - 16): min(len(line), m.end() + 20)]
                if "核心 +" in ctx or "通用核心 +" in ctx or "fast" in ctx.lower() or "核心规则" in ctx or "激活" in ctx or "条通用" in ctx:
                    continue
                if val != actual_rv:
                    errors.append(
                        f"{rel_path}:{line_no} declares {val} RV-* rules, but data/review_pipeline.json defines {actual_rv}; "
                        "update the doc to match data/review_pipeline.json"
                    )

    if reference_texts is not None:
        for lane in pipeline_cfg.get("lanes", []):
            if not isinstance(lane, dict):
                continue
            lid = lane.get("id", "<lane>")
            for sl in lane.get("reference_slices", []):
                rfile = sl.get("file", "")
                if rfile not in reference_texts:
                    errors.append(f"data/review_pipeline.json lane '{lid}' references missing slice file references/{rfile}")
                    continue
                headings = [h.group(2).strip() for h in re.finditer(r"^(#{1,6})\s+(.+?)\s*$", reference_texts[rfile], re.MULTILINE)]
                for sec in sl.get("sections", []):
                    if not any(h == sec or sec in h for h in headings):
                        errors.append(
                            f"data/review_pipeline.json lane '{lid}' slice references/{rfile} missing heading '{sec}'"
                        )
    return errors


def check_pipeline_doc_consistency(package: Path, version: str | None, findings: list[Finding]) -> None:
    cfg_path = package / "data/review_pipeline.json"
    if not cfg_path.is_file():
        return
    try:
        cfg = json.loads(read_text(cfg_path))
    except json.JSONDecodeError:
        return

    doc_texts: dict[str, str] = {}
    for rel in ("references/review-pipeline.md", "references/review-rules.md", "skills/engineering-review-release/SKILL.md"):
        p = package / rel
        if p.is_file():
            doc_texts[rel] = read_text(p)

    ref_dir = package / "references"
    ref_texts = {p.name: read_text(p) for p in ref_dir.glob("*.md")} if ref_dir.is_dir() else {}
    for err in check_pipeline_doc_consistency_texts(cfg, doc_texts, ref_texts):
        add(findings, "error", err)

    wrapper_md = package / ".evozeus-wrapper/WRAPPER.md"
    if version and wrapper_md.is_file():
        m = re.search(r"Current Skill version:\s*`v?([0-9]+\.[0-9]+\.[0-9]+)`", read_text(wrapper_md))
        if m and m.group(1) != version:
            add(findings, "error", f".evozeus-wrapper/WRAPPER.md version {m.group(1)} != plugin package version {version}")


def run() -> tuple[list[Finding], Path, Path]:
    root = repo_root()
    package = skill_dir(root)
    findings: list[Finding] = []
    if not package.exists():
        add(findings, "error", f"missing package directory: {SKILL_NAME}/")
        return findings, root, package
    check_required_files(root, package, findings)
    version = check_skill_metadata(root, package, findings)
    check_plugin_manifest(root, package, version, findings)
    check_skill_library(root, package, version, findings)
    check_agent_manifest(package, version, findings)
    check_readme(root, version, findings)
    check_markdown(package, findings)
    check_reference_links(package, findings)
    check_route_seeds(package, findings)
    check_contract_gates(package, findings)
    check_old_names(root, package, findings)
    check_json_schemas(package, findings)
    check_self_evolution_harness(package, findings)
    check_entry_depth(package, findings)
    check_reference_resolution(package, findings)
    check_pipeline_doc_consistency(package, version, findings)
    return findings, root, package


def main() -> int:
    parser = argparse.ArgumentParser(description="Validate the Engineering Everything package.")
    parser.add_argument("--json", action="store_true", help="Emit findings as JSON.")
    args = parser.parse_args()

    findings, root, package = run()
    errors = [item for item in findings if item.level == "error"]
    warnings = [item for item in findings if item.level == "warning"]

    if args.json:
        print(
            json.dumps(
                {
                    "repo_root": str(root),
                    "skill_dir": str(package),
                    "errors": [item.message for item in errors],
                    "warnings": [item.message for item in warnings],
                    "ok": not errors,
                },
                ensure_ascii=False,
                indent=2,
            )
        )
    else:
        if not findings:
            print("skill_doctor: ok")
        else:
            for item in findings:
                print(f"{item.level}: {item.message}")
            print(f"skill_doctor: {len(errors)} error(s), {len(warnings)} warning(s)")
    return 1 if errors else 0


if __name__ == "__main__":
    sys.exit(main())
