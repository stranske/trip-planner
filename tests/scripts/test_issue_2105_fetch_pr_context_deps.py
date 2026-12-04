"""Regression guard for trip-planner#2105 (Fetch PR context / missing minimatch).

Agents 80 calls the Workflows-hosted reusable-pr-context workflow, which runs this
repository's setup-api-client action before github-script loads pr-context-graphql.js.
The Octokit-only install path must also materialize minimatch from package-lock.json.
"""

from __future__ import annotations

import subprocess
from pathlib import Path

import yaml

REPO_ROOT = Path(__file__).resolve().parents[2]
SETUP_API_CLIENT = REPO_ROOT / ".github" / "actions" / "setup-api-client" / "action.yml"
SCRIPTS_DIR = REPO_ROOT / ".github" / "scripts"


def test_setup_api_client_installs_minimatch_for_pr_context_graphql() -> None:
    action = yaml.safe_load(SETUP_API_CLIENT.read_text(encoding="utf-8"))
    install_step = next(
        step
        for step in action["runs"]["steps"]
        if step.get("name") == "Install API client dependencies"
    )
    script = install_step["run"]

    assert "node_modules/minimatch/package.json" in script
    assert "minimatch@${minimatch_version}" in script
    assert "pr-context-graphql.js" in script


def test_setup_api_client_contract_reports_minimatch_ready() -> None:
    action = yaml.safe_load(SETUP_API_CLIENT.read_text(encoding="utf-8"))
    export_step = next(
        step for step in action["runs"]["steps"] if step.get("id") == "export-tokens"
    )
    assert "minimatch_ready: hasModule('minimatch')" in export_step["run"]


def test_pr_context_graphql_loads_after_npm_ci() -> None:
    assert (SCRIPTS_DIR / "package-lock.json").is_file()
    subprocess.run(
        ["npm", "ci", "--ignore-scripts"],
        cwd=SCRIPTS_DIR,
        check=True,
        capture_output=True,
        text=True,
    )
    probe = subprocess.run(
        [
            "node",
            "-e",
            (
                "const mod = require('./pr-context-graphql.js');"
                "const matchers = mod.buildIgnoredPathMatchers();"
                "if (!mod.shouldIgnorePath('.agents/issue-2007-ledger.yml', matchers)) {"
                "  process.exit(2);"
                "}"
            ),
        ],
        cwd=SCRIPTS_DIR,
        check=False,
        capture_output=True,
        text=True,
    )
    assert probe.returncode == 0, probe.stderr or probe.stdout


def test_pr_context_graphql_fails_without_minimatch(tmp_path: Path) -> None:
    """Deliberate-break probe: removing minimatch reproduces the CI failure mode."""
    node_modules = SCRIPTS_DIR / "node_modules"
    if not node_modules.exists():
        subprocess.run(
            ["npm", "ci", "--ignore-scripts"],
            cwd=SCRIPTS_DIR,
            check=True,
            capture_output=True,
            text=True,
        )
    minimatch_dir = node_modules / "minimatch"
    assert minimatch_dir.is_dir(), "expected minimatch from npm ci for deliberate-break probe"

    stub_root = tmp_path / "stub-scripts"
    stub_root.mkdir()
    (stub_root / "github-rate-limited-wrapper.js").write_text(
        "module.exports = { ensureRateLimitWrapped: (client) => client };\n",
        encoding="utf-8",
    )
    (stub_root / "pr-context-graphql.js").write_text(
        (REPO_ROOT / ".github/scripts/pr-context-graphql.js").read_text(encoding="utf-8"),
        encoding="utf-8",
    )

    probe = subprocess.run(
        ["node", "-e", "require('./pr-context-graphql.js')"],
        cwd=stub_root,
        check=False,
        capture_output=True,
        text=True,
    )
    assert probe.returncode != 0
    assert "minimatch" in (probe.stderr + probe.stdout)