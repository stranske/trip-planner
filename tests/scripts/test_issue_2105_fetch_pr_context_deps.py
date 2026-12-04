"""Regression guard for trip-planner#2105 (Fetch PR context / missing minimatch).

Agents 80 calls the Workflows-hosted reusable-pr-context workflow, which runs this
repository's setup-api-client action before github-script loads pr-context-graphql.js.
The Octokit-only install path must also materialize minimatch from package-lock.json.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
from pathlib import Path

import yaml

REPO_ROOT = Path(__file__).resolve().parents[2]
SETUP_API_CLIENT = REPO_ROOT / ".github" / "actions" / "setup-api-client" / "action.yml"
SCRIPTS_DIR = REPO_ROOT / ".github" / "scripts"
SETUP_API_CLIENT_DIR = REPO_ROOT / ".github" / "actions" / "setup-api-client"


def _install_api_client_deps_script(install_dir: Path) -> str:
    action = yaml.safe_load(SETUP_API_CLIENT.read_text(encoding="utf-8"))
    install_step = next(
        step
        for step in action["runs"]["steps"]
        if step.get("name") == "Install API client dependencies"
    )
    script = install_step["run"]
    # Checked-in composite actions still contain ${{ }} expressions; pin INSTALL_DIR for local runs.
    return script.replace(
        'INSTALL_DIR="${{ inputs.install_dir }}"',
        f'INSTALL_DIR="{install_dir}"',
        1,
    )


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


def test_setup_api_client_install_step_adds_minimatch_when_octokit_cached(
    tmp_path: Path,
) -> None:
    """Execute the install step when @octokit is present but minimatch was removed."""
    workspace = tmp_path / "workspace"
    scripts_dir = workspace / ".github" / "scripts"
    scripts_dir.parent.mkdir(parents=True)
    shutil.copytree(
        SCRIPTS_DIR,
        scripts_dir,
        ignore=shutil.ignore_patterns("node_modules"),
        dirs_exist_ok=True,
    )
    subprocess.run(
        ["npm", "ci", "--ignore-scripts"],
        cwd=scripts_dir,
        check=True,
        capture_output=True,
        text=True,
    )
    lock = json.loads((scripts_dir / "package-lock.json").read_text(encoding="utf-8"))
    expected_version = lock["packages"]["node_modules/minimatch"]["version"]
    minimatch_dir = scripts_dir / "node_modules" / "minimatch"
    assert minimatch_dir.is_dir()
    shutil.rmtree(minimatch_dir)

    env = os.environ.copy()
    env.update(
        {
            "GITHUB_WORKSPACE": str(workspace),
            "GITHUB_ACTION_PATH": str(SETUP_API_CLIENT_DIR),
            "npm_config_ignore_scripts": "true",
        }
    )
    completed = subprocess.run(
        ["bash", "-euo", "pipefail", "-c", _install_api_client_deps_script(scripts_dir)],
        cwd=scripts_dir,
        env=env,
        check=False,
        capture_output=True,
        text=True,
    )
    assert completed.returncode == 0, completed.stderr or completed.stdout
    installed = json.loads(
        (scripts_dir / "node_modules" / "minimatch" / "package.json").read_text(encoding="utf-8")
    )
    assert installed["version"] == expected_version

    # Control: install step is a no-op repair when minimatch is already present.
    completed_again = subprocess.run(
        ["bash", "-euo", "pipefail", "-c", _install_api_client_deps_script(scripts_dir)],
        cwd=scripts_dir,
        env=env,
        check=False,
        capture_output=True,
        text=True,
    )
    assert completed_again.returncode == 0, completed_again.stderr or completed_again.stdout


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

    env = os.environ.copy()
    env["NODE_PATH"] = str(node_modules)
    probe = subprocess.run(
        [
            "node",
            "--no-global-search-paths",
            "-e",
            "require('./pr-context-graphql.js')",
        ],
        cwd=stub_root,
        env=env,
        check=False,
        capture_output=True,
        text=True,
    )
    assert probe.returncode != 0
    assert "minimatch" in (probe.stderr + probe.stdout)
