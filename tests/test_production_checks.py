"""Check that the production path cannot bypass the reusable validation jobs."""

from fnmatch import fnmatchcase
from pathlib import Path

import yaml


ROOT = Path(__file__).resolve().parents[1]
WORKFLOWS = ROOT / ".github" / "workflows"


def workflow(name):
    return yaml.load((WORKFLOWS / name).read_text(encoding="utf-8"), Loader=yaml.BaseLoader)


def test_release_gate_is_present_on_all_main_prs_and_requires_each_job():
    server = workflow("deploy-server.yml")
    assert server["on"]["pull_request"] == {"branches": ["main"]}
    jobs = server["jobs"]
    for key, path in [("contracts", "ci-contracts.yml"), ("bot-validation", "deploy-bot.yml")]:
        assert jobs[key] == {"uses": f"./.github/workflows/{path}"}
        assert "workflow_call" in workflow(path)["on"]
    gate = jobs["release-gate"]
    assert gate["name"] == "Sentry release gate"
    assert gate["if"] == "always()"
    assert set(gate["needs"]) == {
        "validate", "frontend-browser", "postgres-integration", "quality", "package",
        "contracts", "bot-validation",
    }
    check = gate["steps"][0]
    assert "needs.*.result" in check["env"]["RESULTS"]
    assert "success" in check["run"] and "exit 1" in check["run"]
    assert jobs["deploy"]["needs"] == "release-gate"
    assert jobs["deploy"]["environment"] == "production"
    assert "refs/heads/main" in jobs["deploy"]["if"]
    assert "pull_request" in jobs["deploy"]["if"]
    assert "always()" not in jobs["deploy"]["if"]
    # Packaging and the full bot suite run in parallel. Both must gate deployment.
    bot = workflow("deploy-bot.yml")["jobs"]
    checks = [step.get("run", "").strip() for step in bot["validate"]["steps"]]
    assert "uv run pytest -q" in checks
    assert all("--deselect" not in check for check in checks)
    assert "bot/src/**" in server["on"]["push"]["paths"]
    assert any("cp -a bot/src" in step.get("run", "") for step in jobs["package"]["steps"])
    assert any("check_embedded_bot.py" in step.get("run", "") for step in jobs["package"]["steps"])


def test_gateway_documentation_push_has_no_production_path():
    triggers = workflow("deploy-esi-gateway.yml")["on"]
    assert "workflow_dispatch" in triggers
    assert "esi-gateway/**" in triggers["pull_request"]["paths"]
    patterns = triggers["push"]["paths"]
    assert triggers["push"]["branches"] == ["main"]

    def included(path):
        result = False
        for glob in patterns:
            pattern = glob.removeprefix("!")
            # GitHub **/ matches zero or more directories.
            if fnmatchcase(path, pattern) or fnmatchcase(path, pattern.replace("**/", "")):
                result = not glob.startswith("!")
        return result

    for path in ["esi-gateway/README.md", "esi-gateway/docs/operations.md",
                 "esi-gateway/docs/examples/nested.txt", "esi-gateway/deploy/guide.md",
                 ".github/workflows/deploy-esi-gateway.yml", "docs/ci-cd.md"]:
        assert not included(path)
    for path in ["esi-gateway/esi_gateway/relay.py", "esi-gateway/deploy/ci/deploy_esi_gateway.sh",
                 "esi-gateway/pyproject.toml"]:
        assert included(path)
    assert any(map(included, ["esi-gateway/docs/README.md", "esi-gateway/esi_gateway/server.py"]))
