from __future__ import annotations

import importlib.util
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts/ui_experience_record.py"


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


class ExperienceRecordTests(unittest.TestCase):
    def setUp(self):
        self.m = load("ee_experience_test", SCRIPT)
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.record = self.root / "experience.json"
        self.stage = self.root / "stage.json"

    def cli(self, *args):
        return subprocess.run([sys.executable, str(SCRIPT), *map(str, args)], capture_output=True, text=True)

    def rows(self, planning=False):
        if planning:
            return {h: {"status": "PLANNED", "note": f"{label}：方案考虑", "recheck": f"实际走查 {h}"}
                    for h, label in self.m.HEURISTICS.items()}
        return {h: {"status": "PASS", "note": f"{label}：实测观察", "evidence": f"S01/{h}"}
                for h, label in self.m.HEURISTICS.items()}

    def append(self, stage, *, rows=None):
        self.stage.write_text(json.dumps({"summary": "审批人能核对依据", "evidence": ["状态 S01"],
                                         "open_items": [], "next_step": "下阶段",
                                         "version": "test-head",
                                         "heuristics": rows if rows is not None else self.rows(stage != "build")},
                                        ensure_ascii=False))
        return self.cli("append", self.record, "--stage", stage, "--input", self.stage)

    def init_record(self):
        return self.cli("init", self.record, "--scenario", "existing_feature",
                        "--title", "订单审批", "--actor", "审批人", "--goal", "核对依据并审批")

    def test_stage_order_and_revision_visibility(self):
        self.assertEqual(0, self.init_record().returncode)
        self.assertEqual(2, self.init_record().returncode)
        self.assertEqual(2, self.append("design").returncode)
        self.assertEqual(0, self.append("research").returncode)
        self.assertEqual(2, self.cli("check", self.record, "--through", "design").returncode)
        self.assertEqual(0, self.append("design").returncode)
        self.assertEqual(0, self.cli("check", self.record, "--through", "design").returncode)
        self.assertEqual(0, self.append("build").returncode)
        self.assertEqual(0, self.cli("check", self.record, "--through", "build").returncode)
        self.assertEqual(0, self.append("design").returncode)
        self.assertEqual(2, self.cli("check", self.record, "--through", "build").returncode)
        md = self.record.with_suffix(".md").read_text()
        self.assertIn("新手会用，熟手高效", md)
        self.assertIn("需要帮助时找得到", md)
        self.assertEqual(4, len(json.loads(self.record.read_text())["events"]))

    def test_no_missing_or_premature_verified_rows(self):
        self.assertEqual(0, self.init_record().returncode)
        self.assertEqual(2, self.append("research", rows=self.rows()).returncode)
        rows = self.rows(True)
        rows.pop("H10")
        self.assertEqual(2, self.append("research", rows=rows).returncode)
        self.assertEqual([], json.loads(self.record.read_text())["events"])
        rows = self.rows(True)
        rows["H10"] = {"status": "UNVERIFIED", "note": "未观察帮助入口"}
        self.assertEqual(2, self.append("research", rows=rows).returncode)

    def test_review_evidence_and_issue_links(self):
        rows = self.rows()
        rows["H07"] = {"status": "ISSUE", "note": "重复操作慢", "evidence": "S02", "finding_ids": ["F1"]}
        self.assertFalse(self.m.validate_heuristics(rows, finding_ids={"F1"}, require_observed=True))
        self.assertTrue(self.m.validate_heuristics(rows, finding_ids=set(), require_observed=True))
        rows["H06"].pop("evidence")
        self.assertTrue(self.m.validate_heuristics(rows, finding_ids={"F1"}))

    def test_report_and_record_source(self):
        report = load("ee_experience_html_test", ROOT / "scripts/review_report_html.py")
        runner = load("ee_experience_runner_test", ROOT / "scripts/review_runner.py")
        rows = self.rows()
        rows["H07"] = {"status": "ISSUE", "note": "重复操作慢 <script>", "evidence": "S02", "finding_ids": ["F1"]}
        review = {"heuristics": rows, "process_record": {"source": "existing", "path": "missing.json", "note": "已查阅"}}
        self.assertTrue(runner.validate_experience_review("ui_ux_experience", review, [{"finding_id": "F1"}], "PASS", self.root))
        review["process_record"] = {"source": "review_only", "note": "历史未提供"}
        self.assertFalse(runner.validate_experience_review("ui_ux_experience", review, [{"finding_id": "F1"}], "PASS", self.root))
        self.assertTrue(runner.validate_experience_review("ui_ux_experience", review, [{"finding_id": "F1"}], "PASS", self.root, "experience.json"))
        self.assertEqual(0, self.init_record().returncode)
        self.assertEqual(0, self.append("research").returncode)
        self.assertEqual(0, self.append("design").returncode)
        linked = {**review, "process_record": {"source": "existing", "path": "experience.json", "note": "已读取方案"}}
        self.assertTrue(runner.validate_experience_review("ui_ux_experience", linked, [{"finding_id": "F1"}], "PASS", self.root, "experience.json"))
        self.assertEqual(0, self.append("build").returncode)
        self.assertFalse(runner.validate_experience_review("ui_ux_experience", linked, [{"finding_id": "F1"}], "PASS", self.root, "experience.json"))
        rendered_record = report._render_experience_record({"meta": {"ui_ux_review": linked}})
        self.assertIn("已记录的过程", rendered_record)
        self.assertIn("研究与问题", rendered_record)
        self.assertIn("实现与实际走查", rendered_record)
        html = report._render_experience_record({"meta": {"ui_ux_review": review}})
        self.assertIn("仅本次独立审查", html)
        self.assertIn("需要帮助时找得到", html)
        self.assertIn("&lt;script&gt;", html)
        self.assertIn("F1", html)
        self.assertNotIn("<script>", html)

if __name__ == "__main__":
    unittest.main()
