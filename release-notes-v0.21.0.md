# Engineering Everything v0.21.0

## 验收完整性：版本绑定、诚实复审继承、CI 校验与可复现阻断

v0.21.0 聚焦一件事：**让每一个 `PASS` 和每一个阻断 `FAIL` 都经得起复验。** 吸收 Pstack 在 `shipping.md` / `autopilot-full.md` / `interrogate` 中的核心工程约束，补齐 EE 评审流水线与门禁机检中的版本绑定与证据漏洞。

## 核心变化

### 1. 工作区指纹与提交令牌强绑定（`scripts/review_runner.py`）

- **指纹纳入未跟踪文件**（`FINGERPRINT_VERSION = 2`）：`compute_workspace_fingerprint` 除 `HEAD` 与 tracked diff 外，还对未跟踪文件内容做哈希（自动排除运行态 `state_dir`、缓存与输出目录）。新增未跟踪代码文件后 `next` / `submit` / `finalize` 一律拒收并要求 `recheck`。
- **`prompt_token` 改为必填**：取消省略回填，强制把每次维度提交绑定到本轮 `(run_id, round, lane, workspace_fingerprint)`。

### 2. 诚实的 `recheck` 结转与 Delta 继承失效规则

- **保留真实已验版本**：未重开的维度不再被静默改盖成新 head，而是保留原 `verified_head_sha` 并写入结构化 `carried_from`（原轮次、原 SHA、等价依据与本次 `fix_files`），同步展示在 `report.html` 与 `evidence-package` 中。
- **证据引用即重开**：任一维度的上轮证据引用了本次改动的文件，即使不在该维度默认文件桶内也会强制重开。
- **`business_acceptance` 改为 `on_behavior_change`**：修复改到生产代码即重开业务验收；仅改测试、文档或 lint 配置时结转并记录等价依据。
- **Delta `PASS` 继承收紧**：仅当修复局限在失败区（上轮非 PASS 规则或 Finding 引用的文件）或非行为文件，且单条 PASS 规则的证据未引用改动文件时才继承（并在 note 中标注原轮次、原 SHA 与依据）；修复扩散到同桶其他文件时整维重验。

### 3. `gate_check.py` 强绑定真实 HEAD 与 CI

- **每条 `PASS` 必须绑定 `commit`**：`steps[].commit` 缺失时自动降为 `BLOCKED`；支持 7+ 位短 SHA 与完整 SHA 前缀比对。
- **真实工作区核验（`--repo`）**：比对证据包 `commit` 与 `git rev-parse HEAD` 是否一致且无未提交的 tracked 改动；`review_runner.py finalize` 在 `delivery` / `release` 模式下自动启用。
- **CI 结果绑定（`ci` / `ci_required` / `finalize --ci`）**：校验 `ci.head_sha` 与成功结论及 `run_id`/`url`，不匹配时阻塞 `G0`；同时明确硬纪律——**CI 全绿本身永不构成验收**，不能覆盖任何未验证或阻塞步骤。

### 4. 可复现阻断与真实运行实证

- **阻断发现必须可复现**：`P0` / `P1` / `blocking` 级别 Finding 强制要求填写 `repro`（可复跑命令或界面步骤）、`expected`、`actual`，并在 `report.html` 卡片中展示；规范明确「只阻断可证明的问题，`base` 分支既有问题不阻断本次」。
- **工程底线必须有真实运行记录**：`engineering_baseline` 新增 `executed_commands` 校验器，报 `PASS` 必须提供包含退出码的 `commands_run`（如 `pytest -q (exit 0)`）。

### 5. 文档、Schema 与测试

- 更新 `references/delivery-gates.md`、`references/review-pipeline.md`、`skills/engineering-review-release/SKILL.md`、`data/review_pipeline.json`、`schemas/evidence-package.schema.json`、`schemas/review-overlay.schema.json`。
- 新增 `tests/test_verdict_integrity.py`（7 项端到端测试）与 `tests/test_gate_check.py`（新增 4 项），全量测试扩充至 91 项。
