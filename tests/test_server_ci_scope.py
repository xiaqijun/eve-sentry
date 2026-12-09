"""Regression tests for scope selection and the server CI gate."""

from pathlib import Path
import subprocess

import pytest
import yaml

from deploy.ci import server_ci_scope as ci


@pytest.mark.parametrize(
    ("paths", "expected"),
    [
        (["frontend/src/workspace-layout.css", "docs/user-guide.md"], "frontend"),
        (["frontend/src/components/ui/primitives/dialog.tsx"], "frontend"),
        (["frontend/e2e/settings-layout.browser.ts"], "frontend"),
        (["tests/test_postgres_store.py"], "backend"),
        (["docs/ci-cd.md", "client/mobile/src/App.vue"], "none"),
        (["frontend/src/workspace-layout.css", "tests/test_postgres_store.py"], "full"),
        (["frontend/src/features/auth/api.ts"], "full"),
        (["frontend/src/features/shell/AccountMenu.tsx"], "full"),
        (["frontend/src/features/workbench/bootstrapStream.ts"], "full"),
        (["frontend/package-lock.json"], "full"),
        (["app/server/auth.py"], "full"),
        (["deploy/ci/deploy_release.sh"], "full"),
        ([".github/workflows/deploy-server.yml"], "full"),
        (["unclassified.txt"], "full"),
    ],
)
def test_classify_pr_paths(paths, expected):
    assert ci.change_scope(paths) == expected


@pytest.mark.parametrize("event", ["push", "workflow_dispatch"])
def test_release_runs_always_use_full_scope(monkeypatch, event):
    monkeypatch.setattr(ci, "pr_paths", lambda base: ["frontend/src/styles.css"])
    assert ci.run_scope(event, "") == "full"


def test_pr_scope_falls_back_to_full_when_base_is_unavailable():
    assert ci.run_scope("pull_request", "") == "full"


def test_pr_diff_counts_both_paths_of_a_rename(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)

    def git(*args):
        return subprocess.check_output(
            ["git", "-c", "user.name=CI", "-c", "user.email=ci@example.com", *args],
            text=True,
        ).strip()

    git("init", "--quiet")
    Path("docs").mkdir()
    Path("frontend").mkdir()
    Path("frontend/contract.ts").write_text("export {}\n", encoding="utf-8")
    git("add", ".")
    git("commit", "--quiet", "-m", "base")
    base = git("rev-parse", "HEAD")
    git("mv", "frontend/contract.ts", "docs/contract.md")
    git("commit", "--quiet", "-m", "move")

    assert set(ci.pr_paths(base)) == {"frontend/contract.ts", "docs/contract.md"}
    assert ci.run_scope("pull_request", base) == "full"
    assert ci.run_scope("pull_request", "0" * 40) == "full"


def job_results(scope):
    return {
        "changes": {"result": "success", "outputs": {"scope": scope}},
        **{
            job: {"result": "success" if job in ci.REQUIRED_CHECKS[scope] else "skipped"}
            for job in ci.ALL_CHECKS
        },
    }


@pytest.mark.parametrize("scope", ["none", "frontend", "backend", "full"])
def test_gate_accepts_only_a_complete_scope(scope):
    assert ci.gate_errors(job_results(scope)) == []


@pytest.mark.parametrize("result", ["failure", "cancelled", "skipped", None])
def test_gate_rejects_an_incomplete_required_job(result):
    jobs = job_results("frontend")
    if result is None:
        del jobs["frontend-browser"]
    else:
        jobs["frontend-browser"]["result"] = result
    assert ci.gate_errors(jobs) == [
        f"frontend-browser: expected success, got {result or 'missing'}"
    ]


def test_gate_rejects_failed_planning_and_unexpected_results():
    jobs = job_results("none")
    jobs["python-tests"]["result"] = "failure"
    assert ci.gate_errors(jobs) == ["python-tests: expected skipped, got failure"]
    jobs["changes"]["outputs"]["scope"] = ""
    assert ci.gate_errors(jobs) == ["Unknown CI scope: ''"]
    jobs["changes"]["result"] = "failure"
    assert ci.gate_errors(jobs) == ["Change detection did not succeed"]


def test_workflow_keeps_frontend_independent_and_production_fully_gated():
    workflow = yaml.load(
        Path(".github/workflows/deploy-server.yml").read_text(encoding="utf-8"),
        Loader=yaml.BaseLoader,
    )
    assert "paths" not in workflow["on"]["pull_request"]
    jobs = workflow["jobs"]
    assert jobs["python-tests"]["needs"] == "changes"
    assert jobs["frontend-build"]["needs"] == "changes"
    assert jobs["frontend-browser"]["needs"] == "frontend-build"
    assert set(jobs["ci-gate"]["needs"]) == {"changes"} | ci.ALL_CHECKS
    assert jobs["ci-gate"]["if"] == "${{ always() }}"
    assert set(jobs["deploy"]["needs"]) == {"ci-gate", "package"}
    assert jobs["deploy"]["environment"] == "production"
    assert jobs["deploy"]["if"] == (
        "github.event_name != 'pull_request' && github.ref == 'refs/heads/main'"
    )
