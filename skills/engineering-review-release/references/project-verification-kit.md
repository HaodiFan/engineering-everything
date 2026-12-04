# Project Verification Kit（项目级验证 Skill：`verify-<app>/`）

> 评审规则解决了「怎么判对错」，项目级 Verification Kit 解决另一个同样致命的问题：**每个 Agent 是否知道怎样正确地启动产品、遍历产品、留存证据并干净清理？**

本协议嵌入现有 `engineering-build-verify` 与 `engineering-ui-ux-audit`（不额外增加子 Skill），由 `scripts/verify_kit.py` 生成与校验，并由 `scripts/review_runner.py` 自动发现注入。

## 1. 适用范围与目录结构

每个可运行产品在仓库的 `.evolution/verify-<app>/`（或 `skills/verify-<app>/`）维护自己的验证工具包：

```text
.evolution/verify-<app>/
├── SKILL.md           # Launch / Doctor / Drive / Evidence / Cleanup / Helpers 六节
├── features/
│   ├── README.md      # 功能索引与前置条件
│   └── <feature>.md   # 3–5 个核心功能地图
├── scripts/           # 确定性启动/诊断/清理辅助脚本
└── last_run.json      # 端到端实跑凭证（未实跑时永远是 draft）
```

初始化命令：

```bash
python3 <源仓库>/scripts/verify_kit.py scaffold --target <项目目录> --app <app-slug>
```

## 2. 六节契约（`SKILL.md` 必填）

| 章节 | 硬约束 |
|---|---|
| `## Launch` | 从**空数据目录**启动到真正可用状态；**Ready 意味着可用**（第一个真实用户动作可执行，不只是端口监听）；记录启动的 PID |
| `## Doctor` | 严格**只读**诊断；每次 Drive 之前与任意失败之后都要跑一次 |
| `## Drive` | 走**真实用户路径**（真实 UI / CLI），严禁拿测试专用后门接口冒充用户验证 |
| `## Evidence` | 证据（截图、日志、trace、状态快照）存到临时运行目录之外，确保 **Cleanup 后证据仍存在**；检查真实副作用；若用 dry-run 须写清跳过了什么 |
| `## Cleanup` | 只停 Launch 记录的 PID、清理临时状态；**严禁按进程名强杀（`killall` / `pkill -f`）**；确认无残留进程或脏文件 |
| `## Helpers` | 复用的辅助脚本目录，保持幂等 |

## 3. Feature Map 契约（`features/<feature>.md`）

每份功能地图必须包含四个二级标题：

1. `## Sub-features` — 覆盖哪些子功能与异常恢复。
2. `## How to get to it (user POV)` — 真实用户从哪进入，不抄捷径。
3. `## Driving it with <harness>` — 用当前浏览器/CLI harness 的具体操作步骤、前置条件与可观察结果。
4. `## Gotchas` — 已知陷阱（时序、权限、种子数据、视口）。

**铁律：严禁为了测试通过而削弱用户旅程。**

## 4. 实跑验收（未跑过只是草稿）

> **A generated skill that was never executed is a draft.**

生成或修改 `verify-<app>/` 后，必须实际跑通完整链路：**Launch → Doctor → Drive（至少 1 个功能）→ Evidence → Cleanup**，并确认证据在 Cleanup 后仍在磁盘上，再登记凭证：

```bash
python3 <源仓库>/scripts/verify_kit.py record-run .evolution/verify-<app> \
  --feature <feature> --commit <head_sha> --evidence <evidence_path> \
  --doctor-before --cleanup-ok

python3 <源仓库>/scripts/verify_kit.py validate .evolution/verify-<app> --require-live-run
```

若在替代环境中验证，必须在 `--unverified-setup` 列出未验证的环境准备步骤。

## 5. 维护与分流（Maintain）

产品迭代后检查 `verify-<app>/`，即使源码看似没变也必须做一次实跑检查：

- **结果**：`clean` / `changed` / `blocked`（不可达项标 `verified-unreachable` 并写清具体前置条件）。
- **边界**：维护只改 `verify-<app>/` 目录，**绝不顺手改产品代码**。
- **问题分流**：`doc_drift`（地图过时，更新地图）/ `harness_gap`（驱动能力不足，补脚本或标 blocked）/ `product_gap`（产品本身有 Bug，单独报告，不留在维护 PR 里）。

## 6. 与 Review 流水线打通

`review_runner.py init` 会自动发现目标仓库中的 `verify-*/SKILL.md`（写入 `repo_context.verification_kits`）并注入维度 1（`engineering_baseline`）与维度 5（`ui_ux_experience`）的 Prompt。盲测、Bombadil 与 R01 DFS 优先通过已 `verified` 的 Verification Kit 启动、驱动与清理产品；处于 `draft` 或校验失败的 Kit 会显式告警，不能冒充已验证工具。
