from __future__ import annotations

import copy
import importlib.util
import sys
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


def load(name: str, rel: str):
    spec = importlib.util.spec_from_file_location(name, ROOT / rel)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


def score(value: int, evidence: str = "S01 observed") -> dict:
    return {"score": value, "evidence": evidence}


def sample_findings() -> list[dict]:
    return [
        {"finding_id": "F01", "finding_kind": "quality", "change_scope": "major", "rule_id": "UX-VIS-06"},
        {"finding_id": "F02", "finding_kind": "gate", "change_scope": "local", "rule_id": "UX-COLOR-01"},
    ]


def sample_review() -> dict:
    return {
        "evaluation": {
            "decisions": [{
                "decision_id": "D01",
                "question": "经营全景应如何同时表达门店空间分布与经营异常？",
                "finding_ids": ["F01"],
                "scenario": "空间与关系工具",
                "weights": {"O1": 3, "O3": 3, "O5": 2, "O8": 1},
                "candidates": [
                    {"candidate_id": "C0", "kind": "as_is", "label": "沙盘", "gate_violations": ["UX-COLOR-01"],
                     "scores": {"O1": score(4), "O3": score(3), "O5": score(3), "O8": score(4)}},
                    {"candidate_id": "C1", "kind": "refine", "label": "沙盘 + 异常图层", "gate_violations": [],
                     "scores": {"O1": score(4), "O3": score(4), "O5": score(4), "O8": score(3)}},
                    {"candidate_id": "C2", "kind": "alternative", "label": "表格", "gate_violations": [],
                     "scores": {"O1": score(2), "O3": score(4), "O5": score(4), "O8": score(3)}},
                ],
                "chosen": "C1",
                "preserved": ["沙盘空间布局"],
                "gains": "O3 异常双编码；O5 图层分组",
                "regressions": [{"dimension": "O8", "justification": "新增图层控件，换取异常可发现性"}],
                "cost_risk": "图层状态管理",
                "escalate": False,
                "recheck": "10 秒内定位全部异常门店",
            }],
        },
    }


class DesignEvaluationValidatorTests(unittest.TestCase):
    def setUp(self) -> None:
        self.runner = load("review_runner", "scripts/review_runner.py")

    def errors(self, review: dict, findings: list[dict] | None = None) -> list[str]:
        return self.runner.validate_design_evaluation("ui_ux_experience", review, sample_findings() if findings is None else findings)

    def decision(self, review: dict) -> dict:
        return review["evaluation"]["decisions"][0]

    def test_valid_decision_passes(self) -> None:
        self.assertEqual([], self.errors(sample_review()))

    def test_legacy_payload_without_evaluation_still_passes(self) -> None:
        self.assertEqual([], self.errors({}, [{"finding_id": "F01", "rule_id": "UX-VIS-05"}]))

    def test_major_finding_requires_evaluation(self) -> None:
        errors = self.errors({})
        self.assertTrue(any("required for major design changes: F01" in e for e in errors), errors)

    def test_major_finding_must_be_referenced(self) -> None:
        review = sample_review()
        self.decision(review)["finding_ids"] = ["F02"]
        errors = self.errors(review)
        self.assertTrue(any("major finding 'F01'" in e for e in errors), errors)

    def test_invalid_kind_and_scope_rejected(self) -> None:
        findings = [{"finding_id": "F01", "finding_kind": "style", "change_scope": "huge"}]
        errors = self.errors({}, findings)
        self.assertTrue(any("finding_kind" in e for e in errors), errors)
        self.assertTrue(any("change_scope" in e for e in errors), errors)

    def test_requires_exactly_one_as_is(self) -> None:
        review = sample_review()
        self.decision(review)["candidates"][0]["kind"] = "refine"
        errors = self.errors(review)
        self.assertTrue(any("exactly one kind=as_is" in e for e in errors), errors)

    def test_alternative_requires_refine_candidate(self) -> None:
        review = sample_review()
        decision = self.decision(review)
        decision["candidates"] = [c for c in decision["candidates"] if c["kind"] != "refine"]
        decision["chosen"] = "C2"
        decision["regressions"] = [{"dimension": "O1", "justification": "x"}, {"dimension": "O8", "justification": "y"}]
        decision["escalate"] = True
        errors = self.errors(review)
        self.assertTrue(any("without comparing a kind=refine" in e for e in errors), errors)

    def test_gate_violating_candidate_cannot_be_chosen(self) -> None:
        review = sample_review()
        self.decision(review)["candidates"][1]["gate_violations"] = ["UX-STATE-01"]
        errors = self.errors(review)
        self.assertTrue(any("violates design gates" in e for e in errors), errors)

    def test_scores_need_anchor_range_and_evidence(self) -> None:
        review = sample_review()
        scores = self.decision(review)["candidates"][1]["scores"]
        scores["O1"] = {"score": 7, "evidence": "x"}
        scores["O3"] = {"score": 4, "evidence": " "}
        scores["O6"] = score(3)
        errors = self.errors(review)
        self.assertTrue(any("O1.score must be an integer 1–5" in e for e in errors), errors)
        self.assertTrue(any("O3.evidence is required" in e for e in errors), errors)
        self.assertTrue(any("O6 is not a declared weighted dimension" in e for e in errors), errors)

    def test_weights_must_be_declared(self) -> None:
        review = sample_review()
        self.decision(review)["weights"] = {}
        errors = self.errors(review)
        self.assertTrue(any("weights must declare" in e for e in errors), errors)

    def test_unjustified_regression_rejected(self) -> None:
        review = sample_review()
        self.decision(review)["regressions"] = []
        errors = self.errors(review)
        self.assertTrue(any("must justify O8 (4 → 3)" in e for e in errors), errors)

    def test_core_regression_requires_escalation(self) -> None:
        review = sample_review()
        decision = self.decision(review)
        decision["chosen"] = "C2"
        decision["regressions"] = [{"dimension": "O1", "justification": "x"}, {"dimension": "O8", "justification": "y"}]
        errors = self.errors(review)
        self.assertTrue(any("core dimension(s) O1" in e for e in errors), errors)
        decision["escalate"] = True
        self.assertEqual([], self.errors(review))

    def test_preserved_and_gains_required_when_changing(self) -> None:
        review = sample_review()
        decision = self.decision(review)
        decision["preserved"] = []
        decision["gains"] = ""
        errors = self.errors(review)
        self.assertTrue(any("preserved must list" in e for e in errors), errors)
        self.assertTrue(any("gains must state" in e for e in errors), errors)

    def test_keeping_as_is_is_a_valid_decision(self) -> None:
        review = sample_review()
        decision = self.decision(review)
        decision["candidates"][0]["gate_violations"] = []
        decision["chosen"] = "C0"
        decision.pop("preserved")
        decision.pop("gains")
        self.assertEqual([], self.errors(review))

    def test_self_reported_aggregate_score_rejected(self) -> None:
        review = sample_review()
        self.decision(review)["candidates"][1]["total_score"] = 9.5
        errors = self.errors(review)
        self.assertTrue(any("total_score is not accepted" in e for e in errors), errors)

    def test_unknown_finding_reference_rejected(self) -> None:
        review = sample_review()
        self.decision(review)["finding_ids"] = ["F01", "F99"]
        errors = self.errors(review)
        self.assertTrue(any("unknown finding 'F99'" in e for e in errors), errors)


class DesignEvaluationReportTests(unittest.TestCase):
    def setUp(self) -> None:
        self.report = load("review_report_html", "scripts/review_report_html.py")

    def test_decision_matrix_renders_gains_regressions_and_reference_score(self) -> None:
        review = sample_review()
        decision = review["evaluation"]["decisions"][0]
        decision["chosen"] = "C2"
        decision["escalate"] = True
        html = self.report._render_design_decisions({"meta": {"ui_ux_review": review}})
        self.assertIn("设计决策", html)
        self.assertIn("D01", html)
        self.assertIn("业务语义保真", html)
        self.assertIn("(-2)", html)
        self.assertIn("regress", html)
        self.assertIn("核心维度 O1", html)
        self.assertIn("不覆盖门禁与核心维度退化", html)
        self.assertIn("沙盘空间布局", html)
        # weighted reference for C1: (4*3 + 4*3 + 4*2 + 3*1) / 9
        self.assertIn(f"{(12 + 12 + 8 + 3) / 9:.2f}", html)

    def test_no_evaluation_renders_nothing(self) -> None:
        self.assertEqual("", self.report._render_design_decisions({"meta": {"ui_ux_review": {}}}))
        self.assertEqual("", self.report._render_design_decisions(None))


class DesignLayerDocsTests(unittest.TestCase):
    def test_skill_entry_states_three_layers_and_six_steps(self) -> None:
        text = (ROOT / "skills/engineering-ui-ux-audit/SKILL.md").read_text(encoding="utf-8")
        for token in ("Layer 1", "Layer 2", "Layer 3", "Understand", "Observe", "Evaluate", "Explore", "Compare", "Decide"):
            self.assertIn(token, text)
        for rid in (f"R{i:02d}" for i in range(1, 14)):
            self.assertIn(f"| {rid} |", text)

    def test_every_ux_rule_has_a_declared_nature(self) -> None:
        gates = (ROOT / "references/ui-ux-gates.md").read_text(encoding="utf-8")
        rules = (ROOT / "references/ui-ux-rules.md").read_text(encoding="utf-8")
        import re

        ids = re.findall(r"^### (UX-[A-Z0-9]+-\d{2})", rules, re.MULTILINE)
        self.assertEqual(70, len(ids))
        listed: set[str] = set(re.findall(r"`(UX-[A-Z0-9]+-\d{2})`", gates))
        for start, end in re.findall(r"`(UX-[A-Z0-9]+-\d{2})`\.\.`(\d{2})`", gates):
            group, first = start.rsplit("-", 1)
            listed.update(f"{group}-{n:02d}" for n in range(int(first), int(end) + 1))
        for rule_list in re.findall(r"`(UX-[A-Z0-9]+)-(\d{2})`((?:、`\d{2}`)+)", gates):
            group, first, rest = rule_list
            listed.update(f"{group}-{n}" for n in [first, *re.findall(r"`(\d{2})`", rest)])
        self.assertEqual(set(), set(ids) - listed)


if __name__ == "__main__":
    unittest.main()
