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


def load_runner():
    spec = importlib.util.spec_from_file_location("review_runner", ROOT / "scripts/review_runner.py")
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    sys.modules["review_runner"] = module
    spec.loader.exec_module(module)
    return module


def git(cwd: Path, *args: str) -> str:
    proc = subprocess.run(["git", "-C", str(cwd), *args], capture_output=True, text=True, check=False)
    if proc.returncode != 0:
        raise RuntimeError(f"git {' '.join(args)} failed: {proc.stderr}")
    return proc.stdout.strip()


def make_repo(base_dir: Path) -> Path:
    repo = base_dir / "repo"
    repo.mkdir()
    git(repo, "init", "-b", "main")
    git(repo, "config", "user.email", "dev@example.com")
    git(repo, "config", "user.name", "Dev")
    (repo / "app.py").write_text("def hello():\n    return 'v1'\n", encoding="utf-8")
    (repo / "helper.py").write_text("def fmt(x):\n    return str(x)\n", encoding="utf-8")
    git(repo, "add", ".")
    git(repo, "commit", "-m", "init")
    git(repo, "checkout", "-b", "feat/v2")
    (repo / "app.py").write_text("def hello():\n    return 'v2'\n", encoding="utf-8")
    (repo / "helper.py").write_text("def fmt(x):\n    return str(x).strip()\n", encoding="utf-8")
    git(repo, "add", ".")
    git(repo, "commit", "-m", "feat: v2")
    return repo


def pass_checks(rule_ids: list[str], note: str = "verified") -> list[dict[str, str]]:
    return [{"id": rid, "status": "PASS", "note": note} for rid in rule_ids]


class VerdictIntegrityTests(unittest.TestCase):
    def setUp(self) -> None:
        self.runner = load_runner()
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

    def submit(self, run_dir: Path, lane: str, payload: dict) -> tuple[int, dict]:
        code, out, err = self.run_cli(
            ["submit", "--run", str(run_dir), "--lane", lane, "--input", "-", "--json"],
            stdin_data=json.dumps(payload, ensure_ascii=False),
        )
        return code, (json.loads(out) if out.strip() else {"err": err})

    def init_run(self, repo: Path, state_dir: Path, *, mode: str = "pr", extra: list[str] | None = None) -> dict:
        code, out, _ = self.run_cli([
            "init", "--target", str(repo), "--base", "main",
            "--mode", mode, "--level", "L1", "--state-dir", str(state_dir), "--json", *(extra or []),
        ])
        self.assertEqual(0, code, out)
        return json.loads(out)

    def test_untracked_file_invalidates_fingerprint_but_state_dir_does_not(self) -> None:
        repo = make_repo(self.tmp_path)
        state_dir = repo / ".custom-run-state"
        self.init_run(repo, state_dir)

        # Writing prompts inside state_dir inside the repo must NOT trip stale_workspace.
        code, out, _ = self.run_cli(["next", "--run", str(state_dir), "--emit-prompts", "--json"])
        self.assertEqual(0, code, out)
        eb = next(d for d in json.loads(out)["ready_lanes"] if d["lane_id"] == "engineering_baseline")

        # Creating a brand-new untracked source file MUST invalidate the fingerprint.
        (repo / "new_feature.py").write_text("x = 1\n", encoding="utf-8")
        code, res = self.submit(state_dir, "engineering_baseline", {
            "prompt_token": eb["prompt_token"],
            "status": "PASS",
            "summary": "ok",
            "checks": pass_checks(eb["active_rule_ids"], "ok"),
            "evidence": ["pytest"],
            "commands_run": ["pytest -q (exit 0)"],
        })
        self.assertEqual(2, code)
        self.assertTrue(any("workspace changed" in e for e in res["errors"]), res)

    def test_prompt_token_is_mandatory(self) -> None:
        repo = make_repo(self.tmp_path)
        state_dir = self.tmp_path / "tok_state"
        self.init_run(repo, state_dir)
        _, out, _ = self.run_cli(["next", "--run", str(state_dir), "--emit-prompts", "--json"])
        eb = next(d for d in json.loads(out)["ready_lanes"] if d["lane_id"] == "engineering_baseline")

        code, res = self.submit(state_dir, "engineering_baseline", {
            "status": "PASS",
            "summary": "ok",
            "checks": pass_checks(eb["active_rule_ids"], "ok"),
            "evidence": ["pytest"],
            "commands_run": ["pytest -q (exit 0)"],
        })
        self.assertEqual(2, code)
        self.assertTrue(any("prompt_token is required" in e for e in res["errors"]), res)

    def test_baseline_pass_requires_commands_run_with_exit_code(self) -> None:
        repo = make_repo(self.tmp_path)
        state_dir = self.tmp_path / "cmd_state"
        self.init_run(repo, state_dir)
        _, out, _ = self.run_cli(["next", "--run", str(state_dir), "--emit-prompts", "--json"])
        eb = next(d for d in json.loads(out)["ready_lanes"] if d["lane_id"] == "engineering_baseline")

        # Missing commands_run rejected
        code, res = self.submit(state_dir, "engineering_baseline", {
            "prompt_token": eb["prompt_token"], "status": "PASS", "summary": "ok",
            "checks": pass_checks(eb["active_rule_ids"], "ok"), "evidence": ["checked"],
        })
        self.assertEqual(2, code)
        self.assertTrue(any("PASS requires commands_run" in e for e in res["errors"]), res)

        # commands_run without exit code rejected
        code, res = self.submit(state_dir, "engineering_baseline", {
            "prompt_token": eb["prompt_token"], "status": "PASS", "summary": "ok",
            "checks": pass_checks(eb["active_rule_ids"], "ok"), "evidence": ["checked"],
            "commands_run": ["pytest -q"],
        })
        self.assertEqual(2, code)
        self.assertTrue(any("must record exit codes" in e for e in res["errors"]), res)

        # commands_run with exit code accepted
        code, res = self.submit(state_dir, "engineering_baseline", {
            "prompt_token": eb["prompt_token"], "status": "PASS", "summary": "ok",
            "checks": pass_checks(eb["active_rule_ids"], "ok"), "evidence": ["checked"],
            "commands_run": ["pytest -q (exit 0)"],
        })
        self.assertEqual(0, code, res)

    def test_blocking_finding_requires_repro_expected_actual(self) -> None:
        repo = make_repo(self.tmp_path)
        state_dir = self.tmp_path / "repro_state"
        self.init_run(repo, state_dir)
        _, out, _ = self.run_cli(["next", "--run", str(state_dir), "--emit-prompts", "--json"])
        cq = next(d for d in json.loads(out)["ready_lanes"] if d["lane_id"] == "code_quality")
        checks = pass_checks(cq["active_rule_ids"], "ok")
        checks[0] = {"id": cq["active_rule_ids"][0], "status": "FAIL", "note": "broken"}

        # P1 missing repro/expected/actual rejected
        code, res = self.submit(state_dir, "code_quality", {
            "prompt_token": cq["prompt_token"], "status": "FAIL", "summary": "bug",
            "checks": checks, "evidence": ["ran"],
            "findings": [{
                "rule_id": cq["active_rule_ids"][0], "severity": "P1",
                "location": "app.py:2", "problem": "crash", "impact": "500", "fix": "guard",
            }],
        })
        self.assertEqual(2, code)
        for field in ("repro", "expected", "actual"):
            self.assertTrue(any(f"requires {field}" in e for e in res["errors"]), res["errors"])

        # P1 with repro/expected/actual accepted
        code, res = self.submit(state_dir, "code_quality", {
            "prompt_token": cq["prompt_token"], "status": "FAIL", "summary": "bug",
            "checks": checks, "evidence": ["ran"],
            "findings": [{
                "rule_id": cq["active_rule_ids"][0], "severity": "P1",
                "location": "app.py:2", "problem": "crash", "impact": "500", "fix": "guard",
                "repro": "python3 -c 'import app; app.hello()'",
                "expected": "returns v2", "actual": "raises KeyError",
            }],
        })
        self.assertEqual(0, code, res)

    def test_delta_inheritance_drops_cited_pass_and_spread_fix_invalidates_all(self) -> None:
        repo = make_repo(self.tmp_path)
        state_dir = self.tmp_path / "delta_inv_state"
        self.init_run(repo, state_dir)
        _, out, _ = self.run_cli(["next", "--run", str(state_dir), "--emit-prompts", "--json"])
        ready = {d["lane_id"]: d for d in json.loads(out)["ready_lanes"]}
        cq = ready["code_quality"]
        checks = []
        for rid in cq["active_rule_ids"]:
            if rid == "RV-BUG-01":
                checks.append({"id": rid, "status": "FAIL", "note": "missing guard in app.py"})
            elif rid == "RV-BUG-03":
                checks.append({"id": rid, "status": "PASS", "note": "checked app.py edge cases"})
            else:
                checks.append({"id": rid, "status": "PASS", "note": "checked helper.py only"})
        self.assertEqual(0, self.submit(state_dir, "code_quality", {
            "prompt_token": cq["prompt_token"], "status": "FAIL", "summary": "bug in app.py",
            "checks": checks, "evidence": ["checked"],
            "findings": [{
                "rule_id": "RV-BUG-01", "severity": "P1", "location": "app.py:2",
                "problem": "p", "impact": "i", "fix": "f",
                "repro": "python3 -c 'import app'", "expected": "ok", "actual": "fail",
            }],
        })[0])
        # Also pass security_architecture citing helper.py to verify evidence-citation reopen later
        sec = ready["security_architecture"]
        self.assertEqual(0, self.submit(state_dir, "security_architecture", {
            "prompt_token": sec["prompt_token"], "status": "PASS", "summary": "sec ok",
            "checks": pass_checks(sec["active_rule_ids"], "audited helper.py"),
            "evidence": ["helper.py reviewed"],
        })[0])

        # Fix ONLY app.py -> RV-BUG-02 (which cited app.py) MUST be dropped from inherited PASS; other PASS checks inherit!
        (repo / "app.py").write_text("def hello():\n    return 'v3'\n", encoding="utf-8")
        git(repo, "add", "app.py")
        git(repo, "commit", "-m", "fix: app.py only")
        code, r2_out, _ = self.run_cli(["recheck", "--run", str(state_dir), "--json"])
        self.assertEqual(0, code, r2_out)
        r2 = json.loads(r2_out)
        self.assertIn("security_architecture", r2["carried_forward_lanes"])
        carried_sec = json.loads((state_dir / "rounds" / "r2" / "lanes" / "security_architecture.json").read_text(encoding="utf-8"))
        self.assertIn("carried_from", carried_sec)
        self.assertNotEqual(carried_sec["verified_head_sha"], r2["head_sha"])
        self.assertEqual(carried_sec["carried_from"]["head_sha"], carried_sec["verified_head_sha"])

        plan_r2 = json.loads((state_dir / "rounds" / "r2" / "plan.json").read_text(encoding="utf-8"))
        cq_plan = next(lp for lp in plan_r2["lanes"] if lp["id"] == "code_quality")
        inherited_ids = {c["id"] for c in cq_plan.get("inherited_pass_checks", [])}
        self.assertNotIn("RV-BUG-01", inherited_ids)
        self.assertNotIn("RV-BUG-03", inherited_ids)  # cited app.py -> invalidated
        self.assertTrue(len(inherited_ids) > 0)

        # Now spread a fix to helper.py -> security_architecture (whose evidence cited helper.py) MUST reopen,
        # and code_quality's fix spread beyond failing app.py MUST invalidate all inherited PASS checks!
        # First fail code_quality again in round 2 with only RV-BUG-01 failing on app.py
        _, nxt2, _ = self.run_cli(["next", "--run", str(state_dir), "--emit-prompts", "--json"])
        cq2 = next(d for d in json.loads(nxt2)["ready_lanes"] if d["lane_id"] == "code_quality")
        self.assertEqual(0, self.submit(state_dir, "code_quality", {
            "prompt_token": cq2["prompt_token"], "status": "FAIL", "summary": "still failing",
            "checks": [
                {"id": "RV-BUG-01", "status": "FAIL", "note": "app.py still missing guard"},
                {"id": "RV-BUG-03", "status": "PASS", "note": "checked"},
            ],
            "evidence": ["checked"],
            "findings": [{
                "rule_id": "RV-BUG-01", "severity": "P1", "location": "app.py:2",
                "problem": "p", "impact": "i", "fix": "f",
                "repro": "python3 -c 'import app'", "expected": "ok", "actual": "fail",
            }],
        })[0])

        (repo / "helper.py").write_text("def fmt(x):\n    return str(x).upper()\n", encoding="utf-8")
        git(repo, "add", "helper.py")
        git(repo, "commit", "-m", "refactor: also touch helper.py")
        code, r3_out, _ = self.run_cli(["recheck", "--run", str(state_dir), "--json"])
        self.assertEqual(0, code, r3_out)
        r3 = json.loads(r3_out)
        self.assertIn("security_architecture", r3["reopened_lanes"])
        self.assertIn("helper.py", r3["reopen_reasons"]["security_architecture"])
        plan_r3 = json.loads((state_dir / "rounds" / "r3" / "plan.json").read_text(encoding="utf-8"))
        cq_plan3 = next(lp for lp in plan_r3["lanes"] if lp["id"] == "code_quality")
        self.assertEqual([], cq_plan3.get("inherited_pass_checks", []))

    def test_business_acceptance_carries_on_test_only_fix_and_reopens_on_code_fix(self) -> None:
        repo = make_repo(self.tmp_path)
        state_dir = self.tmp_path / "biz_recheck_state"
        self.init_run(repo, state_dir)
        _, out, _ = self.run_cli(["next", "--run", str(state_dir), "--emit-prompts", "--json"])
        biz = next(d for d in json.loads(out)["ready_lanes"] if d["lane_id"] == "business_acceptance")
        self.assertEqual(0, self.submit(state_dir, "business_acceptance", {
            "prompt_token": biz["prompt_token"], "status": "PASS", "summary": "ac ok",
            "checks": pass_checks(biz["active_rule_ids"], "verified"),
            "evidence": ["e2e ok"],
            "meta": {"acceptance": [{"id": "AC1", "expected": "v2", "actual": "v2", "evidence": ["e2e"], "status": "PASS"}]},
        })[0])

        # Test-only change carries business_acceptance forward with explicit basis
        (repo / "tests").mkdir()
        (repo / "tests" / "test_app.py").write_text("def test_ok(): assert True\n", encoding="utf-8")
        git(repo, "add", "tests/test_app.py")
        git(repo, "commit", "-m", "test: add unit test")
        code, r2_out, _ = self.run_cli(["recheck", "--run", str(state_dir), "--json"])
        self.assertEqual(0, code, r2_out)
        r2 = json.loads(r2_out)
        self.assertIn("business_acceptance", r2["carried_forward_lanes"])

        # Behavioral code change reopens business_acceptance
        (repo / "app.py").write_text("def hello():\n    return 'v3'\n", encoding="utf-8")
        git(repo, "add", "app.py")
        git(repo, "commit", "-m", "feat: change behavior")
        code, r3_out, _ = self.run_cli(["recheck", "--run", str(state_dir), "--json"])
        self.assertEqual(0, code, r3_out)
        r3 = json.loads(r3_out)
        self.assertIn("business_acceptance", r3["reopened_lanes"])

    def test_finalize_ci_binding_in_delivery_mode(self) -> None:
        repo = make_repo(self.tmp_path)
        state_dir = self.tmp_path / "ci_fin_state"
        init_res = self.init_run(repo, state_dir, mode="delivery", extra=["--dri", "alice", "--reviewer", "bob"])
        for _ in range(4):
            _, out, _ = self.run_cli(["next", "--run", str(state_dir), "--emit-prompts", "--json"])
            step = json.loads(out)
            if step["action"] == "finalize":
                break
            for item in step["ready_lanes"]:
                lid = item["lane_id"]
                pl = {
                    "prompt_token": item["prompt_token"], "status": "PASS", "summary": f"{lid} ok",
                    "checks": pass_checks(item["active_rule_ids"], "ok"),
                    "evidence": [f"{lid} evidence"],
                    "commands_run": ["pytest -q (exit 0)"],
                }
                if lid == "business_acceptance":
                    pl["meta"] = {"acceptance": [{"id": "AC1", "expected": "v2", "actual": "v2", "evidence": ["ok"], "status": "PASS"}]}
                if lid == "release_readiness":
                    pl["meta"] = {"rollout": "canary", "rollback": "git revert", "monitoring": "errors"}
                self.assertEqual(0, self.submit(state_dir, lid, pl)[0], lid)

        # Stale CI commit blocks delivery finalize
        bad_ci = self.tmp_path / "bad_ci.json"
        bad_ci.write_text(json.dumps({"head_sha": "000000000000", "conclusion": "success", "run_id": "1"}), encoding="utf-8")
        code, out, _ = self.run_cli(["finalize", "--run", str(state_dir), "--ci", str(bad_ci), "--json"])
        self.assertEqual(1, code, out)
        self.assertEqual("INSUFFICIENT_EVIDENCE", json.loads(out)["verdict"])

        # Matching CI commit passes delivery finalize
        good_ci = self.tmp_path / "good_ci.json"
        good_ci.write_text(json.dumps({"head_sha": init_res["head_sha"], "conclusion": "success", "run_id": "2"}), encoding="utf-8")
        code, out, _ = self.run_cli(["finalize", "--run", str(state_dir), "--ci", str(good_ci), "--json"])
        self.assertEqual(0, code, out)
        self.assertEqual("READY", json.loads(out)["verdict"])


if __name__ == "__main__":
    unittest.main()
