# Engineering Everything v0.22.0

## `/correct` 结构化纠偏闭环 + 进化指标账本（`.evolution/metrics.jsonl`）

v0.22.0 把 Pstack 最有价值的工程元规则正式落入 EE：**工程体系的进化不以规则数量增长衡量，而以错误可能性空间的缩小衡量。** 同时，我们对 EE 自己 v0.16–v0.21 的真实历史跑了一次完整的 `/correct`，用真实历史 commit 证明新门禁能拦住曾经发生过的缺陷。

## 核心变化

### 1. `/correct` 结构化纠偏校验器（`scripts/correct_check.py` + `scripts/self_evolve.py`）

- **升级 `schemas/evolution-candidate.schema.json`**：新增 `recurrence_count`、`prior_incident_refs`、`fix_level`（`architecture > type > lint_ci > test > doc`）、`higher_level_rejected_because`、`enforcer`、`regression_proof`（`historical_ref` / `command` / `expected_failure` / `verified_at`）、`ratchet`、`inline_exception_rule`、`retire_when`；`schemas/review-overlay.schema.json` 规则条目新增 `source_incident` 与 `regression_proof`。
- **机器强制执行纠偏优先级梯**：
  - `recurrence_count >= 2` 严禁停在 `fix_level: "doc"`；
  - `fix_level != "architecture"` 必须填写 `higher_level_rejected_because`；
  - `fix_level != "doc"` 必须提供真实存在的 `enforcer` 与**历史回归证明 `regression_proof`**（证明新检查在真实历史错误上会失败）；
  - `correct_check.py enforcers` 校验规则 → 执行者对照表，计算 `enforced_ratio`，拦截复发 ≥2 次却无执行者的文档规则，支持规则退役；
  - `correct_check.py mine` 从 git 历史挖掘 revert、fix commit 与高频故障文件；
  - `self_evolve.py check` 自动校验 `data/rule_enforcers.json` 与演化候选目录。

### 2. 进化指标账本（`scripts/review_runner.py`）

- `finalize` 每次自动输出 `<run_dir>/rounds/r<N>/metrics_entry.json`；若项目存在 `.evolution/` 目录（或传入 `--metrics-ledger <path>`），自动追加一行到 `.evolution/metrics.jsonl`（该路径已豁免于工作区指纹，不会引起漂移）。支持可选 `--founder-interventions` 与 `--founder-minutes`。
- 新增 `review_runner.py metrics` 子命令：
  - 聚合输出 `first_pass_acceptance_rate`、`avg_rounds`、`reopen_rate`、`avg_wall_seconds`、`findings_by_severity`、`founder_interventions_total`、`founder_minutes_total`、`autonomous_delivery_rate`、`escaped_defects_total` / `escaped_defect_rate`，以及关联规则表的 `enforced_ratio`；
  - 支持 `--record-escaped <head_sha>` 将线上漏网缺陷回链到当初放行的代码版本。

### 3. 对 EE 自己 v0.16–v0.21 历史的首轮 `/correct` 实战

- 建立 EE 自身的规则 → 执行者对照表 `data/rule_enforcers.json`（10/10 活跃核心规则均有脚本执行者，`enforced_ratio = 100%`）及两条真实候选 `data/evolution_candidates/CORR-0001-pipeline-doc-drift.json`、`CORR-0002-paper-gates-and-version-binding.json`。
- **真实回归证明（`CORR-0001`）**：在 `scripts/skill_doctor.py` 新增 `check_pipeline_doc_consistency`，检查文档声明的 `RV-*` 规则总数、`reference_slices` 章节标题与 `WRAPPER.md` 版本是否与 `data/review_pipeline.json` / `plugin.json` 一致；该检查在真实历史 commit `e4c19db`（v0.18.0）与 `a0f4e04`（v0.19.0）以及修复前的 `HEAD` 上均实测报错，同步修复了 `references/review-pipeline.md` 与 `skills/engineering-review-release/SKILL.md` 中遗留的 `48 条`/`50 条` 陈旧计数后全部通过。

### 4. 文档与测试

- 新增 `references/structured-correction.md` 并分发至 `engineering-skill-evolution`；更新 `skills/engineering-skill-evolution/SKILL.md`、`references/self-evolution-harness.md`、`references/delivery-gates.md`、`references/verification-methods.md`、`data/routes.yaml`（支持 `/correct` 路由）。
- 新增 `tests/test_correct_and_metrics.py`（11 项测试，含真实历史 commit 回归证明与指标账本端到端闭环），全量测试扩充至 102 项。
