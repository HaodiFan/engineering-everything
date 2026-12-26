# Changelog

All notable changes to engineering-everything are recorded here.

Wrapper harness migrations are recorded under `.evozeus-wrapper/docs/migrations/`. Add them here only when the migration also changes this Skill's release contract.

## [Unreleased]

- 用户体验全生命周期：引入 Nielsen 十项可用性诊断与逐阶段体验决策记录，贯穿页面研究、产品定义、设计、实现及独立验收；提交时校验十项覆盖、证据与发现关联，HTML 报告展示业务判断与过程来源。不增加新的产品红线或审批关口。

- Release `v0.23.0`: moved the entries below under the version header and added `release-notes-v0.23.0.md`.

## [v0.23.0] - 2026-12-04

### Skill changes

- Project Verification Kit (`verify-<app>/`) & Executable Blind A/B Eval Runner (`0.23.0`):
  - **Project Verification Kit** (`scripts/verify_kit.py`, `references/project-verification-kit.md`): scaffolds `verify-<app>/` with 6 required sections (`Launch`, `Doctor`, `Drive`, `Evidence`, `Cleanup`, `Helpers`), feature maps (`Sub-features` / `How to get to it` / `Driving it` / `Gotchas`), and draft-by-default `last_run.json`; rejects process-name kills (`killall` / `pkill -f`) and missing post-cleanup evidence; auto-discovered by `review_runner.py init` and injected into `engineering_baseline` and `ui_ux_experience` prompts.
  - **Asymmetric-blind A/B Eval Runner** (`scripts/eval_runner.py`, `references/blind-eval-protocol.md`): generates sanitized organic candidate prompts (`tasks/<id>.md`), per-scenario randomized labels in `sealed_key.json`, anonymized Judge packets (`build-judge`, rejecting leaked variant names), transcript-only compliance audits (`check-compliance`, parsing real file-open tool calls instead of prose self-reports), and unblinded A/B KPI aggregation (`aggregate`).
  - **Rule enforcers & tests**: expanded `data/rule_enforcers.json` to 12/12 enforced active rules (`enforced_ratio = 100%`) and added `tests/test_verify_kit_and_eval.py` (106 passing tests total).

## [v0.22.0] - 2026-12-04

### Skill changes

- Structured Correction Loop (`/correct`) & Metrics Ledger (`0.22.0`):
  - **Structured correction validator** (`scripts/correct_check.py`, wired into `scripts/self_evolve.py check`): enforces `architecture > type > lint_ci > test > doc`, rejects `recurrence_count >= 2` doc-only fixes, requires `higher_level_rejected_because` below `architecture`, requires `enforcer` and historical `regression_proof` for structural fixes, validates Rule -> Enforcer tables (`enforced_ratio`, rule retirement), and mines git commits/reverts/fixes (`correct_check.py mine`).
  - **Upgraded schemas**: extended `schemas/evolution-candidate.schema.json` with correction-ladder and regression-proof fields; added `source_incident` and `regression_proof` to `schemas/review-overlay.schema.json`.
  - **Metrics ledger**: `review_runner.py finalize` writes `metrics_entry.json` and auto-appends to `<target>/.evolution/metrics.jsonl` (excluded from workspace fingerprint) when `.evolution/` exists or `--metrics-ledger` is supplied; new `review_runner.py metrics` aggregates first-pass acceptance, rounds, reopen rate, wall time, founder interventions, autonomous delivery rate, escaped defects (`--record-escaped`), and `enforced_ratio`.
  - **First `/correct` run on EE itself**: added `data/rule_enforcers.json` (10/10 active rules enforced) and `data/evolution_candidates/CORR-0001` & `CORR-0002`; added `skill_doctor.py::check_pipeline_doc_consistency` (proven to fail on historical commits `e4c19db` and `a0f4e04`) and fixed drifted `48`/`50` RV-* counts in `references/review-pipeline.md` and `skills/engineering-review-release/SKILL.md`.
  - **Docs & tests**: added `references/structured-correction.md` and `tests/test_correct_and_metrics.py` (11 tests, 102 passing tests total).

## [v0.21.0] - 2026-12-04

### Skill changes

- Verdict Integrity — Version Binding, Honest Recheck Inheritance, CI Verification & Reproducible Blockers (`0.21.0`):
  - **Workspace fingerprint v2 & mandatory `prompt_token`**: `compute_workspace_fingerprint` hashes untracked file contents (excluding run state dir, caches and output dirs); `prompt_token` is now required on every submission.
  - **Honest `recheck` carry-forward & scoped Delta inheritance**: carried lanes keep their original `verified_head_sha` and write structured `carried_from` equivalence metadata (rendered in `report.html` and appended to the evidence package); any lane whose evidence cites a changed file reopens; `business_acceptance` moves to `on_behavior_change`; Delta PASS checks drop whenever their own evidence cites a changed file or the fix spreads beyond the failing area.
  - **`gate_check.py` HEAD & CI binding**: every `PASS` step requires a matching `commit` (7+ char prefix match); `--repo` verifies clean checkout `HEAD` (auto-enabled in delivery/release `finalize`); optional `ci` / `ci_required` / `finalize --ci` binds CI SHA and conclusion to `G0` while enforcing that green CI never substitutes for independent verification.
  - **Reproducible blockers & real baseline execution**: P0/P1/`blocking` findings require `repro`, `expected`, and `actual` (rendered in HTML report); `engineering_baseline` PASS requires `commands_run` recording exit codes.
  - **Tests**: added `tests/test_verdict_integrity.py` and expanded `tests/test_gate_check.py` (91 passing tests total).

## [v0.20.0] - 2026-12-04

### Skill changes

- UI/UX Review: Objectives, Gates & Evaluation (`0.20.0`):
  - **Design philosophy first**: `engineering-ui-ux-audit` now opens with five design principles (express inherent business complexity; specs bound, not dictate; no standalone "fewer elements / more whitespace / uniform style" goals; every change preserves what the As-Is got right and states gain and cost; passing gates is not excellence).
  - **Three independent layers**: `references/ui-ux-objectives.md` (O1–O8 positive objectives with 1/3/5 anchors, tensions and scenario weights), `references/ui-ux-gates.md` (rule nature taxonomy: fact / safety / functional / semantic red lines, scoped project contracts with exception approval, principles, heuristics, diagnostics; nature declared for all 70 `UX-*` rules and R01–R13), `references/ui-ux-evaluation.md` (As-Is + refine + alternative candidate comparison, declared weights, evidence-backed scores, gate-first and no-core-regression decision rules).
  - **Finder ≠ designer**: `references/ui-ux-patterns.md` rewrites reflex fixes into design questions and maps object relations / user intent to expression mechanisms with scoped pattern guidance.
  - **Six-step protocol**: Understand → Observe → Evaluate → Explore → Compare → Decide; full comparison only for major changes.
  - **Recalibrated red lines** (IDs unchanged): semantic container nesting, information-gain-based Logo/text rule, R13 → no valueless complexity transfer, R05 → spatial responsibility stability with project contracts, `UX-VIS-09` → diagnostic for basic interactions (`RV-UI-02` N/A-able when cues unchanged), `UX-META-03` → bans unanchored scores rather than scoring.
  - **Script contract**: `review_runner.py` adds `validate_design_evaluation` (`finding_kind`, `change_scope`, `meta.ui_ux_review.evaluation.decisions[]`), prompt guidance and meta template; `review_report_html.py` renders a design decision matrix and As-Is strengths. Legacy payloads remain valid.
  - **Evals & tests**: new scenario `ui-ux-design-comparison-preserves-strengths`; new `tests/test_design_evaluation.py` (20 tests) plus CLI coverage for unreferenced major findings.

## [v0.19.0] - 2026-11-25

### Skill changes

- High-Throughput Review Pipeline, Single-Shot Bundle Dispatch & 9-Domain Tech-Stack Isolation (`0.19.0`):
  - **2-Phase Zero-Wait Parallel DAG** (`data/review_pipeline.json` schema v5): collapsed 3 phases into `core_parallel_review` + `release_gate`; Dimensions 1–4 (`engineering_baseline`, `business_acceptance`, `code_quality`, `security_architecture`) unlock concurrently at `t=0`, while Dimension 5 (`ui_ux_experience`) depends only on `engineering_baseline` for immediate runtime unlock.
  - **3-Tier Smart Profiles (`--profile auto|fast|standard|full`)**: auto-routes small clean PRs (`<= 250` lines, `<= 8` files, no security/arch/journey/release surface) to `fast` (17 high-signal core rules + matched stack rule, skips 14-group UX matrix); `standard` for regular PRs; `full` for `delivery`/`release`/`L2+`/declared journeys.
  - **Single-Shot Consolidated AI Batch (`--dispatch auto|bundle|parallel`)**: `fast` and `standard` default to `bundle`, stitching all ready non-blind static lanes into ONE deduplicated `bundle_batch.md` (single diff read, single `submit-batch` JSON array submission with full per-lane Python hard validation; non-UI PRs finish in 1 AI pass); `full` defaults to per-lane `parallel` subagents; physically code-free Blind Walkthrough (`ui_ux_experience.blind.md`) is strictly excluded from bundling.
  - **Pointer-First Prompts & UX Shortcuts**: prompts default to Pointer-First reference indexes and compact submission contracts (reducing prompt size by 54%–77%, legacy inline available via `--full-prompts`); added `--ux-all-pass` / `meta.ux_coverage_preset="all_pass"` and `submit-batch` CLI subcommand.
  - **9-Domain Project-Type Tech-Stack Isolation (`--project-type auto|...`)**: auto-detects active domains from repo manifests + diff scope (`web_ui`, `desktop_app`, `mobile_app`, `browser_extension`, `data_automation`, `backend_api`, `ai_agent`, `cli_sdk_tool`, `infra_devops`), adding 5 strictly stack-gated rules (`RV-DESK-01`, `RV-MOB-01`, `RV-DATA-01`, `RV-EXT-01`, `RV-INFRA-01`; catalog now 55 `RV-*` rules) and overlay-extensible `project_types` so unrelated stacks remain `AUTO_NA` with zero prompt noise.
  - **Precision Signals, Stage 0 Fast-Fail & Delta Recheck**: strips monorepo prefixes (`apps/<name>/`) and ignores test files for risk signals; gates `has_journey_surface` to `diff > 120` lines / `delivery` / `release` / declared `journeys[]`; adds conflict-marker & `--draft` Stage 0 fast-fail advisories; upgrades `recheck` to exclude merge commits (`git log --no-merges`), narrow `recheck_policy`, and auto-inherit prior-round `PASS` checks in Delta mode (`--full-recheck` for full rerun).
  - **Expanded Unit Tests**: updated and expanded `tests/test_review_runner.py` to 60 passing tests covering all new optimization, batching, delta recheck, and domain-isolation contracts.
- Release `v0.19.0`: moved the entries above under the version header and added `release-notes-v0.19.0.md`.

## [v0.18.0] - 2026-11-24

### Skill changes

- User Journey–Driven Product Cognition Review (`0.18.0`):
  - Added `references/user-journey.md` defining L0–L5 review hierarchy, implementation-agnostic Journey Contract, strict trigger boundaries, Journey-First anti-anchoring protocol, 8 Product Anti-patterns (`AP-01`..`AP-08`), Blind User Walkthrough (7 observations), and anti-over-review positive-control guardrails.
  - Extended `schemas/intent-card.schema.json` with optional `journeys[]` contract and updated `engineering-product-definition` to derive journeys before screens/modules.
  - Added conditional rules `RV-BIZ-05` (Expected vs Actual Journey & 8 Product Anti-patterns in `business_acceptance`) and `RV-UI-05` (Blind User Walkthrough in `ui_ux_experience`), bringing the 6-dimension catalog to 50 atomic `RV-*` rules while keeping 3 execution phases (`1 -> 4 parallel -> 1`).
  - Upgraded `scripts/review_runner.py` with physically code-free Blind Walkthrough prompt generation (`ui_ux_experience.blind.md`), Intent Card `journeys[]` auto-loading, strict `has_journey_surface` trigger gating (`--journey` / `--no-journey`), 14-group structured 70-rule `meta.ux_coverage` validation, and `journey_review` / `journey_walkthrough` validators.
  - Upgraded `scripts/review_report_html.py` with Expected vs Actual Journey comparison cards, 8 Product Anti-pattern status chips, Blind Walkthrough 7-observation strip, and 14-group 70-rule UX coverage matrix.
  - Added zero-config UI design philosophy auto-discovery (`DESIGN.md`, `.evolution/design-principles/*.md`, `.evolution/taste/*.md`, `$EE_PRIVATE_ASSETS/design-principles/*.md`) with automatic prompt injection (scrubbed from blind walkthrough), `meta.company_cases_loaded=true` enforcement, HTML loaded-benchmark badges, and ready-to-copy preset `data/review_overlays/ui-design-philosophy.example.json` + `.md` (`DES-PHI-01..06`).
  - Added Negative Product Benchmark eval (`evals/scenarios/product-journey-negative-benchmark.md`, 6 anti-pattern cases + 1 positive control) and expanded `tests/test_review_runner.py` (56 tests passing).
- Release `v0.18.0`: moved the entries above under the version header and added `release-notes-v0.18.0.md`.

## [v0.17.0] - 2026-11-24

### Skill changes

- Script-driven clustered post-dev review pipeline (`0.17.0`): added `scripts/review_runner.py`, `data/review_pipeline.json`, `references/review-rules.md`, `references/review-pipeline.md`, and `schemas/review-overlay.schema.json`. Organizes post-development review into 3 execution phases (`1 -> 4 concurrent -> 1`) and 6 MECE business-readable dimensions (`engineering_baseline`, `business_acceptance`, `code_quality`, `security_architecture`, `ui_ux_experience`, `release_readiness`) covering 48 itemized atomic rules (`RV-BASE-01`..`RV-REL-03`, including 10 itemized code smells `RV-SMELL-01..10`) plus 70 `UX-*` rules.
- Dynamic 4-layer overlay composition & live process observability: supports composing custom phases, dimensions, and rules from `$EE_PRIVATE_ASSETS`, project `.evolution/`, and CLI `--overlay` while protecting hard gates (`engineering_baseline`, `security_architecture`) from silent waiver; persists concurrent-safe append-only process logs (`events.jsonl` / `progress.log`) and prints live progress boards across `init`, `next`, `start`, `submit`, `recheck`, and `finalize`.
- Interactive HTML review report (`scripts/review_report_html.py`): `finalize` now automatically generates a zero-dependency, theme-adaptive `report.html` (alongside `report.md` and `evidence-package.json` checked via `gate_check.py`) that clearly shows per-dimension optimization actions (severity, rule ID, location, impact, fix, re-check), interactive filters, gaps/unverified items, collapsible rule audit tables, and execution timeline; `render` subcommand generates live HTML snapshots mid-review.
- Added owner-requested `UX-VIS-09` (feedback #32): unfamiliar-language review of UI self-explanation, concrete text-replacement and task-observation steps, evidence boundaries, and a behavior scenario. Current UI/UX rule catalog is 70 rules; existing IDs remain stable.
- Made Bombadil selection and execution explicit in review and UI audit (feedback #31): concrete state-flow triggers, shared bounded-exploration runbook (`references/bombadil.md`), version/command/property/trace evidence, honest unavailable (`BLOCKED`, never `N/A`) handling, and release-blocking vs review-completion distinction.
- Added behavior eval scenarios (`review-script-driven-pipeline`, `bombadil-runnable-ui-review`, `bombadil-screenshot-not-applicable`, `bombadil-tool-unavailable`, `ui-self-explanation-unfamiliar-language`) and 53 passing unit tests including `tests/test_review_runner.py`.
- Release `v0.17.0`: moved the entries above under the version header and added `release-notes-v0.17.0.md`.

## [v0.16.0] - 2026-11-16

### Skill changes

- New sub-skill `engineering-ui-ux-audit` (`0.16.0`): rule-based UI/UX review imported from the owner's `ui-ux-audit` skill — 69 numbered rules, each with trigger, boundary, evidence, severity, fix and re-check; findings are 通过 / 不通过 / 不适用 / 未验证, no aesthetic scores, and anything a screenshot cannot prove is marked unverified. References ship as `ui-ux-*.md`. New route `ui-ux-audit` (aliases `/ui-audit`, `/ux-review`), router table row, and the review skill hands "用起来顺吗 / 看起来对吗" to it during delivery gates.
- Added `references/react-doctor.md`: when and how to run the open-source React Doctor CLI (millionco, Modified MIT) in review, build-verify, refactoring and UI audit — changed-scope scans for PRs, `--no-telemetry --no-supply-chain` by default, re-grade findings under EE review rules, never treat the score as a verdict, never run its `install` / `ci install` without the user asking. Listed in `verification-methods.md`.
- Two behavior eval scenarios: `ui-ux-audit-evidence-boundary`, `react-review-uses-react-doctor`.

## [v0.15.1] - 2026-11-16

### Skill changes

- Fix (`0.15.1`): code review could not load its smell catalog. `code-review-standards.md` tells the agent to use `refactoring-rules.md`, but only `engineering-refactoring` shipped it, so reviews from `engineering-review-release` and eight other skills silently skipped it. `refactoring-rules.md` now ships wherever the review standards do, and `engineering-review-release` lists it explicitly.
- `data/reference_distribution.yaml` gained `requires:`; `sync_references.py` fails when a reference ships without one it depends on (`code-review-standards.md` requires `refactoring-rules.md`).
- Every sub-skill now says where to find references it mentions by name but does not ship (the source repo `references/`, two levels above the skill's real path) and to say so if not found. `skill_doctor.py` enforces this and errors on `references/X.md` mentions that exist nowhere.

## [v0.15.0] - 2026-11-16

### Skill changes

- Flattened the entry path (`0.15.0`): the bootloader is now a thin hand-off (session resume + go to the router) with no references of its own; the router is the single file to read before work and carries the route table, hard rules and the five "对人表达" rules inline; every sub-skill reference now states when to read it. Before: ~10 required reads across 4 hops; after: router + sub-skill, references on demand.
- Removed ~10k lines of duplicated runtime references: `lessons.md` and `patterns-skill.md` now ship only with `engineering-skill-evolution`, `prompts-guide.md` only where projects get scaffolded, `codex-tools.md` is root-only (folded into the router), `route-contract.md` moved to the router. Shared references point at lessons by name and route lesson capture to issue-first.
- Moved the EvoZeus-CoEvolve release-loop governance from the bootloader into `engineering-skill-evolution`; added a note that the harness activation path is relative to the source repo root (the block itself is harness-owned and unchanged).
- `skill_doctor.py` gained an entry-depth check (no up-front reference reads in the entry files, every listed reference says when to read it, router table matches `data/routes.yaml`), with tests.
- Dev SkillOS (`0.14.0`): added the three-gate delivery lifecycle (Intent / Quality / Evolution) for team tasks in `references/delivery-gates.md`, with L0-L3 authorization, decision escalation, a fixed Gate 2 flow (D / G0-G4 / CR / R) and the public-core vs private-assets boundary.
- Added `references/verification-methods.md`: a trigger-based catalog of mature verification methods (TLA+/TLC and P, property-based testing, Pact, mutation testing, Playwright, Bombadil, axe-core, visual regression, PRR, staged rollout, DORA).
- Added schemas for intent card, evidence package, decision escalation, evolution candidate and project gate profile, plus `scripts/gate_check.py` (conservative releasability check) and tests.
- Wired the gates into the router, bootloader, product-definition, execution-planning, build-verify, architecture-design, review-release and skill-evolution skills; extended `output-contracts.md` with Gate 1/2/3 fields; added three behavior eval scenarios.
- `scripts/install.py` gained `--target claude` and `--target all`.
- Added `scripts/update_check.py`: a session-start check (Claude Code and Codex `SessionStart` hooks via `install-hook`) that compares the local EE version with GitHub `main` and the local EvoZeus version with its channel manifest; silent when current or offline, throttled to one network check per hour, check-only (never pulls or installs).
- Business-first rewrite after owner review ("too technical, too rigid"): gates are now described as 想清楚 / 确认做对了 / 学到了什么 in plain business language; internal codes (G0-G4, L0-L3, PASS/BLOCKED) are confined to evidence files; added the "对人表达" rules (conclusion first, only relevant items, length proportional to the task) that apply to all outputs; Gate output fields renamed to 档位 / 需要拍板的事 / 交付结论 / 证据 / 上线准备 / 沉淀结论; verification catalog gained business validation (demo, user trials, data reconciliation, post-release business metrics) and business-side release readiness.
- Upgraded the managed EvoZeus-CoEvolve Harness from `v0.12.1` to `v0.15.0`.
- Added the canonical Harness Skill, notice policy, migration contract, and wrapper notice renderer.
- Replaced the legacy wrapper prelude with one canonical activation block while preserving the Engineering Everything business flow.
- Upgraded the managed EvoZeus-CoEvolve Harness from `v0.11.4` to `v0.12.1`.
- Added the per-invocation EvoZeus runtime identity header and staged feedback authorization contract to the wrapper-owned bootloader prelude.

### Feedback / Issues

- Owner-authorized batch Harness upgrade following the EvoZeus-CoEvolve `v0.12.1` release.

### Verification

- `python3 .evozeus-wrapper/scripts/evozeus_wrapper_preflight.py structure`
- `python3 .evozeus-wrapper/scripts/evozeus_wrapper_preflight.py doctor --repo HaodiFan/engineering-everything`
- `python3 .evozeus-wrapper/scripts/evozeus_wrapper_preflight.py runtime`
- `python3 .evozeus-wrapper/scripts/evozeus_wrapper_preflight.py structure`
- `python3 .evozeus-wrapper/scripts/evozeus_wrapper_preflight.py identity --json`
- `git diff --check`

## [v0.13.0] - 2026-07-25

### Skill changes

- Demoted root `SKILL.md`: runtime entrypoints now live only under `skills/*/SKILL.md`.
- Updated package, self-evolution, and wrapper preflight gates to use `.codex-plugin/plugin.json` plus the plugin skill library as the package contract.
- Updated wrapper/dashboard docs to describe plugin-first source governance.
- Migrated the EvoZeus-CoEvolve harness from scattered layout `v0.3.0` to consolidated layout `v0.11.2`.
- Kept `skills/using-engineering-everything/SKILL.md` as the recommended bootloader and preserved all direct sub-Skill entrypoints.
- Aligned `scripts/install.py --target both` with its documented contract by creating canonical sub-Skill symlinks for Codex and Agents on fresh installs.

### Feedback / Issues

- Owner request: use Engineering Everything as the first non-project Skillware feasibility target for EvoZeus-CoEvolve.
- Related issue: https://github.com/HaodiFan/engineering-everything/issues/17
- Migration recovery: the first structure gate exposed missing legacy policy files and root-only runtime pointer assumptions; CoEvolve v0.11.2 fixed both without weakening validation.

### Verification

- `python3 scripts/sync_references.py --check --json`
- `python3 scripts/eval_scenarios.py validate --json`
- `python3 scripts/skill_doctor.py --json`
- `python3 scripts/self_evolve.py check --json`
- `python3 scripts/self_evolve.py doctor --json`
- `python3 scripts/lesson.py validate`
- `python3 -m unittest discover -s tests`
- `python3 -m py_compile scripts/*.py`
- `python3 .evozeus-wrapper/scripts/evozeus_wrapper_preflight.py structure`
- `python3 .evozeus-wrapper/scripts/evozeus_wrapper_preflight.py doctor --repo HaodiFan/engineering-everything`
- `python3 .evozeus-wrapper/scripts/evozeus_wrapper_preflight.py version --repo HaodiFan/engineering-everything --current-tag v0.13.0`

### Release notes

- Major pre-1.0 package transition: plugin-first runtime entrypoints replace the retired root Skill entry.
- CoEvolve adds lifecycle governance and a recommended-entry preflight; it does not change Engineering Everything routing decisions.
- Fresh plugin-library installs now maintain one canonical source through symlinks instead of copied runtime directories.
- Native per-Skill invocation hooks remain unavailable; the bootloader preflight depends on instruction compliance.
- License remains `UNLICENSED`.

## [v0.12.0] - 2026-06-28

### Skill changes

- Added `using-engineering-everything` as a bootloader skill for new sessions, resume handling, and task-switch rerouting.
- Added canonical output contracts, route contract notes, and Codex tool boundary references.
- Added `data/reference_distribution.yaml` plus `scripts/sync_references.py` to prevent reference drift and orphan runtime copies.
- Added behavior-eval scenario schemas under `evals/scenarios/` plus `scripts/eval_scenarios.py`.
- Extended `data/routes.yaml` with route contract fields: priority, conflicts, fallback, handoff, direct-call permission, and eval coverage.
- Hardened `scripts/install.py` with list/relink/uninstall lifecycle actions and symlink-safe removal.
- Extended `scripts/skill_doctor.py` to validate bootloader structure, route contracts, reference distribution, and eval scenario schemas.

### Feedback / Issues

- User request: learn from `obra/superpowers` plugin/skill structure and refactor Engineering Everything into a clearer AgentOS bootloader + router + subskill system.

### Verification

- `python3 scripts/sync_references.py --check --json`
- `python3 scripts/eval_scenarios.py validate --json`
- `python3 scripts/skill_doctor.py --json`
- `python3 scripts/self_evolve.py check --json`
- `python3 scripts/lesson.py validate`
- `python3 -m unittest discover -s tests`
- `python3 -m py_compile scripts/*.py`

### Release notes

- Non-breaking minor release: `$engineering-everything` remains valid, while `$using-engineering-everything` becomes the recommended bootloader entry.
- SessionStart hook remains deferred.
- License remains `UNLICENSED`; public distribution positioning still requires owner decision.

## [v0.11.0] - 2026-06-27

### Skill changes

- Upgraded EvoZeus-wrapper harness from `v0.2.0` to `v0.3.0`.
- Added `EvoZeus-wrapper 状态检查` as the first visible section after root `SKILL.md` frontmatter.
- Kept the Engineering Everything routing and subskill behavior unchanged.

### Feedback / Issues

- User request: target Skills wrapped by EvoZeus-wrapper must check current Skill release, wrapper harness version, source contract, and remediation path before entering the main Skill flow.

### Verification

- `python3 scripts/skill_doctor.py --json`
- `python3 scripts/self_evolve.py check --json`
- `python3 scripts/self_evolve.py doctor --json`
- `python3 .evozeus-wrapper/scripts/evozeus_wrapper_preflight.py structure`
- `python3 .evozeus-wrapper/scripts/evozeus_wrapper_preflight.py doctor --repo HaodiFan/engineering-everything`
- `python3 .evozeus-wrapper/scripts/evozeus_wrapper_preflight.py version --repo HaodiFan/engineering-everything --current-tag v0.11.0`
- `python3 .evozeus-wrapper/scripts/evozeus_wrapper_preflight.py release --tag v0.11.0 --release-notes /tmp/engineering-everything-v0.11.0-release-notes.md --skip-gh`

## [v0.10.0] - 2026-06-27

### Skill changes

- Adopted EvoZeus-wrapper `v0.2.0` as the GitHub-backed self-evolution harness.
- Added wrapper-managed feedback Issue, PR template, design docs, migration log, dashboard docs, and preflight checker.
- Preserved the existing Engineering Everything routing behavior while adding append-only wrapper migration rules.

### Feedback / Issues

- User request: use the current EvoZeus-wrapper to make engineering-everything self-evolving.

### Verification

- `python3 scripts/skill_doctor.py --json`
- `python3 scripts/self_evolve.py check --json`
- `python3 scripts/self_evolve.py doctor --json`
- `python3 .evozeus-wrapper/scripts/evozeus_wrapper_preflight.py structure`
- `python3 .evozeus-wrapper/scripts/evozeus_wrapper_preflight.py doctor --repo HaodiFan/engineering-everything`
- `python3 .evozeus-wrapper/scripts/evozeus_wrapper_preflight.py version --repo HaodiFan/engineering-everything --current-tag v0.10.0`
- `python3 .evozeus-wrapper/scripts/evozeus_wrapper_preflight.py release --tag v0.10.0 --release-notes release-notes.md --skip-gh`

## [v0.9.10] - 2026-06-27

### Skill changes

- Split Engineering Everything into the current router-plus-subskills library shape.

### Verification

- `python3 scripts/skill_doctor.py --json`
- `python3 scripts/self_evolve.py check --json`
- `python3 scripts/self_evolve.py doctor --json`

## Release Notes Policy

Every release must include:

- The Skill behavior or harness contract that changed.
- The related feedback Issue or design doc.
- The verification performed.
- Known limitations or rollback notes.

Release tags must use `vMAJOR.MINOR.PATCH`:

- `MAJOR`: incompatible Skill behavior or output contract change.
- `MINOR`: new capability, new required evidence rule, or new harness behavior.
- `PATCH`: wording, examples, bug fixes, validation fixes, or non-breaking clarifications.
