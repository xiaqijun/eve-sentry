"""Select and verify Deploy Server checks for a GitHub Actions run."""

import json
import os
import re
import subprocess
import sys
from collections.abc import Iterable
from pathlib import Path, PurePosixPath


FRONTEND_CHECKS = {"frontend-build", "frontend-browser"}
BACKEND_CHECKS = {"python-tests", "quality", "postgres-integration"}
ALL_CHECKS = FRONTEND_CHECKS | BACKEND_CHECKS | {"package"}
REQUIRED_CHECKS = {
    "none": set(),
    "frontend": FRONTEND_CHECKS,
    "backend": BACKEND_CHECKS,
    "full": ALL_CHECKS,
}
INDEPENDENT_PATHS = (
    "client/",
    "deploy/cloudflare-download/",
    "docs/",
    "download-site/",
    "esi-gateway/",
)
FRONTEND_UI_PATHS = (
    "frontend/src/assets/",
    "frontend/src/components/",
    "frontend/src/features/shell/",
)


def file_scope(path: str) -> str:
    if path in {"README.md", "THIRD_PARTY_NOTICES.md"} or path.startswith(INDEPENDENT_PATHS):
        return "none"
    if re.fullmatch(r"tests/test_[^/]+\.py", path):
        return "backend"
    if path.startswith("frontend/e2e/") or path in {
        "frontend/playwright.config.ts",
        "frontend/vitest.config.ts",
        "frontend/src/testSetup.ts",
    }:
        return "frontend"
    if path.startswith("frontend/src/"):
        if path.endswith(".css") or re.search(r"\.test\.[jt]sx?$", path):
            return "frontend"
        if path.startswith(FRONTEND_UI_PATHS) and PurePosixPath(path).name not in {
            "AccountMenu.tsx",
            "ManagementShell.tsx",
        }:
            return "frontend"
    return "full"


def change_scope(paths: Iterable[str]) -> str:
    scopes = {file_scope(path) for path in paths} - {"none"}
    if not scopes:
        return "none"
    if len(scopes) == 1:
        return scopes.pop()
    return "full"


def pr_paths(base: str) -> list[str]:
    """Read the net changes in GitHub's synthetic merge commit."""
    if not re.fullmatch(r"[0-9a-f]{40}", base):
        raise ValueError("PR base commit is missing or invalid")
    parent = subprocess.check_output(["git", "rev-parse", "HEAD^1"], text=True).strip()
    if parent != base:
        raise ValueError("PR merge commit does not match the event base")
    raw_paths = subprocess.check_output(
        ["git", "diff", "--no-renames", "--name-only", "-z", base, "HEAD", "--"]
    )
    return raw_paths.decode("utf-8", errors="surrogateescape").split("\0")[:-1]


def run_scope(event: str, base: str) -> str:
    if event != "pull_request":
        return "full"
    try:
        return change_scope(pr_paths(base))
    except (OSError, subprocess.CalledProcessError, ValueError) as error:
        print(f"Could not determine PR scope, running full validation: {error}")
        return "full"


def gate_errors(jobs: dict) -> list[str]:
    changes = jobs.get("changes", {})
    if changes.get("result") != "success":
        return ["Change detection did not succeed"]
    scope = changes.get("outputs", {}).get("scope")
    if scope not in REQUIRED_CHECKS:
        return [f"Unknown CI scope: {scope!r}"]

    errors = []
    for job in sorted(ALL_CHECKS):
        expected = "success" if job in REQUIRED_CHECKS[scope] else "skipped"
        actual = jobs.get(job, {}).get("result")
        if actual != expected:
            errors.append(f"{job}: expected {expected}, got {actual or 'missing'}")
    return errors


def main(command: str) -> int:
    if command == "plan":
        scope = run_scope(os.environ["GITHUB_EVENT_NAME"], os.environ.get("PR_BASE_SHA", ""))
        checks = ", ".join(sorted(REQUIRED_CHECKS[scope])) or "none"
        print(f"CI scope: {scope}. Selected checks: {checks}")
        with Path(os.environ["GITHUB_OUTPUT"]).open("a", encoding="utf-8") as output:
            output.write(f"scope={scope}\n")
        return 0
    if command == "gate":
        errors = gate_errors(json.loads(os.environ["JOB_RESULTS"]))
        if errors:
            print("\n".join(errors), file=sys.stderr)
            return 1
        print("Selected checks passed")
        return 0
    raise ValueError(f"Unknown command: {command}")


if __name__ == "__main__":
    sys.exit(main(sys.argv[1]))
