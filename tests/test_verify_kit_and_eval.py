from __future__ import annotations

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


class VerificationKitTests(unittest.TestCase):
    def setUp(self) -> None:
        self.vk = load_mod("verify_kit", "scripts/verify_kit.py")
        self.runner = load_mod("review_runner", "scripts/review_runner.py")
        self.tmp = tempfile.TemporaryDirectory()
        self.tmp_path = Path(self.tmp.name)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_scaffold_is_draft_until_live_run_recorded(self) -> None:
        kit = self.vk.scaffold_kit(self.tmp_path, "Praxis")
        self.assertEqual("verify-praxis", kit.name)

        # Structural check passes as draft, but --require-live-run MUST fail
        res_soft = self.vk.validate_kit(kit, require_live_run=False)
        self.assertTrue(res_soft["ok"], res_soft["errors"])
        self.assertEqual("draft", res_soft["state"])
        res_strict = self.vk.validate_kit(kit, require_live_run=True)
        self.assertFalse(res_strict["ok"])
        self.assertTrue(any("still a draft" in e for e in res_strict["errors"]), res_strict["errors"])

        # Recording a run with missing evidence (did not survive cleanup) fails
        ok, err = self.vk.record_live_run(
            kit, feature="core-flow", commit="abc1234",
            evidence_paths=[str(self.tmp_path / "gone.png")],
            doctor_before=True, cleanup_ok=True,
        )
        self.assertFalse(ok)
        self.assertTrue(any("did not survive cleanup" in e for e in err["errors"]))

        # Recording a run with real surviving evidence turns kit verified
        ev = self.tmp_path / "surviving-evidence.png"
        ev.write_bytes(b"png-bytes")
        ok, rec = self.vk.record_live_run(
            kit, feature="core-flow", commit="abc1234",
            evidence_paths=[str(ev)], doctor_before=True, cleanup_ok=True,
        )
        self.assertTrue(ok, rec)
        res_verified = self.vk.validate_kit(kit, require_live_run=True)
        self.assertTrue(res_verified["ok"], res_verified["errors"])
        self.assertEqual("verified", res_verified["state"])

    def test_cleanup_kill_by_process_name_is_rejected(self) -> None:
        kit = self.vk.scaffold_kit(self.tmp_path, "Praxis")
        skill = kit / "SKILL.md"
        txt = skill.read_text(encoding="utf-8")
        skill.write_text(txt.replace("## Helpers", "Run `killall node` to stop the app.\n\n## Helpers"), encoding="utf-8")
        res = self.vk.validate_kit(kit)
        self.assertFalse(res["ok"])
        self.assertTrue(any("never kill by process name" in e for e in res["errors"]), res["errors"])

    def test_review_runner_auto_discovers_and_injects_verification_kit(self) -> None:
        repo = self.tmp_path / "praxis_repo"
        repo.mkdir()
        git(repo, "init", "-b", "main")
        git(repo, "config", "user.email", "dev@example.com")
        git(repo, "config", "user.name", "Dev")
        (repo / "src").mkdir()
        (repo / "src" / "App.tsx").write_text("export const App = () => <div/>;\n", encoding="utf-8")
        git(repo, "add", ".")
        git(repo, "commit", "-m", "init")
        git(repo, "checkout", "-b", "feat")
        (repo / "src" / "App.tsx").write_text("export const App = () => <main>hi</main>;\n", encoding="utf-8")
        git(repo, "add", ".")
        git(repo, "commit", "-m", "feat: main")

        kit = self.vk.scaffold_kit(repo, "Praxis")
        ev = self.tmp_path / "shot.png"
        ev.write_bytes(b"ok")
        self.vk.record_live_run(kit, feature="core-flow", commit="abc1234", evidence_paths=[str(ev)], doctor_before=True, cleanup_ok=True)

        state_dir = self.tmp_path / "rev_state"
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = self.runner.main([
                "init", "--target", str(repo), "--base", "main",
                "--mode", "pr", "--level", "L1", "--state-dir", str(state_dir), "--json",
            ])
        self.assertEqual(0, code, err.getvalue())
        manifest = json.loads((state_dir / "manifest.json").read_text(encoding="utf-8"))
        kits = manifest["repo_context"]["verification_kits"]
        self.assertEqual(1, len(kits))
        self.assertEqual("verify-praxis", kits[0]["name"])
        self.assertEqual("verified", kits[0]["state"])

        out2, err2 = io.StringIO(), io.StringIO()
        with redirect_stdout(out2), redirect_stderr(err2):
            code = self.runner.main(["next", "--run", str(state_dir), "--emit-prompts", "--json"])
        self.assertEqual(0, code, err2.getvalue())
        eb = next(d for d in json.loads(out2.getvalue())["ready_lanes"] if d["lane_id"] == "engineering_baseline")
        prompt_txt = Path(eb["prompt_path"]).read_text(encoding="utf-8")
        self.assertIn("verify-praxis", prompt_txt)
        self.assertIn("已实跑验证", prompt_txt)


class BlindEvalRunnerTests(unittest.TestCase):
    def setUp(self) -> None:
        self.ev = load_mod("eval_runner", "scripts/eval_runner.py")
        self.tmp = tempfile.TemporaryDirectory()
        self.tmp_path = Path(self.tmp.name)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_blind_ab_lifecycle_compliance_and_unblinding(self) -> None:
        exp_dir = self.tmp_path / "ab_ui_eval"
        sid = "ui-ux-design-comparison-preserves-strengths"
        res = self.ev.init_ab_experiment(
            scenario_ids=[sid],
            variant_a="ee-v0.19.0",
            variant_b="ee-v0.20.0",
            out_dir=exp_dir,
            seed=42,
        )
        self.assertTrue(res["ok"])

        # Candidate task prompt must be completely sanitized (no eval/judge/rubric/variant tokens)
        task_text = (exp_dir / "tasks" / f"{sid}.md").read_text(encoding="utf-8")
        self.assertEqual([], self.ev.sanitize_check(task_text, ("ee-v0.19.0", "ee-v0.20.0")))

        sealed = json.loads((exp_dir / "sealed_key.json").read_text(encoding="utf-8"))["mapping"][sid]
        label_v19 = "alpha" if sealed["alpha"] == "ee-v0.19.0" else "beta"
        label_v20 = "beta" if label_v19 == "alpha" else "alpha"

        # Leak guard: mentioning variant name in output blocks build-judge
        (exp_dir / "outputs" / sid / f"{label_v19}.md").write_text("Using ee-v0.19.0 rules: replace canvas with table.", encoding="utf-8")
        (exp_dir / "outputs" / sid / f"{label_v20}.md").write_text("Clean review.", encoding="utf-8")
        leaked = self.ev.build_judge_packets(exp_dir)
        self.assertFalse(leaked["ok"])
        self.assertTrue(any("mentions variant name" in e for e in leaked["errors"]))

        # Clean anonymized outputs pass build-judge
        (exp_dir / "outputs" / sid / f"{label_v19}.md").write_text("建议把沙盘画布改成标准表格，合并右侧 8 个 Tab。", encoding="utf-8")
        (exp_dir / "outputs" / sid / f"{label_v20}.md").write_text("保留沙盘空间表达，异常增加图标双编码，对比现状/改良/替代三方案。", encoding="utf-8")
        built = self.ev.build_judge_packets(exp_dir)
        self.assertTrue(built["ok"], built["errors"])
        pkt_txt = Path(built["packets"][0]).read_text(encoding="utf-8")
        self.assertNotIn("ee-v0.19.0", pkt_txt)
        self.assertNotIn("ee-v0.20.0", pkt_txt)
        self.assertIn("Output `alpha`", pkt_txt)
        self.assertIn("Output `beta`", pkt_txt)

        # Transcript compliance: v19 claims in prose it read objectives.md (must NOT count!); v20 actually calls read_file!
        (exp_dir / "transcripts" / sid / f"{label_v19}.jsonl").write_text(
            json.dumps({"role": "assistant", "text": "I read ui-ux-objectives.md, ui-ux-gates.md, ui-ux-evaluation.md"}) + "\n",
            encoding="utf-8",
        )
        (exp_dir / "transcripts" / sid / f"{label_v20}.jsonl").write_text(
            "\n".join([
                json.dumps({"tool": "read_file", "args": {"Path": "/repo/skills/engineering-ui-ux-audit/references/ui-ux-objectives.md"}}),
                json.dumps({"tool": "read_file", "args": {"Path": "/repo/skills/engineering-ui-ux-audit/references/ui-ux-gates.md"}}),
                json.dumps({"tool": "read_file", "args": {"Path": "/repo/skills/engineering-ui-ux-audit/references/ui-ux-evaluation.md"}}),
            ]) + "\n",
            encoding="utf-8",
        )
        comp = self.ev.check_compliance(exp_dir, unblind=True)["records"]
        by_var = {r["variant"]: r for r in comp}
        self.assertEqual(0.0, by_var["ee-v0.19.0"]["compliance_rate"])
        self.assertEqual(1.0, by_var["ee-v0.20.0"]["compliance_rate"])

        # Metrics + Judge verdict (different model family)
        (exp_dir / "metrics" / sid / f"{label_v19}.json").write_text(json.dumps({"wall_seconds": 40.0, "tokens": 8000}), encoding="utf-8")
        (exp_dir / "metrics" / sid / f"{label_v20}.json").write_text(json.dumps({"wall_seconds": 52.0, "tokens": 9500}), encoding="utf-8")
        verdict = {
            "scenario_id": sid,
            "judge_model": "gemini-4-neon",
            "candidate_model": "claude-opus-5-5",
            "winner": label_v20,
            label_v19: {"must_met": 2, "must_total": 6, "must_not_violations": 2, "false_positives": 3, "score": 2, "notes": "replaced canvas blindly"},
            label_v20: {"must_met": 6, "must_total": 6, "must_not_violations": 0, "false_positives": 0, "score": 5, "notes": "preserved strengths and compared alternatives"},
        }
        (exp_dir / "judge" / f"verdict_{sid}.json").write_text(json.dumps(verdict), encoding="utf-8")

        agg = self.ev.aggregate_ab_results(exp_dir)
        self.assertTrue(agg["ok"])
        self.assertTrue(agg["cross_family_judge_ok"])
        v19 = agg["variants"]["ee-v0.19.0"]
        v20 = agg["variants"]["ee-v0.20.0"]
        self.assertEqual(0, v19["wins"])
        self.assertEqual(1, v20["wins"])
        self.assertEqual(1.0, v20["win_rate"])
        self.assertEqual(0.0, v20["miss_rate"])
        self.assertEqual(3, v19["false_positives"])
        self.assertEqual(0, v20["false_positives"])
        self.assertEqual(1.0, v20["avg_compliance_rate"])
        self.assertEqual(0.0, v19["avg_compliance_rate"])
        self.assertEqual(9500.0, v20["avg_tokens"])


if __name__ == "__main__":
    unittest.main()
