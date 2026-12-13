"""Regression guard for trip-planner#2105 (Fetch PR context / missing minimatch).

Agents 80 calls the Workflows-hosted reusable-pr-context workflow, which runs this
repository's setup-api-client action before github-script loads pr-context-graphql.js.
The Octokit-only install path must also materialize minimatch from package-lock.json.
Each test that runs ``npm ci`` uses an isolated ``tmp_path`` copy so pytest-xdist workers
do not race on ``.github/scripts`` (#2154).
"""

from __future__ import annotations

import concurrent.futures
import json
import os
import shutil
import subprocess
import threading
from pathlib import Path
from typing import Any

import pytest
import yaml

REPO_ROOT = Path(__file__).resolve().parents[2]
SETUP_API_CLIENT = REPO_ROOT / ".github" / "actions" / "setup-api-client" / "action.yml"
SCRIPTS_DIR = REPO_ROOT / ".github" / "scripts"
SETUP_API_CLIENT_DIR = REPO_ROOT / ".github" / "actions" / "setup-api-client"


def _copy_scripts_dir(destination: Path) -> Path:
    destination.parent.mkdir(parents=True, exist_ok=True)
    shutil.copytree(
        SCRIPTS_DIR,
        destination,
        ignore=shutil.ignore_patterns("node_modules"),
        dirs_exist_ok=True,
    )
    return destination


def _run_npm_ci(scripts_dir: Path) -> None:
    completed = subprocess.run(
        ["npm", "ci", "--ignore-scripts"],
        cwd=scripts_dir,
        check=False,
        capture_output=True,
        text=True,
    )
    assert completed.returncode == 0, (
        f"npm ci --ignore-scripts failed in {scripts_dir} "
        f"(exit {completed.returncode}):\n"
        f"{completed.stderr or completed.stdout}"
    )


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


_GRAPHQL_SMOKE_SCRIPT = (
    "const mod = require('./pr-context-graphql.js');"
    "const matchers = mod.buildIgnoredPathMatchers();"
    "if (!mod.shouldIgnorePath('.agents/issue-2007-ledger.yml', matchers)) {"
    "  process.exit(2);"
    "}"
)


def _isolated_module_probe(
    scripts_dir: Path,
    *,
    node_args: list[str],
    script: str,
    extra_env: dict[str, str] | None = None,
) -> subprocess.CompletedProcess[str]:
    env = os.environ.copy()
    env.pop("NODE_PATH", None)
    if extra_env:
        env.update(extra_env)
    return subprocess.run(
        ["node", *node_args, "-e", script],
        cwd=scripts_dir,
        env=env,
        check=False,
        capture_output=True,
        text=True,
    )


def _assert_minimatch_module_not_found(probe: subprocess.CompletedProcess[str]) -> None:
    assert probe.returncode != 0, probe.stderr or probe.stdout
    combined = probe.stderr + probe.stdout
    assert "MODULE_NOT_FOUND" in combined, combined
    assert "minimatch" in combined, combined
    assert "Cannot find module 'minimatch'" in combined, combined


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
    scripts_dir = _copy_scripts_dir(workspace / ".github" / "scripts")
    _run_npm_ci(scripts_dir)
    # npm ci may leave lru-cache nested; the install step's cache hit requires a hoisted copy.
    lru_cache_dir = scripts_dir / "node_modules" / "lru-cache"
    if not lru_cache_dir.is_dir():
        subprocess.run(
            ["npm", "install", "--no-save", "--ignore-scripts", "lru-cache@10.4.3"],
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

    missing = _isolated_module_probe(
        scripts_dir,
        node_args=["--no-global-search-paths"],
        script="require('./pr-context-graphql.js')",
    )
    _assert_minimatch_module_not_found(missing)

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

    smoke = _isolated_module_probe(
        scripts_dir,
        node_args=["--no-global-search-paths"],
        script=_GRAPHQL_SMOKE_SCRIPT,
        extra_env={"NODE_PATH": str(scripts_dir / "node_modules")},
    )
    assert smoke.returncode == 0, smoke.stderr or smoke.stdout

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


def test_pr_context_graphql_loads_after_npm_ci(tmp_path: Path) -> None:
    assert (SCRIPTS_DIR / "package-lock.json").is_file()
    scripts_dir = _copy_scripts_dir(tmp_path / "scripts")
    _run_npm_ci(scripts_dir)
    probe = _isolated_module_probe(
        scripts_dir,
        node_args=["--no-global-search-paths"],
        script=_GRAPHQL_SMOKE_SCRIPT,
    )
    assert probe.returncode == 0, probe.stderr or probe.stdout


def test_pr_context_graphql_fails_without_minimatch(tmp_path: Path) -> None:
    """Deliberate-break probe: removing minimatch reproduces the CI failure mode."""
    scripts_dir = _copy_scripts_dir(tmp_path / "scripts")
    _run_npm_ci(scripts_dir)
    node_modules = scripts_dir / "node_modules"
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

    probe = _isolated_module_probe(
        stub_root,
        node_args=["--no-global-search-paths"],
        script="require('./pr-context-graphql.js')",
        extra_env={"NODE_PATH": str(node_modules)},
    )
    _assert_minimatch_module_not_found(probe)


def test_npm_ci_tests_isolate_from_shared_scripts_dir(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Reject shared npm install directories before npm can modify them."""
    real_run = subprocess.run
    shared_scripts_dir = SCRIPTS_DIR.resolve()
    npm_cwds: set[Path] = set()
    lock = threading.Lock()

    def recording_run(*popenargs: Any, **kwargs: Any) -> Any:
        cmd = popenargs[0] if popenargs else kwargs.get("args")
        if isinstance(cmd, (list, tuple)) and cmd and cmd[0] == "npm":
            raw_cwd = kwargs.get("cwd")
            assert raw_cwd is not None, f"npm command {cmd!r} ran without an explicit cwd"
            cwd = Path(os.fspath(raw_cwd)).resolve()
            assert not cwd.is_relative_to(shared_scripts_dir), (
                f"npm command {cmd!r} ran inside shared {shared_scripts_dir} ({cwd}); "
                "isolate npm ci in tmp_path to prevent pytest-xdist races (#2154)."
            )
            with lock:
                assert cwd not in npm_cwds, f"concurrent npm ci tests reused {cwd} (#2154)"
                npm_cwds.add(cwd)
        return real_run(*popenargs, **kwargs)

    monkeypatch.setattr(subprocess, "run", recording_run)

    with concurrent.futures.ThreadPoolExecutor(max_workers=2) as executor:
        futures = [
            executor.submit(test_pr_context_graphql_loads_after_npm_ci, tmp_path / "loads"),
            executor.submit(test_pr_context_graphql_fails_without_minimatch, tmp_path / "fails"),
        ]
        for future in futures:
            future.result()

    assert len(npm_cwds) == 2
