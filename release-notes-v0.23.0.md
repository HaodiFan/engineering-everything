# Engineering Everything v0.23.0

## 项目级 Verification Kit（`verify-<app>/`）+ 可执行盲测 Eval Runner

v0.23.0 完成本轮 Pstack 吸收路线图的第三阶段：
1. 解决每个 Agent「是否知道怎样正确启动、诊断、驱动、留证并清理目标产品」的工程工具问题（不新增子 Skill，直接嵌入 `engineering-build-verify`、`engineering-ui-ux-audit` 与 `review_runner.py`）；
2. 把 `evals/scenarios/` 从仅校验 frontmatter 格式的静态文档，升级为支持不对称盲测、匿名 Judge 与 Transcript 真实遵守度核查的可执行 A/B 评测脚手架。

## 核心变化

### 1. 项目级 Verification Kit（`scripts/verify_kit.py` + `references/project-verification-kit.md`）

- **`scaffold`**：在项目 `.evolution/verify-<app>/` 生成包含 `SKILL.md`（**Launch / Doctor / Drive / Evidence / Cleanup / Helpers** 六节）、`features/README.md` + Feature Map（`Sub-features` / `How to get to it (user POV)` / `Driving it with <harness>` / `Gotchas`）、`scripts/` 与初始状态为 `draft` 的 `last_run.json`。
- **实跑即验收（未跑过永远是草稿）**：`verify_kit.py validate --require-live-run` 拒绝未实跑的 `draft`、`Cleanup` 中按进程名强杀（`killall` / `pkill -f`）以及缺失章节/Feature Map；`record-run` 强制确认每份 `--evidence` 文件在 Cleanup 之后仍然存在于磁盘上。
- **自动发现注入 Review 流水线**：`review_runner.py init` 自动发现目标仓库中的 `verify-*/SKILL.md` 并写入 `repo_context.verification_kits`，注入维度 1（`engineering_baseline`）与维度 5（`ui_ux_experience`）的 Prompt（若为 `draft`/`invalid` 显式告警）。

### 2. 不对称盲测 A/B Eval Runner（`scripts/eval_runner.py` + `references/blind-eval-protocol.md`）

- **`init-ab`**：从 `evals/scenarios/*.md` 生成隔离实验目录——候选提示词 `tasks/<id>.md` 严禁包含 `eval` / `rubric` / `judge` / `benchmark` / 版本名等泄漏词；每个场景的 `alpha` / `beta` 匿名标签独立随机化并封存在 `sealed_key.json`。
- **`build-judge`**：自动拦截泄漏版本身份的候选输出，按场景拼装含隐藏 Rubric 的匿名 Judge 评审包（建议跨模型家族评分）。
- **`check-compliance`**：直接解析 JSONL Transcript 中的真实文件打开工具调用（`read_file` / `Read` / `view_file` 等）与 `expected_references` 比对，**绝不轻信 Agent 在正文里的自述**。
- **`aggregate`**：通过 `sealed_key.json` 揭盲汇总胜率、漏报率（`miss_rate`）、`must_not` 违规数、误报数、Rubric 均分、真实遵守度、耗时与 Token 成本，并检测是否跨模型家族评分。

### 3. 文档、规则表与测试

- `data/rule_enforcers.json` 扩充至 12/12 活跃规则全部有脚本执行者（`enforced_ratio = 100%`）。
- 同步更新 `data/reference_distribution.yaml`、`skills/engineering-build-verify/SKILL.md`、`skills/engineering-ui-ux-audit/SKILL.md`、`skills/engineering-skill-evolution/SKILL.md`。
- 新增 `tests/test_verify_kit_and_eval.py`（4 组端到端测试），全量测试扩充至 106 项。
