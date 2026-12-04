# Structured Correction & Metrics Ledger（`/correct` 结构化纠偏与进化指标）

> 工程体系的进化，不以规则数量的增长来衡量，而以**错误可能性空间的缩小**来衡量。

本文件定义 EE 的结构化纠偏协议（由 `scripts/correct_check.py` 与 `scripts/self_evolve.py check` 强制校验）以及进化指标账本（由 `scripts/review_runner.py finalize` / `metrics` 产出与聚合）。

## 1. 挖掘重复错误（Mine First）

不要凭感觉加规则。先从真实历史证据中归纳错误类：

```bash
python3 scripts/correct_check.py mine --repo <项目目录> --limit 40 --json
```

同时审阅最近的 revert、PR review 评论、review 失败 finding、人工纠偏记录（Notice）和“解释变通做法（workaround）”的注释。**同一类错误出现两次（`recurrence_count >= 2`）**，即构成必须结构化消除的错误类。

## 2. 纠偏优先级梯（由强到弱）

总是选**能生效的最高层级**，只有更高层级不可行时才往下走，并在 `higher_level_rejected_because` 中说明原因：

| 层级 | `fix_level` | 含义 | 典型做法 |
|---|---|---|---|
| 1（最强） | `architecture` | 架构上不存在犯错的路径 | 唯一状态所有者、单一事实源（SSOT）、隐藏内部模块使错误 import 失败、删除会被复制的旧代码 |
| 2 | `type` | 错误状态无法被表达或无法通过编译 | 强类型 / 品牌资产 Registry / 导航层级 Schema |
| 3 | `lint_ci` | 错误代码无法通过本地与 CI 门禁 | 报错信息直接点出应改用的文件/类型/函数；存量已普遍时启用**棘轮（`ratchet: true`）**——仅在新增时失败 |
| 4 | `test` | 错误行为无法通过测试 | 补行为回归测试；删除行为坏了仍通过的假测试 |
| 5（最弱） | `doc` | 提醒 Agent 不要犯错 | 仅用于一次性判断口径（`recurrence_count == 1`）；Agent 跳过文档时不会有任何东西报错 |

**硬门禁（`scripts/correct_check.py` 强制执行）：**

1. `recurrence_count >= 2` 严禁停在 `fix_level: "doc"`。
2. `fix_level != "architecture"` 必须填写 `higher_level_rejected_because`。
3. `fix_level != "doc"` 必须提供 `enforcer`（真实存在的脚本/测试/校验路径）与 **`regression_proof`**：证明新增检查**在真实的历史错误上会失败**，修复后才通过。从未见过失败的检查什么也证明不了。
4. 本地与 CI 运行同一条校验命令。

## 3. 行内例外与规则退役

- **行内例外**：允许例外，但必须写在出问题的那一行（或契约例外表），同时具备三要素：**原因 + 过期日期 + 人类批准人**（与 `gate_check.py` 和 `ui-ux-gates.md` 统一）。过期即失效。
- **规则退役**：一旦某类错误在架构或类型层面已经不可能发生，将对应文档规则标记 `status: "retired"`（说明 `retired_reason`）并从提示词中删除。只增不减的规则库是技术债。

## 4. 规则 → 执行者对照表（Rule → Enforcer Table）

每个项目在 `.evolution/rule-enforcers.json`（EE 自身在 `data/rule_enforcers.json`）维护一条规则对应什么执行者：

```json
{
  "schema_version": "1",
  "rules": [
    {
      "rule_id": "PROJ-ENF-01",
      "rule": "禁止硬编码品牌 Logo SVG，必须从品牌资产 Registry 引用",
      "fix_level": "lint_ci",
      "enforcer": "scripts/check_brand_registry.py",
      "status": "active",
      "recurrence_count": 2,
      "source_incident": "git:abc1234 & PR #42"
    }
  ]
}
```

- 校验：`python3 scripts/correct_check.py enforcers <path> --repo <项目目录>`。
- 若某条规则已经在表里、但没有执行者（`doc`），再次被人工纠偏即视为复发（`recurrence_count >= 2`），必须在同一次改动里升级为结构化执行者。
- **核心健康度**：`enforced_ratio = 有执行者的活跃规则数 / 活跃规则总数`。

## 5. 进化指标账本（`.evolution/metrics.jsonl`）

`review_runner.py finalize` 每次自动输出 `<run_dir>/rounds/r<N>/metrics_entry.json`；若项目存在 `.evolution/` 目录（或传入 `--metrics-ledger <path>`），自动追加一行到 `.evolution/metrics.jsonl`（该路径已从工作区指纹豁免，不会引起漂移）。

```bash
# 聚合账本指标（含规则执行者占比）
python3 scripts/review_runner.py metrics --ledger .evolution/metrics.jsonl --enforcers data/rule_enforcers.json --json

# 上线后发现漏网缺陷，回链到当初放行的 head_sha
python3 scripts/review_runner.py metrics --ledger .evolution/metrics.jsonl --record-escaped <head_sha> --count 1 --note "空载荷 500"
```

追踪的核心指标：

| 指标 | 字段 / 来源 | 优化方向 |
|---|---|---|
| First-pass Acceptance | `first_pass_acceptance_rate`（Round 1 即 READY 的占比） | 上升 |
| Recurring Defect Rate | `evolution-candidate` 的 `recurrence_count` 与 `enforced_ratio` | 复发下降、执行者占比上升 |
| Escaped Defects | `escaped_defects_total` / `escaped_defect_rate`（`--record-escaped` 回链） | 下降 |
| Founder Interventions | `founder_interventions_total` / `founder_minutes_total`（`finalize` 可选参数） | 下降 |
| Autonomous Delivery Rate | `autonomous_delivery_rate`（0 人工介入的 READY 占比） | 上升 |
| Cost / Overhead | `avg_rounds`、`reopen_rate`、`avg_wall_seconds` | 下降 |
