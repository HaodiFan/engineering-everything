#!/usr/bin/env python3
"""Self-contained HTML visual report renderer for Engineering Everything Review Runner.

Produces a scannable, dimension-clustered, action-oriented HTML report explaining:
  1. Executive verdict & headline KPI counts
  2. Overview matrix of every Review Dimension and what needs optimization
  3. Per-dimension optimization action cards (severity, rule_id, location, impact, fix, re-check)
  4. Collapsible sub-grouped rule-by-rule audit table (RV-* / UX-* / custom)
  5. Gate check & chronological process log timeline

Zero external dependencies; compatible with standalone browsers AND T3 Code html_render
(no vh units, no height:100% on html/body, uses theme CSS variables with clean fallbacks).
"""

from __future__ import annotations

import base64
import html
import importlib.util
from pathlib import Path
from typing import Any

BLOCKING_SEVERITIES = {"P0", "P1", "blocking"}
SEVERITY_ORDER = {"P0": 0, "blocking": 0, "P1": 1, "major": 2, "P2": 2, "minor": 3, "P3": 3, "suggestion": 4}
SEVERITY_META = {
    "P0": ("阻断 P0", "sev-p0", "blocking"),
    "blocking": ("阻断", "sev-p0", "blocking"),
    "P1": ("严重 P1", "sev-p1", "blocking"),
    "P2": ("优化 P2", "sev-p2", "optimize"),
    "major": ("重要", "sev-p2", "optimize"),
    "P3": ("建议 P3", "sev-p3", "suggestion"),
    "minor": ("一般", "sev-p3", "suggestion"),
    "suggestion": ("建议", "sev-p3", "suggestion"),
}
STATUS_META = {
    "PASS": ("通过", "st-pass"),
    "FAIL": ("需修复", "st-fail"),
    "BLOCKED": ("缺证据", "st-blocked"),
    "N/A": ("不适用", "st-na"),
    "AUTO_NA": ("自动跳过", "st-na"),
    "CONFIG_DISABLED": ("配置关闭", "st-na"),
    "PENDING": ("待执行", "st-pending"),
    "RUNNING": ("执行中", "st-pending"),
    "PROMPT_ISSUED": ("进行中", "st-pending"),
}

ANTI_PATTERN_LABELS = [
    ("AP-01", "模块驱动 UI"),
    ("AP-02", "旅程碎片化"),
    ("AP-03", "上下文丢失"),
    ("AP-04", "步骤顺序错位"),
    ("AP-05", "过早/盲目决策"),
    ("AP-06", "下一步缺失"),
    ("AP-07", "内部复杂/阻塞"),
    ("AP-08", "高低频错位"),
]

UX_GROUP_LABELS = [
    ("UX-META", "审计纪律", 5),
    ("UX-FLOW", "任务流程", 3),
    ("UX-IA", "导航位置", 5),
    ("UX-VIS", "视觉布局", 9),
    ("UX-TYPE", "排版文案", 6),
    ("UX-COLOR", "颜色对比", 5),
    ("UX-FORM", "表单组件", 8),
    ("UX-STATE", "状态数据", 6),
    ("UX-RISK", "风险权限", 5),
    ("UX-MOTION", "动效反馈", 3),
    ("UX-PERF", "感知性能", 2),
    ("UX-RESP", "响应式", 4),
    ("UX-A11Y", "无障碍", 6),
    ("UX-RES", "研究检查", 3),
]

WALKTHROUGH_OBS_LABELS = [
    ("entry_clarity", "首屏起步清晰"),
    ("action_discoverability", "自主发现操作"),
    ("module_burden", "无需理解内部模块"),
    ("async_non_blocking", "异步不阻塞工作"),
    ("context_recovery", "上下文可恢复"),
    ("next_step_clarity", "下一步明确"),
    ("goal_achieved", "目标真正达成"),
]

JOURNEY_VERDICT_META = {
    "ALIGNED": ("旅程一致", "st-pass"),
    "FRICTION": ("存在摩擦", "st-blocked"),
    "NEEDS_REDESIGN": ("产品逻辑需重构", "st-fail"),
    "UNVERIFIED": ("待实操验证", "st-pending"),
}

OBS_STATUS_META = {
    "PASS": ("通过", "st-pass"),
    "FRICTION": ("有摩擦", "st-blocked"),
    "FAIL": ("失败", "st-fail"),
    "UNVERIFIED": ("未验证", "st-pending"),
    "N/A": ("不适用", "st-na"),
}


def _render_journey_section(results: dict[str, dict[str, Any]]) -> str:
    """Render Product Cognition & Expected-vs-Actual Journey Gap Analysis block."""
    biz_meta = (results.get("business_acceptance") or {}).get("meta") or {}
    ui_meta = (results.get("ui_ux_experience") or {}).get("meta") or {}
    jr = biz_meta.get("journey_review") if isinstance(biz_meta.get("journey_review"), dict) else None
    jw = ui_meta.get("journey_walkthrough") if isinstance(ui_meta.get("journey_walkthrough"), dict) else None
    journeys = (jr.get("journeys") or []) if jr else []
    if not journeys and not jw:
        return ""

    cards: list[str] = []
    for j in journeys:
        if not isinstance(j, dict):
            continue
        jid = str(j.get("id", "journey"))
        actor = str(j.get("actor", "")).strip()
        goal = str(j.get("goal", "")).strip()
        expected = [str(s) for s in (j.get("expected_stages") or []) if str(s).strip()]
        actual = [str(s) for s in (j.get("actual_steps") or []) if str(s).strip()]
        gap = str(j.get("gap_summary", "")).strip()
        verdict = str(j.get("verdict", "UNVERIFIED")).strip()
        v_label, v_cls = JOURNEY_VERDICT_META.get(verdict, (verdict, "st-pending"))
        delta = len(actual) - len(expected)
        if delta > 0 and verdict != "ALIGNED":
            step_pill = f'<span class="pill pill-danger">实际 {len(actual)} 步 vs 预期 {len(expected)} 步（+{delta} 步组织成本）</span>'
        else:
            step_pill = f'<span class="pill pill-ok">实际 {len(actual)} 步 / 预期 {len(expected)} 步</span>'

        exp_li = "".join(f'<li><span class="step-num">{i}</span><span>{esc(s)}</span></li>' for i, s in enumerate(expected, 1))
        act_li = "".join(f'<li><span class="step-num">{i}</span><span>{esc(s)}</span></li>' for i, s in enumerate(actual, 1))

        apc = j.get("anti_patterns_checked") if isinstance(j.get("anti_patterns_checked"), dict) else {}
        ap_chips: list[str] = []
        for ap_id, ap_name in ANTI_PATTERN_LABELS:
            st = str(apc.get(ap_id, "N/A")).strip()
            if st == "FOUND":
                ap_chips.append(f'<span class="ap-chip ap-found">✗ {esc(ap_id)} {esc(ap_name)}</span>')
            elif st == "CLEAR":
                ap_chips.append(f'<span class="ap-chip ap-clear">✓ {esc(ap_id)} {esc(ap_name)}</span>')
            else:
                ap_chips.append(f'<span class="ap-chip ap-na">- {esc(ap_id)} {esc(ap_name)}</span>')

        cards.append(f"""
        <div class="journey-card">
          <div class="dim-head">
            <div>
              <div class="journey-title"><code>{esc(jid)}</code>{f' · {esc(actor)}' if actor else ''}</div>
              {f'<div class="muted small">用户目标：{esc(goal)}</div>' if goal else ''}
            </div>
            <div style="display:flex;gap:6px;align-items:center;flex-wrap:wrap;">
              {step_pill}
              <span class="badge {v_cls}">{esc(v_label)}</span>
            </div>
          </div>
          <div class="journey-compare">
            <div class="journey-col">
              <div class="sub-label">Expected Journey（预期旅程 · {len(expected)} 步）</div>
              <ol class="step-list">{exp_li}</ol>
            </div>
            <div class="journey-col {'journey-col-warn' if verdict in ('NEEDS_REDESIGN', 'FRICTION') else ''}">
              <div class="sub-label">Actual Journey（实际产品路径 · {len(actual)} 步）</div>
              <ol class="step-list">{act_li}</ol>
            </div>
          </div>
          {f'<div class="journey-gap"><strong>旅程差异结论：</strong>{esc(gap)}</div>' if gap else ''}
          <div>
            <div class="sub-label">8 大 Product Anti-pattern 排查</div>
            <div class="ap-grid">{"".join(ap_chips)}</div>
          </div>
        </div>
        """)

    wt_html = ""
    if jw:
        blind_badge = '<span class="pill pill-ok">无源码盲测（Blind）</span>' if jw.get("blind_mode") else '<span class="pill pill-warn">非盲测走查</span>'
        obs = jw.get("observations") if isinstance(jw.get("observations"), dict) else {}
        obs_cells: list[str] = []
        for k, label in WALKTHROUGH_OBS_LABELS:
            v = obs.get(k)
            if isinstance(v, dict):
                ost = str(v.get("status", "UNVERIFIED")).strip()
                onote = str(v.get("note", "")).strip()
            else:
                ost = str(v or "UNVERIFIED").strip()
                onote = ""
            olabel, ocls = OBS_STATUS_META.get(ost, (ost, "st-pending"))
            obs_cells.append(f"""
            <div class="obs-item">
              <div class="obs-top"><span>{esc(label)}</span><span class="badge {ocls}">{esc(olabel)}</span></div>
              {f'<div class="muted small">{esc(onote)}</div>' if onote else ''}
            </div>
            """)
        frictions = [str(x).strip() for x in (jw.get("friction_points") or []) if str(x).strip()]
        fr_html = (
            '<div class="gap-box"><div class="sub-label">盲测发现的体验摩擦点</div><ul>'
            + "".join(f"<li>{esc(x)}</li>" for x in frictions)
            + "</ul></div>"
            if frictions else ""
        )
        wt_html = f"""
        <div class="journey-card">
          <div class="dim-head">
            <div>
              <div class="journey-title">Blind User Walkthrough（无引导用户走查）</div>
              <div class="muted small">角色：{esc(jw.get('actor', ''))} · 目标：{esc(jw.get('goal', ''))}</div>
            </div>
            {blind_badge}
          </div>
          <div class="obs-grid">{"".join(obs_cells)}</div>
          {fr_html}
        </div>
        """

    return f"""
    <div id="journey-cognition">
      <div class="section-title">
        <span>产品认知与用户旅程对比（L4/L5 Expected vs Actual Journey）</span>
      </div>
      <div style="display:flex;flex-direction:column;gap:12px;">
        {"".join(cards)}
        {wt_html}
      </div>
    </div>
    """


def _render_ux_coverage_block(res: dict[str, Any] | None) -> str:
    if not res:
        return ""
    meta = res.get("meta") if isinstance(res.get("meta"), dict) else {}
    ux_cov = meta.get("ux_coverage") if isinstance(meta.get("ux_coverage"), dict) else None
    if not ux_cov:
        return ""
    tiles: list[str] = []
    tot_p = tot_f = tot_na = tot_u = 0
    for prefix, label, expected in UX_GROUP_LABELS:
        g = ux_cov.get(prefix)
        if not isinstance(g, dict):
            continue
        p = int(g.get("passed", 0))
        f = int(g.get("failed", 0))
        na = int(g.get("na", 0))
        u = int(g.get("unverified", 0))
        tot_p += p
        tot_f += f
        tot_na += na
        tot_u += u
        f_ids = g.get("failed_ids") or []
        u_ids = g.get("unverified_ids") or []
        tile_cls = "ux-tile-fail" if f > 0 else ("ux-tile-warn" if u > 0 else "ux-tile-ok")
        extra_bits: list[str] = []
        if f_ids:
            extra_bits.append(f'<span class="ux-fail-ids">不通过: {esc(", ".join(str(x) for x in f_ids))}</span>')
        if u_ids:
            extra_bits.append(f'<span class="ux-unv-ids">未验证: {esc(", ".join(str(x) for x in u_ids))}</span>')
        tiles.append(f"""
        <div class="ux-tile {tile_cls}">
          <div class="ux-tile-top"><strong>{esc(label)}</strong><code>{esc(prefix)}</code></div>
          <div class="ux-tile-nums">通过 {p} · 不通过 {f} · 不适用 {na} · 未验 {u} / {expected}</div>
          {f'<div class="ux-tile-ids">{" · ".join(extra_bits)}</div>' if extra_bits else ''}
        </div>
        """)
    if not tiles:
        return ""
    return f"""
    <div class="ux-cov-box">
      <div class="sub-label">14 组 70 条 UI/UX 规则覆盖矩阵（通过 {tot_p} · 不通过 {tot_f} · 不适用 {tot_na} · 未验证 {tot_u}）</div>
      <div class="ux-grid">{"".join(tiles)}</div>
    </div>
    """


def _ui_evidence_image(run_dir: Path | None, path: Any, label: str) -> str:
    if run_dir is None or not isinstance(path, str) or not path:
        return ""
    relative = Path(path)
    parts = relative.parts
    if (
        len(parts) < 5
        or parts[0] != "rounds"
        or parts[2:4] != ("artifacts", "ui-ux")
        or relative.suffix.lower() != ".png"
        or ".." in parts
    ):
        return ""
    try:
        source = (run_dir / relative).resolve()
        if not source.is_relative_to(run_dir.resolve() / Path(*parts[:4])) or not source.is_file():
            return ""
        raw = source.read_bytes()
    except (OSError, RuntimeError, ValueError):
        return ""
    if not raw.startswith(b"\x89PNG\r\n\x1a\n"):
        return ""
    data = base64.b64encode(raw).decode("ascii")
    return f'<img loading="lazy" src="data:image/png;base64,{data}" alt="{esc(label)}">'


def _render_experience_record(res: dict[str, Any] | None) -> str:
    if not res:
        return ""
    audit = ((res.get("meta") or {}).get("ui_ux_review") or {})
    if not isinstance(audit, dict):
        audit = {}
    spec = importlib.util.spec_from_file_location(
        "ee_ui_experience_record", Path(__file__).with_name("ui_experience_record.py"))
    if not spec or not spec.loader:
        raise RuntimeError("cannot load experience labels")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    record = audit.get("process_record") if isinstance(audit.get("process_record"), dict) else {}
    hr = audit.get("heuristics") if isinstance(audit.get("heuristics"), dict) else {}
    rows = []
    for hid, label in module.HEURISTICS.items():
        v = hr.get(hid) if isinstance(hr.get(hid), dict) else {}
        state = v.get("status")
        finding = "；关联问题：" + "、".join(v.get("finding_ids") or []) if v.get("finding_ids") else ""
        proof = "；".join(x for x in (v.get("evidence"), v.get("recheck")) if x) or "—"
        rows.append(f'<tr><th scope="row">{esc(label)}</th><td>{esc(module.STATUS_LABELS.get(state, "未核查"))}</td>'
                    f'<td>{esc(v.get("note") or "未提供记录")}{esc(finding)}</td><td>{esc(proof)}</td></tr>')
    timeline = []
    for entry in record.get("timeline") or []:
        if not isinstance(entry, dict):
            continue
        pending = "；".join(entry.get("open_items") or []) or "无新增待决事项"
        timeline.append(f'<li><strong>{esc(module.STAGES.get(entry.get("stage"), "工作记录"))}</strong> · '
                        f'{esc(entry.get("recorded_at"))}<br>{esc(entry.get("summary"))}'
                        f'；待确认：{esc(pending)}；下一步：{esc(entry.get("next_step"))}</li>')
    history_html = '<div class="fg-label">已记录的过程</div><ol>' + "".join(timeline) + '</ol>' if timeline else ""
    return (
        '<div class="ui-audit"><h4>体验过程与十项可用性检查</h4>'
        f'<p><strong>{esc(module.PROCESS_LABELS.get(record.get("source"), "前置记录未提供"))}</strong> · '
        f'{esc(record.get("note", "不能据此宣称已完成事前设计"))} {esc(record.get("path", ""))}</p>'
        + history_html + '<div style="overflow-x:auto"><table><thead><tr><th>用户体验问题</th><th>判断</th>'
        '<th>对用户的具体影响与说明</th><th>证据 / 补证方法</th></tr></thead><tbody>'
        + "".join(rows) + '</tbody></table></div></div>')


def _render_ui_audit(res: dict[str, Any] | None, run_dir: Path | None) -> str:
    audit = ((res or {}).get("meta") or {}).get("ui_ux_review")
    if not isinstance(audit, dict) or not audit:
        return ""
    sections = [
        f'<div class="fg-label">{label}</div><div class="ui-audit-text">{esc(audit[key])}</div>'
        for key, label in (
            ("scope", "审查范围与交付建议"),
            ("strengths", "现状中应保留的正确设计"),
            ("state_graph", "状态图与转移证据"),
            ("journeys", "预期与实际用户旅程"),
            ("benchmarks", "设计对标"),
        )
        if audit.get(key)
    ]
    coverage = audit.get("coverage")
    if isinstance(coverage, dict):
        rows = "".join(
            f'<li><code>{esc(rule)}</code> {esc(entry.get("status"))} · {esc(entry.get("note"))}</li>'
            for rule, entry in sorted(coverage.items()) if isinstance(entry, dict)
        )
        if rows:
            sections.append(f'<div class="fg-label">R01–R13 审查覆盖</div><ul>{rows}</ul>')
    screenshots = audit.get("screenshots")
    if isinstance(screenshots, dict):
        for state, path in screenshots.items():
            image = _ui_evidence_image(run_dir, path, str(state))
            if image:
                sections.append(f'<figure><figcaption>{esc(state)}</figcaption>{image}</figure>')
    return '<details class="rules-details ui-audit"><summary>界面状态、旅程与设计审计</summary>' + "".join(sections) + '</details>'


DESIGN_OBJECTIVE_LABELS = {
    "O1": "业务语义保真",
    "O2": "用户意图直达",
    "O3": "主体一等公民",
    "O4": "表达经济性",
    "O5": "空间秩序",
    "O6": "交互连续性",
    "O7": "复杂度控制",
    "O8": "审美完整性",
}
CANDIDATE_KIND_LABELS = {"as_is": "现状", "refine": "原范式改良", "alternative": "替代范式"}


def _candidate_score(candidate: dict[str, Any], dim: str) -> int | None:
    entry = (candidate.get("scores") or {}).get(dim)
    score = entry.get("score") if isinstance(entry, dict) else None
    return score if isinstance(score, int) and not isinstance(score, bool) else None


def _weighted_reference(candidate: dict[str, Any], weights: dict[str, int]) -> str:
    total = weight_sum = 0
    for dim, weight in weights.items():
        score = _candidate_score(candidate, dim)
        if score is None or not isinstance(weight, int):
            return "—"
        total += score * weight
        weight_sum += weight
    return f"{total / weight_sum:.2f}" if weight_sum else "—"


def _render_design_decisions(res: dict[str, Any] | None) -> str:
    audit = ((res or {}).get("meta") or {}).get("ui_ux_review")
    evaluation = audit.get("evaluation") if isinstance(audit, dict) else None
    decisions = evaluation.get("decisions") if isinstance(evaluation, dict) else None
    if not isinstance(decisions, list) or not decisions:
        return ""
    blocks: list[str] = []
    for decision in decisions:
        if not isinstance(decision, dict):
            continue
        weights = {k: v for k, v in (decision.get("weights") or {}).items() if k in DESIGN_OBJECTIVE_LABELS}
        candidates = [c for c in decision.get("candidates") or [] if isinstance(c, dict)]
        as_is = next((c for c in candidates if c.get("kind") == "as_is"), None)
        chosen_id = decision.get("chosen")
        head = "".join(
            f'<th class="{"chosen" if c.get("candidate_id") == chosen_id else ""}">'
            f'{esc(c.get("candidate_id"))} · {esc(CANDIDATE_KIND_LABELS.get(str(c.get("kind")), c.get("kind")))}'
            f'<div class="muted small">{esc(c.get("label", ""))}</div></th>'
            for c in candidates
        )
        rows: list[str] = []
        core_regressions: list[str] = []
        for dim in sorted(weights):
            weight = weights[dim]
            cells = []
            base = _candidate_score(as_is, dim) if as_is else None
            for c in candidates:
                score = _candidate_score(c, dim)
                evidence = ((c.get("scores") or {}).get(dim) or {}).get("evidence", "") if isinstance((c.get("scores") or {}).get(dim), dict) else ""
                delta = ""
                cls = ""
                if score is not None and base is not None and c is not as_is:
                    diff = score - base
                    delta = f" ({diff:+d})" if diff else " (=)"
                    if diff < 0:
                        cls = "regress"
                        if weight == 3 and c.get("candidate_id") == chosen_id:
                            core_regressions.append(dim)
                    elif diff > 0:
                        cls = "gain"
                cells.append(f'<td class="{cls}" title="{esc(evidence)}">{esc(score if score is not None else "—")}{esc(delta)}</td>')
            core = " ★" if weight == 3 else ""
            rows.append(f'<tr><th>{esc(dim)} {esc(DESIGN_OBJECTIVE_LABELS[dim])}（{esc(weight)}{core}）</th>{"".join(cells)}</tr>')
        gate_cells = "".join(
            f'<td class="{"regress" if c.get("gate_violations") else ""}">{esc(", ".join(map(str, c.get("gate_violations") or [])) or "无")}</td>'
            for c in candidates
        )
        ref_cells = "".join(f"<td>{esc(_weighted_reference(c, weights))}</td>" for c in candidates)
        rows.append(f"<tr><th>门禁违规</th>{gate_cells}</tr>")
        rows.append(f'<tr><th>加权参考分<div class="muted small">不覆盖门禁与核心维度退化</div></th>{ref_cells}</tr>')
        warn = ""
        if core_regressions or decision.get("escalate"):
            warn = (f'<div class="gap-box">⚠ 被选方案在核心维度 {esc(", ".join(core_regressions) or "—")} 低于现状，'
                    f'需人工决策（escalate={esc(decision.get("escalate"))}）。</div>')
        details = []
        for key, label in (("preserved", "保留现状的正确部分"), ("gains", "价值增益"), ("regressions", "退化与取舍理由"),
                           ("cost_risk", "成本与风险"), ("recheck", "复验条件")):
            val = decision.get(key)
            if isinstance(val, list):
                val = "\n".join(
                    f"{v.get('dimension')}: {v.get('justification')}" if isinstance(v, dict) else str(v) for v in val
                )
            if val:
                details.append(f'<div class="fg-label">{label}</div><div class="ui-audit-text">{esc(val)}</div>')
        linked = ", ".join(map(str, decision.get("finding_ids") or []))
        blocks.append(
            f'<div class="design-decision"><div class="sub-label">{esc(decision.get("decision_id"))} · {esc(decision.get("question"))}'
            f'{f" <code class=rule-tag>{esc(linked)}</code>" if linked else ""}</div>'
            f'<div class="muted small">场景：{esc(decision.get("scenario", "—"))} · 被选：{esc(chosen_id)} · 分数为有依据的设计判断（悬停查看证据），非效果测量</div>'
            f'{warn}<div class="table-scroll"><table class="decision-matrix"><thead><tr><th>维度（权重）</th>{head}</tr></thead>'
            f'<tbody>{"".join(rows)}</tbody></table></div>{"".join(details)}</div>'
        )
    if not blocks:
        return ""
    return '<div class="design-decisions"><div class="sub-label">设计决策：方案比较与相对增益</div>' + "".join(blocks) + "</div>"


def _render_ui_comparison(finding: dict[str, Any], run_dir: Path | None) -> str:
    if not any(finding.get(k) for k in ("as_is", "to_be", "as_is_image", "to_be_image")):
        return ""
    panels = []
    for key, label in (("as_is", "AS-IS · 实际证据"), ("to_be", "TO-BE · 设计建议，未实施、未验证")):
        image = _ui_evidence_image(run_dir, finding.get(f"{key}_image"), label)
        panels.append(f'<div><div class="fg-label">{label}</div>'
                      f'<div class="ui-audit-text">{esc(finding.get(key, ""))}</div>{image}</div>')
    return '<div class="ui-comparison">' + "".join(panels) + '</div>'


def esc(val: Any) -> str:
    return html.escape("" if val is None else str(val), quote=True)


def _short_ts(iso: str) -> str:
    return iso[11:19] if len(iso) >= 19 else iso


def _verdict_style(verdict: str) -> tuple[str, str, str]:
    if verdict == "READY":
        return "可以交付", "verdict-ready", "所有必检维度与激活规则已有对应版本证据且无阻断问题。"
    if verdict == "NOT_READY":
        return "还不能交付", "verdict-fail", "存在阻断级问题，请按下方各维度的「必改优化项」修复后运行 recheck 复审。"
    if verdict == "IN_PROGRESS":
        return "质检进行中", "verdict-progress", "当前为实时过程快照，仍有维度正在执行或待解锁。"
    return "缺证据没法判断", "verdict-blocked", "存在未完成检查、仅截图边界或缺少必需审批/独立验收人，请按下方补证项补齐。"


def render_html_report(
    manifest: dict[str, Any],
    plan: dict[str, Any],
    results: dict[str, dict[str, Any]],
    events: list[dict[str, Any]],
    *,
    verdict: str,
    verdict_zh: str = "",
    gate_result: dict[str, Any] | None = None,
    early_stop_reason: str | None = None,
    run_dir: Path | None = None,
) -> str:
    verdict_label, verdict_cls, verdict_hint = _verdict_style(verdict)
    headline = verdict_zh or verdict_label

    # Aggregate findings & stats per dimension
    all_findings: list[dict[str, Any]] = []
    total_active_rules = 0
    total_passed_rules = 0
    total_failed_rules = 0
    total_blocked_rules = 0
    total_gaps = 0

    dimensions_data: list[dict[str, Any]] = []
    for lp in plan.get("lanes", []):
        lid = lp["id"]
        required = bool(lp.get("required"))
        active_rules = lp.get("active_rules", [])
        auto_na_rules = lp.get("auto_na_rules", [])
        res = results.get(lid)
        if not required:
            st = str(lp.get("initial_status") or "AUTO_NA")
        elif res is not None:
            st = str(res.get("status", "PENDING"))
        else:
            st = "PENDING"

        findings = sorted(
            [{**f, "lane_id": lid, "lane_title": lp["title"]} for f in (res.get("findings", []) if res else [])],
            key=lambda x: SEVERITY_ORDER.get(str(x.get("severity")), 9),
        )
        all_findings.extend(findings)

        blocking_cnt = sum(1 for f in findings if f.get("severity") in BLOCKING_SEVERITIES)
        opt_cnt = len(findings) - blocking_cnt
        checks = res.get("checks", []) if res else []
        checks_by_id = {c["id"]: c for c in checks if isinstance(c, dict) and c.get("id")}

        if required:
            total_active_rules += len(active_rules)
            total_passed_rules += sum(1 for c in checks if c.get("status") == "PASS")
            total_failed_rules += sum(1 for c in checks if c.get("status") == "FAIL")
            total_blocked_rules += sum(1 for c in checks if c.get("status") == "BLOCKED")

        gaps: list[str] = []
        if res:
            for uc in res.get("unrun_checks", []):
                if isinstance(uc, dict) and uc.get("check"):
                    rem = f" → 补证：{uc['remediation']}" if uc.get("remediation") else ""
                    gaps.append(f"{uc['check']}（{uc.get('reason', '')}）{rem}")
            for uv in res.get("unverified_items", []):
                if str(uv).strip():
                    gaps.append(f"未验证：{uv}")
            for tg in res.get("test_gaps", []):
                if str(tg).strip():
                    gaps.append(f"测试缺口：{tg}")
        elif required:
            gaps.append("该维度尚未执行（提前阻断或仍在等待）")
        total_gaps += len(gaps)

        dimensions_data.append({
            "lane": lp,
            "result": res,
            "status": st,
            "findings": findings,
            "blocking_cnt": blocking_cnt,
            "opt_cnt": opt_cnt,
            "checks_by_id": checks_by_id,
            "active_rules": active_rules,
            "auto_na_rules": auto_na_rules,
            "gaps": gaps,
        })

    total_blocking = sum(1 for f in all_findings if f.get("severity") in BLOCKING_SEVERITIES)
    total_optimize = len(all_findings) - total_blocking

    # Build Dimension Overview Cards
    overview_cards: list[str] = []
    for dim in dimensions_data:
        lp = dim["lane"]
        lid = lp["id"]
        st = dim["status"]
        st_label, st_cls = STATUS_META.get(st, (st, "st-pending"))
        res = dim["result"]
        if not lp["required"]:
            action_text = f"跳过：{lp.get('auto_na_reason', '本次不涉及')}"
            pill_html = '<span class="pill pill-muted">无需处理</span>'
        else:
            pills: list[str] = []
            if dim["blocking_cnt"]:
                pills.append(f'<span class="pill pill-danger">{dim["blocking_cnt"]} 项必改</span>')
            if dim["opt_cnt"]:
                pills.append(f'<span class="pill pill-warn">{dim["opt_cnt"]} 项建议优化</span>')
            if dim["gaps"]:
                pills.append(f'<span class="pill pill-amber">{len(dim["gaps"])} 项缺口/未验</span>')
            if not pills:
                pills.append('<span class="pill pill-ok">无待优化项</span>' if st == "PASS" else f'<span class="pill pill-muted">{esc(st_label)}</span>')
            pill_html = "".join(pills)
            action_text = (res.get("summary") if res else "") or lp.get("dimension_question", "")

        passed_in_dim = sum(1 for c in (res.get("checks", []) if res else []) if c.get("status") == "PASS")
        active_cnt = len(dim["active_rules"])
        pct = int(round(100 * passed_in_dim / active_cnt)) if active_cnt else (100 if not lp["required"] else 0)
        q_text = lp.get("dimension_question", "")

        overview_cards.append(f"""
        <a class="dim-card {st_cls}-border" href="#dim-{esc(lid)}">
          <div class="dim-card-top">
            <span class="dim-title">{esc(lp['title'])}</span>
            <span class="badge {st_cls}">{esc(st_label)}</span>
          </div>
          {f'<div class="dim-question">{esc(q_text)}</div>' if q_text else ''}
          <div class="dim-summary">{esc(action_text)}</div>
          <div class="dim-meta">
            <div class="dim-pills">{pill_html}</div>
            {f'<span class="dim-ratio">{passed_in_dim}/{active_cnt} 通过</span>' if lp['required'] else ''}
          </div>
          {f'<div class="bar"><div class="bar-fill {st_cls}-bg" style="width:{pct}%"></div></div>' if lp['required'] else ''}
        </a>
        """)

    # Build Detailed Per-Dimension Optimization Sections
    detail_sections: list[str] = []
    for dim in dimensions_data:
        lp = dim["lane"]
        lid = lp["id"]
        st = dim["status"]
        st_label, st_cls = STATUS_META.get(st, (st, "st-pending"))
        res = dim["result"]

        if not lp["required"]:
            detail_sections.append(f"""
            <section class="dim-section dim-skipped" id="dim-{esc(lid)}" data-dim="{esc(lid)}" data-has-issues="false">
              <div class="dim-head">
                <div>
                  <h3>{esc(lp['title'])}</h3>
                  <div class="muted">{esc(lp.get('auto_na_reason', '本次未触发'))}</div>
                </div>
                <span class="badge {st_cls}">{esc(st_label)}</span>
              </div>
            </section>
            """)
            continue

        # Optimization cards (findings)
        findings_html_parts: list[str] = []
        for f in dim["findings"]:
            sev = str(f.get("severity", "P2"))
            sev_label, sev_cls, sev_bucket = SEVERITY_META.get(sev, (sev, "sev-p2", "optimize"))
            rid = str(f.get("rule_id", "-"))
            verif = str(f.get("verification", "")).strip()
            repro = str(f.get("repro", "")).strip()
            expected = str(f.get("expected", "")).strip()
            actual = str(f.get("actual", "")).strip()
            design_rules = f.get("design_rules")
            design_tags = ", ".join(map(str, design_rules)) if lid == "ui_ux_experience" and isinstance(design_rules, list) else ""
            finding_id = f.get("finding_id") if lid == "ui_ux_experience" else None
            comparison = _render_ui_comparison(f, run_dir) if lid == "ui_ux_experience" else ""
            findings_html_parts.append(f"""
            <article class="finding-card {sev_cls}-border" data-sev="{sev_bucket}" data-dim="{esc(lid)}">
              <div class="finding-head">
                <span class="badge {sev_cls}">{esc(sev_label)}</span>
                {f'<code class="rule-tag">{esc(finding_id)}</code>' if finding_id else ''}
                <code class="rule-tag">{esc(rid)}</code>
                {f'<code class="rule-tag">{esc(design_tags)}</code>' if design_tags else ''}
                <code class="loc-tag">{esc(f.get('location', ''))}</code>
              </div>
              <div class="finding-problem">{esc(f.get('problem', ''))}</div>
              <div class="finding-grid">
                <div class="fg-item"><span class="fg-label">为什么影响</span><span>{esc(f.get('impact', ''))}</span></div>
                {f'<div class="fg-item"><span class="fg-label">复现方式</span><code>{esc(repro)}</code></div>' if repro else ''}
                {f'<div class="fg-item"><span class="fg-label">预期 / 实际</span><span>预期：{esc(expected)} ｜ 实际：{esc(actual)}</span></div>' if (expected or actual) else ''}
                <div class="fg-item"><span class="fg-label">怎么优化</span><span class="fg-fix">{esc(f.get('fix', ''))}</span></div>
                {f'<div class="fg-item"><span class="fg-label">怎么复验</span><span>{esc(verif)}</span></div>' if verif else ''}
              </div>
              {comparison}
            </article>
            """)

        if findings_html_parts:
            opt_block = f'<div class="opt-list"><div class="sub-label">本维度要优化什么（{len(findings_html_parts)} 项）</div>{"".join(findings_html_parts)}</div>'
        elif st == "PASS" and not dim["gaps"]:
            opt_block = '<div class="ok-banner">✓ 本维度已核验通过，无必须优化项。</div>'
        elif st in ("PENDING", "RUNNING", "PROMPT_ISSUED"):
            opt_block = '<div class="info-banner">→ 本维度尚未提交结论，正在等待审查完成。</div>'
        else:
            opt_block = '<div class="info-banner">本维度暂无代码缺陷发现，请关注下方待补证据或说明。</div>'

        gaps_block = ""
        if dim["gaps"]:
            items = "".join(f"<li>{esc(g)}</li>" for g in dim["gaps"])
            gaps_block = f'<div class="gap-box"><div class="sub-label">待补证据 / 未验证 / 测试缺口</div><ul>{items}</ul></div>'

        # Group rules cleanly by rule["group"]
        grouped_rules: dict[str, list[dict[str, Any]]] = {}
        for r in dim["active_rules"]:
            grp = str(r.get("group") or "检查项")
            grouped_rules.setdefault(grp, []).append(r)

        rule_tables: list[str] = []
        for grp_name, rules in grouped_rules.items():
            rows: list[str] = []
            for r in rules:
                chk = dim["checks_by_id"].get(r["id"])
                rst = str(chk["status"]) if chk else ("PENDING" if res is None else "PENDING")
                r_label, r_cls = STATUS_META.get(rst, (rst, "st-pending"))
                rnote = chk.get("note", "") if chk else "尚未核验"
                rows.append(f"""
                <tr data-rule-status="{esc(rst)}">
                  <td><code class="rule-tag">{esc(r['id'])}</code></td>
                  <td><strong>{esc(r['title'])}</strong><div class="muted small">{esc(r.get('check', ''))}</div></td>
                  <td><span class="badge {r_cls}">{esc(r_label)}</span></td>
                  <td>{esc(rnote)}</td>
                </tr>
                """)
            grp_label = grp_name if ("项" in grp_name or "条" in grp_name) else f"{grp_name}（{len(rules)} 条）"
            rule_tables.append(f"""
            <div class="rule-group">
              <div class="rule-group-title">{esc(grp_label)}</div>
              <table class="rule-table">
                <thead><tr><th style="width:112px">规则编号</th><th>检查点</th><th style="width:76px">结论</th><th style="width:168px">核查记录 / 证据</th></tr></thead>
                <tbody>{"".join(rows)}</tbody>
              </table>
            </div>
            """)

        if dim["auto_na_rules"]:
            na_items = "".join(f'<li><code>{esc(r["id"])}</code> {esc(r["title"])} — {esc(r.get("auto_na_reason", ""))}</li>' for r in dim["auto_na_rules"])
            rule_tables.append(f'<div class="auto-na-note"><div class="muted small">自动跳过子规则（{len(dim["auto_na_rules"])} 条）：</div><ul>{na_items}</ul></div>')

        open_attr = ""
        has_issues = "true" if (dim["findings"] or dim["gaps"] or st in ("FAIL", "BLOCKED")) else "false"
        summary_line = res.get("summary", "") if res else lp.get("dimension_question", "")
        reviewer_line = f"审查者：{res['reviewer']}" if (res and res.get("reviewer")) else ""
        carried_banner = ""
        carried_info = res.get("carried_from") if isinstance(res, dict) and isinstance(res.get("carried_from"), dict) else None
        if carried_info:
            carried_banner = (
                f'<div class="info-banner">↻ 结转自 R{esc(carried_info.get("round", "?"))} @ '
                f'<code>{esc(carried_info.get("head_sha", "?"))}</code>（依据：{esc(carried_info.get("basis", "未记录"))}）</div>'
            )

        ux_cov_block = _render_ux_coverage_block(res) if lid == "ui_ux_experience" else ""
        ui_audit_block = _render_ui_audit(res, run_dir) if lid == "ui_ux_experience" else ""
        experience_block = _render_experience_record(res) if lid == "ui_ux_experience" else ""
        design_decisions_block = _render_design_decisions(res) if lid == "ui_ux_experience" else ""
        design_docs = (manifest.get("repo_context") or {}).get("design_principle_docs") or []
        design_banner = ""
        if lid == "ui_ux_experience" and design_docs:
            chips = "".join(f'<span class="pill pill-ok">{esc(d.get("name", ""))} ({esc(d.get("layer", ""))})</span>' for d in design_docs)
            design_banner = f'<div class="design-strip"><span class="muted small" style="font-weight:600;">已载入 UI 设计理念 / 审美基准：</span>{chips}</div>'

        detail_sections.append(f"""
        <section class="dim-section" id="dim-{esc(lid)}" data-dim="{esc(lid)}" data-has-issues="{has_issues}">
          <div class="dim-head">
            <div>
              <h3>{esc(lp['title'])}</h3>
              <div class="muted">{esc(summary_line)}{f' · {esc(reviewer_line)}' if reviewer_line else ''}</div>
            </div>
            <span class="badge {st_cls}">{esc(st_label)}</span>
          </div>
          {design_banner}
          {carried_banner}
          {opt_block}
          {gaps_block}
          {design_decisions_block}
          {experience_block}
          {ui_audit_block}
          {ux_cov_block}
          <details class="rules-details"{open_attr}>
            <summary>展开逐条规则核验明细（{len(dim['active_rules'])} 条激活{f' / {len(dim["auto_na_rules"])} 条自动跳过' if dim['auto_na_rules'] else ''}）</summary>
            {"".join(rule_tables)}
          </details>
        </section>
        """)

    # Gate check & timeline sections
    gate_block = ""
    if gate_result and gate_result.get("problems"):
        g_items = "".join(f"<li>{esc(p)}</li>" for p in gate_result["problems"])
        gate_block = f'<section class="dim-section"><div class="gap-box"><div class="sub-label">交付门禁机检阻塞项（gate_check.py）</div><ul>{g_items}</ul></div></section>'

    timeline_rows = "".join(
        f'<li><code class="ts-tag">{esc(_short_ts(ev.get("ts", "")))}</code> <span class="round-tag">R{esc(ev.get("round", 1))}</span> {esc(ev.get("message", ""))}</li>'
        for ev in events[-30:]
    )
    timeline_block = f"""
    <details class="timeline-details">
      <summary>查看质检过程日志（共 {len(events)} 条里程碑事件）</summary>
      <ul class="timeline-list">{timeline_rows or '<li>暂无过程日志。</li>'}</ul>
    </details>
    """

    journey_section = _render_journey_section(results)
    overlays = manifest.get("applied_overlays") or []
    overlay_badge = f" · 叠加配置：{', '.join(o['name'] for o in overlays)}" if overlays else ""
    ds = manifest.get("diff_stats") or {}
    scope_desc = f"{manifest.get('base_ref', 'N/A')} → {manifest.get('head_sha', 'N/A')} · {ds.get('files_changed', 0)} 文件 (+{ds.get('added', 0)}/-{ds.get('deleted', 0)})"
    early_banner = f'<div class="early-banner">提前阻断说明：{esc(early_stop_reason)}（未执行维度已在报告中明确单列）</div>' if early_stop_reason else ""

    return f"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="utf-8" />
<meta name="viewport" content="width=device-width, initial-scale=1" />
<title>Review Report — {esc(manifest.get('run_id', 'review'))}</title>
<style>
  :root {{
    color-scheme: light dark;
    --rv-fg: var(--foreground, #111827);
    --rv-muted: var(--muted-foreground, #6b7280);
    --rv-card: var(--card, #ffffff);
    --rv-subtle: var(--secondary, #f3f4f6);
    --rv-border: var(--border, #e5e7eb);
    --rv-primary: var(--primary, #2563eb);
    --rv-danger: var(--destructive, #dc2626);
    --rv-danger-bg: var(--destructive-surface, rgba(220, 38, 38, 0.10));
    --rv-warn: var(--warning, #d97706);
    --rv-warn-bg: var(--warning-surface, rgba(217, 119, 6, 0.12));
    --rv-ok: var(--success, #16a34a);
    --rv-ok-bg: rgba(22, 163, 74, 0.12);
    --rv-info: var(--info, #2563eb);
    --rv-info-bg: rgba(37, 99, 235, 0.10);
    --rv-code-bg: var(--code-background, rgba(127, 127, 127, 0.12));
    --rv-radius: var(--radius, 10px);
    --rv-sans: var(--font-sans, -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, "PingFang SC", "Hiragino Sans GB", sans-serif);
    --rv-mono: var(--font-mono, ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace);
  }}
  @media (prefers-color-scheme: dark) {{
    :root {{
      --rv-fg: var(--foreground, #f3f4f6);
      --rv-muted: var(--muted-foreground, #9ca3af);
      --rv-card: var(--card, #18181b);
      --rv-subtle: var(--secondary, #27272a);
      --rv-border: var(--border, #2e2e34);
      --rv-danger: var(--destructive, #f87171);
      --rv-warn: var(--warning, #fbbf24);
      --rv-ok: var(--success, #4ade80);
    }}
  }}
  * {{ box-sizing: border-box; }}
  body {{
    margin: 0;
    padding: 0;
    font-family: var(--rv-sans);
    color: var(--rv-fg);
    line-height: 1.55;
    font-size: 14px;
  }}
  .wrap {{ max-width: 960px; margin: 0 auto; display: flex; flex-direction: column; gap: 16px; }}
  .hero {{
    background: var(--rv-card);
    border: 1px solid var(--rv-border);
    border-left: 5px solid var(--rv-primary);
    border-radius: var(--rv-radius);
    padding: 16px 18px;
  }}
  .hero.verdict-ready {{ border-left-color: var(--rv-ok); }}
  .hero.verdict-fail {{ border-left-color: var(--rv-danger); }}
  .hero.verdict-blocked {{ border-left-color: var(--rv-warn); }}
  .hero.verdict-progress {{ border-left-color: var(--rv-info); }}
  .hero-top {{ display: flex; flex-wrap: wrap; justify-content: space-between; align-items: center; gap: 8px; }}
  .hero-verdict {{ font-size: 18px; font-weight: 700; display: flex; align-items: center; gap: 10px; }}
  .hero-meta {{ font-size: 12px; color: var(--rv-muted); font-family: var(--rv-mono); }}
  .hero-hint {{ margin-top: 6px; color: var(--rv-muted); font-size: 13px; }}
  .early-banner {{
    margin-top: 10px; padding: 8px 12px; border-radius: 8px;
    background: var(--rv-danger-bg); color: var(--rv-danger); font-size: 13px; font-weight: 500;
  }}
  .kpi-row {{ display: grid; grid-template-columns: repeat(4, minmax(0, 1fr)); gap: 10px; margin-top: 14px; }}
  @media (max-width: 600px) {{ .kpi-row {{ grid-template-columns: repeat(2, minmax(0, 1fr)); }} }}
  .kpi {{
    background: var(--rv-subtle); border-radius: 8px; padding: 10px 12px;
    border: 1px solid var(--rv-border);
  }}
  .kpi-num {{ font-size: 20px; font-weight: 700; line-height: 1.2; }}
  .kpi-num.danger {{ color: var(--rv-danger); }}
  .kpi-num.warn {{ color: var(--rv-warn); }}
  .kpi-num.ok {{ color: var(--rv-ok); }}
  .kpi-label {{ font-size: 12px; color: var(--rv-muted); margin-top: 2px; }}

  .section-title {{ font-size: 15px; font-weight: 700; margin: 4px 0 8px; display: flex; justify-content: space-between; align-items: center; flex-wrap: wrap; gap: 8px; }}
  .dim-grid {{ display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 12px; }}
  @media (max-width: 640px) {{ .dim-grid {{ grid-template-columns: 1fr; }} }}
  .dim-card {{
    display: flex; flex-direction: column; gap: 6px;
    text-decoration: none; color: inherit;
    background: var(--rv-card); border: 1px solid var(--rv-border);
    border-radius: var(--rv-radius); padding: 14px;
    transition: border-color 0.15s ease;
  }}
  .dim-card:hover {{ border-color: var(--rv-primary); }}
  .dim-card.st-fail-border {{ border-left: 4px solid var(--rv-danger); }}
  .dim-card.st-blocked-border {{ border-left: 4px solid var(--rv-warn); }}
  .dim-card.st-pass-border {{ border-left: 4px solid var(--rv-ok); }}
  .dim-card.st-na-border {{ opacity: 0.78; }}
  .dim-card-top {{ display: flex; justify-content: space-between; align-items: flex-start; gap: 8px; }}
  .dim-title {{ font-weight: 600; font-size: 14px; }}
  .dim-question {{ font-size: 12px; color: var(--rv-muted); }}
  .dim-summary {{ font-size: 13px; }}
  .dim-meta {{ display: flex; justify-content: space-between; align-items: center; gap: 8px; margin-top: 2px; flex-wrap: wrap; }}
  .dim-pills {{ display: flex; gap: 6px; flex-wrap: wrap; }}
  .dim-ratio {{ font-size: 12px; color: var(--rv-muted); font-family: var(--rv-mono); }}
  .bar {{ height: 5px; border-radius: 99px; background: var(--rv-subtle); overflow: hidden; margin-top: 4px; }}
  .bar-fill {{ height: 100%; border-radius: 99px; }}
  .st-pass-bg {{ background: var(--rv-ok); }}
  .st-fail-bg {{ background: var(--rv-danger); }}
  .st-blocked-bg {{ background: var(--rv-warn); }}
  .st-pending-bg {{ background: var(--rv-info); }}

  .toolbar {{ display: flex; flex-wrap: wrap; gap: 8px; align-items: center; }}
  .filter-btn {{
    border: 1px solid var(--rv-border); background: var(--rv-card); color: var(--rv-fg);
    border-radius: 999px; padding: 5px 12px; font-size: 12px; cursor: pointer; font-family: inherit;
  }}
  .filter-btn.active {{ background: var(--rv-primary); color: #fff; border-color: var(--rv-primary); }}

  .dim-section {{
    background: var(--rv-card); border: 1px solid var(--rv-border);
    border-radius: var(--rv-radius); padding: 16px;
    display: flex; flex-direction: column; gap: 12px;
  }}
  .dim-section.dim-skipped {{ padding: 12px 16px; opacity: 0.78; }}
  .dim-head {{ display: flex; justify-content: space-between; align-items: flex-start; gap: 10px; }}
  .dim-head h3 {{ margin: 0; font-size: 15px; }}
  .muted {{ color: var(--rv-muted); font-size: 13px; }}
  .small {{ font-size: 12px; }}
  .sub-label {{ font-size: 12px; font-weight: 700; text-transform: uppercase; letter-spacing: 0.03em; color: var(--rv-muted); margin-bottom: 6px; }}

  .badge {{
    display: inline-block; padding: 2px 8px; border-radius: 999px; font-size: 11px; font-weight: 600; white-space: nowrap;
  }}
  .st-pass {{ background: var(--rv-ok-bg); color: var(--rv-ok); }}
  .st-fail {{ background: var(--rv-danger-bg); color: var(--rv-danger); }}
  .st-blocked {{ background: var(--rv-warn-bg); color: var(--rv-warn); }}
  .st-na {{ background: var(--rv-subtle); color: var(--rv-muted); }}
  .st-pending {{ background: var(--rv-info-bg); color: var(--rv-info); }}
  .sev-p0, .sev-p1 {{ background: var(--rv-danger-bg); color: var(--rv-danger); }}
  .sev-p2 {{ background: var(--rv-warn-bg); color: var(--rv-warn); }}
  .sev-p3 {{ background: var(--rv-info-bg); color: var(--rv-info); }}

  .pill {{ display: inline-block; padding: 2px 7px; border-radius: 6px; font-size: 11px; font-weight: 600; }}
  .pill-danger {{ background: var(--rv-danger-bg); color: var(--rv-danger); }}
  .pill-warn {{ background: var(--rv-warn-bg); color: var(--rv-warn); }}
  .pill-amber {{ background: var(--rv-warn-bg); color: var(--rv-warn); }}
  .pill-ok {{ background: var(--rv-ok-bg); color: var(--rv-ok); }}
  .pill-muted {{ background: var(--rv-subtle); color: var(--rv-muted); }}

  .opt-list {{ display: flex; flex-direction: column; gap: 10px; }}
  .finding-card {{
    background: var(--rv-subtle); border: 1px solid var(--rv-border);
    border-left: 4px solid var(--rv-warn); border-radius: 8px; padding: 12px 14px;
  }}
  .finding-card.sev-p0-border, .finding-card.sev-p1-border {{ border-left-color: var(--rv-danger); }}
  .finding-card.sev-p3-border {{ border-left-color: var(--rv-info); }}
  .finding-head {{ display: flex; flex-wrap: wrap; align-items: center; gap: 8px; margin-bottom: 6px; }}
  .rule-tag, .loc-tag, .ts-tag {{
    font-family: var(--rv-mono); font-size: 11.5px; background: var(--rv-code-bg);
    padding: 2px 6px; border-radius: 4px;
  }}
  .finding-problem {{ font-weight: 600; font-size: 14px; margin-bottom: 8px; }}
  .finding-grid {{ display: flex; flex-direction: column; gap: 5px; font-size: 13px; }}
  .ui-comparison {{ display: grid; grid-template-columns: repeat(auto-fit, minmax(min(240px, 100%), 1fr)); gap: 12px; margin-top: 12px; }}
  .ui-audit-text {{ white-space: pre-wrap; overflow-wrap: anywhere; margin: 4px 0 12px; }}
  .ui-audit img, .ui-comparison img {{ display: block; max-width: 100%; height: auto; }}
  .design-decisions {{ display: flex; flex-direction: column; gap: 12px; margin-top: 12px; }}
  .design-decision {{ background: var(--rv-subtle); border: 1px solid var(--rv-border); border-radius: 8px; padding: 12px 14px; }}
  .table-scroll {{ overflow-x: auto; margin: 8px 0; }}
  .decision-matrix {{ border-collapse: collapse; font-size: 12.5px; min-width: 100%; }}
  .decision-matrix th, .decision-matrix td {{ border: 1px solid var(--rv-border); padding: 5px 8px; text-align: left; vertical-align: top; }}
  .decision-matrix th.chosen {{ background: var(--rv-ok-bg); color: var(--rv-ok); }}
  .decision-matrix td.gain {{ color: var(--rv-ok); font-weight: 600; }}
  .decision-matrix td.regress {{ background: var(--rv-danger-bg); color: var(--rv-danger); font-weight: 600; }}
  .fg-item {{ display: grid; grid-template-columns: 76px 1fr; gap: 8px; }}
  .fg-label {{ color: var(--rv-muted); font-weight: 600; font-size: 12px; }}
  .fg-fix {{ font-weight: 500; }}

  .ok-banner {{ padding: 9px 12px; border-radius: 8px; background: var(--rv-ok-bg); color: var(--rv-ok); font-size: 13px; font-weight: 500; }}
  .info-banner {{ padding: 9px 12px; border-radius: 8px; background: var(--rv-info-bg); color: var(--rv-info); font-size: 13px; }}
  .gap-box {{
    padding: 10px 14px; border-radius: 8px; background: var(--rv-warn-bg);
    border: 1px solid rgba(217, 119, 6, 0.25); font-size: 13px;
  }}
  .gap-box ul {{ margin: 4px 0 0 18px; padding: 0; }}

  .rules-details, .timeline-details {{
    border-top: 1px solid var(--rv-border); padding-top: 10px;
  }}
  .rules-details summary, .timeline-details summary {{
    cursor: pointer; font-size: 13px; font-weight: 600; color: var(--rv-muted); user-select: none;
  }}
  .rule-group {{ margin-top: 10px; }}
  .rule-group-title {{ font-size: 12px; font-weight: 700; color: var(--rv-muted); margin-bottom: 4px; }}
  .rule-table {{ width: 100%; border-collapse: collapse; font-size: 12.5px; }}
  .rule-table th, .rule-table td {{
    text-align: left; padding: 7px 8px; border-bottom: 1px solid var(--rv-border); vertical-align: top;
  }}
  .rule-table th {{ color: var(--rv-muted); font-weight: 600; background: var(--rv-subtle); }}
  .auto-na-note {{ margin-top: 8px; font-size: 12px; color: var(--rv-muted); }}
  .auto-na-note ul {{ margin: 4px 0 0 18px; padding: 0; }}
  .timeline-list {{ list-style: none; padding: 0; margin: 8px 0 0; display: flex; flex-direction: column; gap: 5px; font-size: 12.5px; }}
  .round-tag {{ font-family: var(--rv-mono); font-size: 11px; color: var(--rv-muted); }}
  .journey-card {{
    background: var(--rv-card); border: 1px solid var(--rv-border);
    border-radius: var(--rv-radius); padding: 14px 16px;
    display: flex; flex-direction: column; gap: 10px;
  }}
  .journey-title {{ font-weight: 700; font-size: 14px; display: flex; align-items: center; gap: 6px; flex-wrap: wrap; }}
  .journey-compare {{ display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 10px; }}
  @media (max-width: 640px) {{ .journey-compare {{ grid-template-columns: 1fr; }} }}
  .journey-col {{
    background: var(--rv-subtle); border: 1px solid var(--rv-border);
    border-radius: 8px; padding: 10px 12px;
  }}
  .journey-col-warn {{ border-left: 3px solid var(--rv-danger); }}
  .step-list {{ list-style: none; margin: 0; padding: 0; display: flex; flex-direction: column; gap: 5px; font-size: 12.5px; }}
  .step-list li {{ display: flex; gap: 7px; align-items: flex-start; }}
  .step-num {{
    flex: 0 0 auto; width: 18px; height: 18px; border-radius: 999px;
    background: var(--rv-code-bg); color: var(--rv-fg); font-family: var(--rv-mono);
    font-size: 11px; font-weight: 700; display: inline-flex; align-items: center; justify-content: center; margin-top: 1px;
  }}
  .journey-gap {{ font-size: 13px; padding: 8px 12px; border-radius: 8px; background: var(--rv-subtle); border: 1px solid var(--rv-border); }}
  .ap-grid {{ display: flex; flex-wrap: wrap; gap: 6px; }}
  .ap-chip {{ font-size: 11.5px; padding: 3px 8px; border-radius: 6px; font-weight: 600; }}
  .ap-found {{ background: var(--rv-danger-bg); color: var(--rv-danger); }}
  .ap-clear {{ background: var(--rv-ok-bg); color: var(--rv-ok); }}
  .ap-na {{ background: var(--rv-subtle); color: var(--rv-muted); }}
  .obs-grid {{ display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 8px; }}
  @media (max-width: 600px) {{ .obs-grid {{ grid-template-columns: 1fr; }} }}
  .obs-item {{ background: var(--rv-subtle); border: 1px solid var(--rv-border); border-radius: 8px; padding: 8px 10px; }}
  .obs-top {{ display: flex; justify-content: space-between; align-items: center; gap: 6px; font-size: 12.5px; font-weight: 600; }}
  .ux-cov-box {{ border-top: 1px solid var(--rv-border); padding-top: 10px; }}
  .ux-grid {{ display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 7px; }}
  @media (max-width: 600px) {{ .ux-grid {{ grid-template-columns: 1fr; }} }}
  .ux-tile {{ background: var(--rv-subtle); border: 1px solid var(--rv-border); border-radius: 7px; padding: 7px 10px; font-size: 12px; }}
  .ux-tile-fail {{ border-left: 3px solid var(--rv-danger); }}
  .ux-tile-warn {{ border-left: 3px solid var(--rv-warn); }}
  .ux-tile-ok {{ border-left: 3px solid var(--rv-ok); }}
  .ux-tile-top {{ display: flex; justify-content: space-between; align-items: center; gap: 6px; }}
  .ux-tile-nums {{ color: var(--rv-muted); font-size: 11.5px; margin-top: 2px; }}
  .ux-tile-ids {{ font-size: 11px; margin-top: 3px; font-family: var(--rv-mono); }}
  .ux-fail-ids {{ color: var(--rv-danger); font-weight: 600; }}
  .ux-unv-ids {{ color: var(--rv-warn); }}
  .design-strip {{ display: flex; flex-wrap: wrap; gap: 6px; align-items: center; padding: 8px 10px; border-radius: 8px; background: var(--rv-subtle); border: 1px solid var(--rv-border); }}
  .hidden {{ display: none !important; }}
</style>
</head>
<body>
<div class="wrap">
  <header class="hero {verdict_cls}">
    <div class="hero-top">
      <div class="hero-verdict">
        <span class="badge {'st-pass' if verdict == 'READY' else ('st-fail' if verdict == 'NOT_READY' else ('st-pending' if verdict == 'IN_PROGRESS' else 'st-blocked'))}">{esc(verdict_label)}</span>
        <span>{esc(headline)}</span>
      </div>
      <div class="hero-meta">{esc(manifest.get('run_id', ''))} · Round {esc(manifest.get('current_round', 1))} · {esc(manifest.get('mode', ''))}/{esc(manifest.get('level', ''))}</div>
    </div>
    <div class="hero-hint">{esc(verdict_hint)}</div>
    <div class="hero-meta" style="margin-top:6px;">范围：{esc(scope_desc)}{esc(overlay_badge)}</div>
    {early_banner}
    <div class="kpi-row">
      <div class="kpi"><div class="kpi-num {'danger' if total_blocking else 'ok'}">{total_blocking}</div><div class="kpi-label">阻断必改（P0/P1）</div></div>
      <div class="kpi"><div class="kpi-num {'warn' if total_optimize else ''}">{total_optimize}</div><div class="kpi-label">建议优化（P2/P3）</div></div>
      <div class="kpi"><div class="kpi-num ok">{total_passed_rules}/{total_active_rules}</div><div class="kpi-label">规则已通过</div></div>
      <div class="kpi"><div class="kpi-num {'warn' if total_gaps else ''}">{total_gaps}</div><div class="kpi-label">缺口 / 未验证项</div></div>
    </div>
  </header>

  <div>
    <div class="section-title">
      <span>各维度现状与待优化总览（点击卡片直达详情）</span>
    </div>
    <div class="dim-grid">
      {"".join(overview_cards)}
    </div>
  </div>

  {journey_section}

  <div>
    <div class="section-title">
      <span>分维度优化建议与逐条核验明细</span>
      <div class="toolbar">
        <button class="filter-btn active" data-filter="all">全部显示</button>
        <button class="filter-btn" data-filter="issues-only">只看有问题/待补证维度</button>
        <button class="filter-btn" data-filter="blocking">只看阻断 P0/P1</button>
      </div>
    </div>
    <div style="display:flex;flex-direction:column;gap:12px;">
      {"".join(detail_sections)}
      {gate_block}
    </div>
  </div>

  <div class="dim-section">
    {timeline_block}
  </div>
</div>

<script>
(function () {{
  const buttons = document.querySelectorAll('.filter-btn');
  const sections = document.querySelectorAll('.dim-section[data-dim]');
  const cards = document.querySelectorAll('.finding-card');
  buttons.forEach(btn => {{
    btn.addEventListener('click', () => {{
      buttons.forEach(b => b.classList.remove('active'));
      btn.classList.add('active');
      const mode = btn.getAttribute('data-filter');
      sections.forEach(sec => {{
        if (mode === 'all') {{
          sec.classList.remove('hidden');
        }} else if (mode === 'issues-only') {{
          sec.classList.toggle('hidden', sec.getAttribute('data-has-issues') !== 'true');
        }} else if (mode === 'blocking') {{
          const hasBlocking = sec.querySelectorAll('.finding-card[data-sev="blocking"]').length > 0;
          sec.classList.toggle('hidden', !hasBlocking);
        }}
      }});
      cards.forEach(card => {{
        if (mode === 'blocking') {{
          card.classList.toggle('hidden', card.getAttribute('data-sev') !== 'blocking');
        }} else {{
          card.classList.remove('hidden');
        }}
      }});
    }});
  }});
}})();
</script>
</body>
</html>
"""
