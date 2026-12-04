from __future__ import annotations

import copy
import importlib.util
import io
import json
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


def load_mod(name: str, rel: str):
    spec = importlib.util.spec_from_file_location(name, ROOT / rel)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


def git(cwd: Path, *args: str) -> str:
    proc = subprocess.run(["git", "-C", str(cwd), *args], capture_output=True, text=True, check=False)
    if proc.returncode != 0:
        raise RuntimeError(f"git {' '.join(args)} failed: {proc.stderr}")
    return proc.stdout.strip()


def valid_candidate() -> dict:
    return {
        "schema_version": "1",
        "case_id": "CORR-9999",
        "task_id": "test-task",
        "status": "validated",
        "recurrence_count": 2,
        "prior_incident_refs": ["git:1111111", "git:2222222"],
        "fix_level": "lint_ci",
        "higher_level_rejected_because": "Markdown docs have no compile step.",
        "enforcer": "scripts/skill_doctor.py::check_pipeline_doc_consistency",
        "regression_proof": {
            "historical_ref": "git:a0f4e04",
            "command": "pytest -q tests/test_correct_and_metrics.py",
            "expected_failure": "Reports 5 stale RV-* counts",
        },
    }


class StructuredCorrectionTests(unittest.TestCase):
    def setUp(self) -> None:
        self.cc = load_mod("correct_check", "scripts/correct_check.py")
        self.doctor = load_mod("skill_doctor", "scripts/skill_doctor.py")

    def test_no_evolution_needed_passes_minimal(self) -> None:
        errs = self.cc.validate_candidate({"schema_version": "1", "case_id": "C-0", "task_id": "T-0", "status": "no_evolution_needed"})
        self.assertEqual([], errs)

    def test_valid_structural_candidate_passes(self) -> None:
        self.assertEqual([], self.cc.validate_candidate(valid_candidate(), repo_root=ROOT))

    def test_recurring_doc_only_fix_is_rejected(self) -> None:
        cand = valid_candidate()
        cand["fix_level"] = "doc"
        errs = self.cc.validate_candidate(cand, repo_root=ROOT)
        self.assertTrue(any("cannot use fix_level='doc'" in e for e in errs), errs)

    def test_one_off_doc_fix_needs_higher_level_justification(self) -> None:
        cand = {
            "schema_version": "1", "case_id": "C-1", "task_id": "T-1", "status": "candidate",
            "recurrence_count": 1, "prior_incident_refs": ["pr:#10"], "fix_level": "doc",
        }
        errs = self.cc.validate_candidate(cand)
        self.assertTrue(any("higher_level_rejected_because" in e for e in errs), errs)
        cand["higher_level_rejected_because"] = "Pure judgment call on copy tone."
        self.assertEqual([], self.cc.validate_candidate(cand))

    def test_structural_fix_without_regression_proof_is_rejected(self) -> None:
        cand = valid_candidate()
        del cand["regression_proof"]
        errs = self.cc.validate_candidate(cand, repo_root=ROOT)
        self.assertTrue(any("requires regression_proof" in e for e in errs), errs)

    def test_missing_local_enforcer_file_is_rejected(self) -> None:
        cand = valid_candidate()
        cand["enforcer"] = "scripts/does_not_exist.py::check_x"
        errs = self.cc.validate_candidate(cand, repo_root=ROOT)
        self.assertTrue(any("does not exist" in e for e in errs), errs)

    def test_enforcers_table_rejects_recurring_doc_rule_and_validates_ee_table(self) -> None:
        bad = {
            "schema_version": "1",
            "rules": [
                {"rule_id": "R1", "rule": "remember X", "fix_level": "doc", "enforcer": "", "recurrence_count": 2},
                {"rule_id": "R2", "rule": "retired", "status": "retired"},
            ],
        }
        errs, stats = self.cc.validate_enforcers_table(bad, repo_root=ROOT)
        self.assertTrue(any("doc-only rule has recurrence_count=2" in e for e in errs), errs)
        self.assertTrue(any("retired_reason" in e for e in errs), errs)
        self.assertEqual(0.0, stats["enforced_ratio"])

        ee_table = json.loads((ROOT / "data/rule_enforcers.json").read_text(encoding="utf-8"))
        errs, stats = self.cc.validate_enforcers_table(ee_table, repo_root=ROOT)
        self.assertEqual([], errs)
        self.assertEqual(1.0, stats["enforced_ratio"])
        self.assertGreaterEqual(stats["active_rules"], 10)

    def test_repo_evolution_candidates_are_valid(self) -> None:
        cand_dir = ROOT / "data/evolution_candidates"
        files = sorted(cand_dir.glob("*.json"))
        self.assertGreaterEqual(len(files), 2)
        for fp in files:
            data = json.loads(fp.read_text(encoding="utf-8"))
            self.assertEqual([], self.cc.validate_candidate(data, source=fp.name, repo_root=ROOT))

    def test_pipeline_doc_consistency_fails_on_historical_commits(self) -> None:
        """Real regression proof: CORR-0001 check MUST fail on v0.18.0 (e4c19db) and v0.19.0 (a0f4e04), and pass on HEAD."""
        for sha, min_expected_errors in (("e4c19db", 1), ("a0f4e04", 4)):
            cfg = json.loads(git(ROOT, "show", f"{sha}:data/review_pipeline.json"))
            docs = {
                "references/review-pipeline.md": git(ROOT, "show", f"{sha}:references/review-pipeline.md"),
                "skills/engineering-review-release/SKILL.md": git(ROOT, "show", f"{sha}:skills/engineering-review-release/SKILL.md"),
            }
            errs = self.doctor.check_pipeline_doc_consistency_texts(cfg, docs)
            self.assertGreaterEqual(len(errs), min_expected_errors, f"expected drift errors on {sha}, got: {errs}")

        # Must also catch broken reference_slices headings
        live_cfg = json.loads((ROOT / "data/review_pipeline.json").read_text(encoding="utf-8"))
        broken_cfg = copy.deepcopy(live_cfg)
        broken_cfg["lanes"][0]["reference_slices"].append({"file": "checklists.md", "sections": ["Nonexistent Heading XYZ"]})
        ref_texts = {p.name: p.read_text(encoding="utf-8") for p in (ROOT / "references").glob("*.md")}
        errs = self.doctor.check_pipeline_doc_consistency_texts(broken_cfg, {}, ref_texts)
        self.assertTrue(any("Nonexistent Heading XYZ" in e for e in errs), errs)

        # Must pass on current working tree
        live_docs = {
            rel: (ROOT / rel).read_text(encoding="utf-8")
            for rel in ("references/review-pipeline.md", "references/review-rules.md", "skills/engineering-review-release/SKILL.md")
        }
        self.assertEqual([], self.doctor.check_pipeline_doc_consistency_texts(live_cfg, live_docs, ref_texts))

    def test_mine_git_history_runs_on_ee_repo(self) -> None:
        report = self.cc.mine_git_history(ROOT, limit=30)
        self.assertTrue(report["ok"])
        self.assertGreater(report["commits_scanned"], 5)


class MetricsLedgerTests(unittest.TestCase):
    def setUp(self) -> None:
        self.runner = load_mod("review_runner", "scripts/review_runner.py")
        self.tmp = tempfile.TemporaryDirectory()
        self.tmp_path = Path(self.tmp.name)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def run_cli(self, argv: list[str], stdin_data: str | None = None) -> tuple[int, str, str]:
        out, err = io.StringIO(), io.StringIO()
        old_in = sys.stdin
        if stdin_data is not None:
            sys.stdin = io.StringIO(stdin_data)
        try:
            with redirect_stdout(out), redirect_stderr(err):
                code = self.runner.main(argv)
        finally:
            sys.stdin = old_in
        return code, out.getvalue(), err.getvalue()

    def make_repo(self, name: str) -> Path:
        repo = self.tmp_path / name
        repo.mkdir()
        git(repo, "init", "-b", "main")
        git(repo, "config", "user.email", "dev@example.com")
        git(repo, "config", "user.name", "Dev")
        (repo / "app.py").write_text("def hello():\n    return 'v1'\n", encoding="utf-8")
        git(repo, "add", ".")
        git(repo, "commit", "-m", "init")
        git(repo, "checkout", "-b", "feat")
        (repo / "app.py").write_text("def hello():\n    return 'v2'\n", encoding="utf-8")
        git(repo, "add", ".")
        git(repo, "commit", "-m", "feat: v2")
        (repo / ".evolution").mkdir()
        return repo

    def test_finalize_appends_metrics_ledger_and_cli_aggregates_kpis(self) -> None:
        repo = self.make_repo("repo1")
        ledger = repo / ".evolution" / "metrics.jsonl"

        # Run 1: First-pass READY with 0 founder interventions
        s1 = self.tmp_path / "run1"
        code, init_out, _ = self.run_cli([
            "init", "--target", str(repo), "--base", "main",
            "--mode", "pr", "--level", "L1", "--state-dir", str(s1), "--json",
        ])
        self.assertEqual(0, code, init_out)
        head1 = json.loads(init_out)["head_sha"]

        _, nxt_out, _ = self.run_cli(["next", "--run", str(s1), "--emit-prompts", "--json"])
        subs = []
        for d in json.loads(nxt_out)["ready_lanes"]:
            lid = d["lane_id"]
            subs.append({
                "lane_id": lid, "prompt_token": d["prompt_token"], "status": "PASS",
                "summary": f"{lid} ok",
                "checks": [{"id": r, "status": "PASS", "note": "ok"} for r in d["active_rule_ids"]],
                "evidence": ["ok"],
                **({"commands_run": ["pytest -q (exit 0)"]} if lid == "engineering_baseline" else {}),
                **({"meta": {"acceptance": [{"id": "AC1", "expected": "v2", "actual": "v2", "evidence": ["ok"], "status": "PASS"}]}} if lid == "business_acceptance" else {}),
            })
        self.assertEqual(0, self.run_cli(["submit-batch", "--run", str(s1), "--input", "-", "--json"], stdin_data=json.dumps({"submissions": subs}))[0])

        code, fin1_out, _ = self.run_cli([
            "finalize", "--run", str(s1), "--founder-interventions", "0", "--founder-minutes", "1.5", "--json",
        ])
        self.assertEqual(0, code, fin1_out)
        fin1 = json.loads(fin1_out)
        self.assertEqual(str(ledger.resolve()), fin1["metrics_ledger_path"])
        self.assertTrue(ledger.is_file())

        # Writing .evolution/metrics.jsonl MUST NOT invalidate the workspace fingerprint!
        code, st_out, _ = self.run_cli(["status", "--run", str(s1), "--json"])
        self.assertEqual(0, code, st_out)
        self.assertFalse(json.loads(st_out)["stale_workspace"])

        # Run 2: Round 1 FAIL -> recheck -> Round 2 READY with 1 founder intervention
        s2 = self.tmp_path / "run2"
        self.assertEqual(0, self.run_cli([
            "init", "--target", str(repo), "--base", "main",
            "--mode", "pr", "--level", "L1", "--state-dir", str(s2), "--json",
        ])[0])
        _, nxt2, _ = self.run_cli(["next", "--run", str(s2), "--emit-prompts", "--json"])
        subs2 = []
        for d in json.loads(nxt2)["ready_lanes"]:
            lid = d["lane_id"]
            checks = [{"id": r, "status": "PASS", "note": "ok"} for r in d["active_rule_ids"]]
            findings = []
            st = "PASS"
            if lid == "code_quality":
                st = "FAIL"
                checks[0] = {"id": d["active_rule_ids"][0], "status": "FAIL", "note": "bug in app.py"}
                findings = [{
                    "rule_id": d["active_rule_ids"][0], "severity": "P1", "location": "app.py:2",
                    "problem": "bug", "impact": "fail", "fix": "fix",
                    "repro": "pytest -q", "expected": "ok", "actual": "fail",
                }]
            subs2.append({
                "lane_id": lid, "prompt_token": d["prompt_token"], "status": st,
                "summary": lid, "checks": checks, "evidence": ["ok"], "findings": findings,
                **({"commands_run": ["pytest -q (exit 0)"]} if lid == "engineering_baseline" else {}),
                **({"meta": {"acceptance": [{"id": "AC1", "expected": "v2", "actual": "v2", "evidence": ["ok"], "status": "PASS"}]}} if lid == "business_acceptance" else {}),
            })
        self.assertEqual(0, self.run_cli(["submit-batch", "--run", str(s2), "--input", "-", "--json"], stdin_data=json.dumps({"submissions": subs2}))[0])

        (repo / "app.py").write_text("def hello():\n    return 'v3'\n", encoding="utf-8")
        git(repo, "add", "app.py")
        git(repo, "commit", "-m", "fix: app.py")
        self.assertEqual(0, self.run_cli(["recheck", "--run", str(s2), "--json"])[0])
        _, nxt2b, _ = self.run_cli(["next", "--run", str(s2), "--emit-prompts", "--json"])
        subs2b = []
        for d in json.loads(nxt2b)["ready_lanes"]:
            lid = d["lane_id"]
            subs2b.append({
                "lane_id": lid, "prompt_token": d["prompt_token"], "status": "PASS",
                "summary": f"{lid} fixed",
                "checks": [{"id": r, "status": "PASS", "note": "fixed"} for r in d["active_rule_ids"]],
                "evidence": ["ok"],
                **({"commands_run": ["pytest -q (exit 0)"]} if lid == "engineering_baseline" else {}),
                **({"meta": {"acceptance": [{"id": "AC1", "expected": "v3", "actual": "v3", "evidence": ["ok"], "status": "PASS"}]}} if lid == "business_acceptance" else {}),
            })
        self.assertEqual(0, self.run_cli(["submit-batch", "--run", str(s2), "--input", "-", "--json"], stdin_data=json.dumps({"submissions": subs2b}))[0])
        self.assertEqual(0, self.run_cli([
            "finalize", "--run", str(s2), "--founder-interventions", "1", "--founder-minutes", "5.0", "--json",
        ])[0])

        # Record 1 escaped defect against head1
        code, esc_out, _ = self.run_cli([
            "metrics", "--ledger", str(ledger), "--record-escaped", head1, "--count", "1", "--note", "edge case", "--json",
        ])
        self.assertEqual(0, code, esc_out)

        # Aggregate KPIs with enforcers table
        code, met_out, _ = self.run_cli([
            "metrics", "--ledger", str(ledger), "--enforcers", str(ROOT / "data/rule_enforcers.json"), "--json",
        ])
        self.assertEqual(0, code, met_out)
        m = json.loads(met_out)
        self.assertEqual(2, m["total_runs"])
        self.assertEqual(2, m["ready_runs"])
        self.assertEqual(0.5, m["first_pass_acceptance_rate"])
        self.assertEqual(1.5, m["avg_rounds"])
        self.assertEqual(0.5, m["reopen_rate"])
        self.assertEqual(0.5, m["autonomous_delivery_rate"])
        self.assertEqual(1, m["founder_interventions_total"])
        self.assertEqual(6.5, m["founder_minutes_total"])
        self.assertEqual(1, m["escaped_defects_total"])
        self.assertEqual(0.5, m["escaped_defect_rate"])
        self.assertEqual(1.0, m["enforcers"]["enforced_ratio"])


if __name__ == "__main__":
    unittest.main()
