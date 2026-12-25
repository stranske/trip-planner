"""Regression test for stranske/trip-planner#2082.

The sync that retired the Auto-Pilot step timer removed
``scripts/autopilot_step_timer.py`` (and ``autopilot_metrics_collector.py``),
but ``[tool.mypy] exclude`` in ``pyproject.toml`` kept referencing them, and
the orphaned consumer test's ``from scripts import autopilot_step_timer``
made ``Python CI / typecheck-mypy`` fail with::

    Module "scripts" has no attribute "autopilot_step_timer"  [attr-defined]

Stranske/trip-planner#2187 is the same failure class: the sync prunes
``tools/verifier_capture_obligation_manifest.py`` as a receiver-only duplicate
but keeps ``tools/verifier_gzip_assets.py``, whose lazy import of it then fails
with ``[import-not-found]``. ``test_pruned_import_is_not_type_checked`` reproduces
that in a sandbox that lacks the pruned module.

Guard: every concrete file path named in the mypy ``exclude`` regex must
exist, so stale excludes for removed modules fail loudly here instead of
surfacing as a typecheck error on a regenerated sync PR.
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
import tomllib
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]


def _parse_excluded_file_paths(exclude: str) -> list[str]:
    """Extract complete literal file paths from the mypy ``exclude`` regex.

    Concrete alternatives look like ``^scripts/foo-bar.py`` or
    ``^tools/llm_provider\\.py``. Hyphenated names are valid filenames, so
    the whole literal alternative must be parsed instead of matching only
    ``\\w`` characters, which would silently skip such paths.
    """
    inner = exclude.strip()
    if inner.startswith("(") and inner.endswith(")"):
        inner = inner[1:-1]
    paths: list[str] = []
    for alternative in inner.split("|"):
        alt = alternative.strip().lstrip("^").rstrip("$")
        # Only concrete file alternatives end in a (possibly escaped) .py.
        if not (alt.endswith(r"\.py") or alt.endswith(".py")):
            continue
        literal = alt.replace(r"\.", ".")
        # Skip anything that still contains regex metacharacters.
        if re.search(r"[\\^$*+?{}\[\]|()]", literal):
            continue
        if literal.startswith(("scripts/", "tools/")):
            paths.append(literal)
    return paths


def _excluded_file_paths() -> list[str]:
    config = tomllib.loads((REPO_ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    return _parse_excluded_file_paths(config["tool"]["mypy"]["exclude"])


def test_excluded_file_paths_includes_hyphenated_names() -> None:
    exclude = (
        r"(^scripts/removed-helper\.py|^tools/my-tool\.py"
        r"|^scripts/validate_request\.py|^scripts/langchain)"
    )
    assert _parse_excluded_file_paths(exclude) == [
        "scripts/removed-helper.py",
        "tools/my-tool.py",
        "scripts/validate_request.py",
    ]


def test_mypy_exclude_paths_exist() -> None:
    paths = _excluded_file_paths()
    assert paths, "expected at least one concrete path in mypy exclude"
    missing = [p for p in paths if not (REPO_ROOT / p).is_file()]
    assert missing == [], f"mypy exclude references missing files: {missing}"


def test_retired_autopilot_modules_not_referenced() -> None:
    config = tomllib.loads((REPO_ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    exclude = config["tool"]["mypy"]["exclude"]
    for retired in ("autopilot_step_timer", "autopilot_metrics_collector"):
        assert retired not in exclude
        assert not (REPO_ROOT / "scripts" / f"{retired}.py").exists()


def _run_mypy_without_pruned_module(
    tmp_path: Path, pyproject_text: str
) -> subprocess.CompletedProcess[str]:
    """Run CI's mypy invocation where the sync-pruned capture module is absent."""
    pytest.importorskip("mypy")
    (tmp_path / "pyproject.toml").write_text(pyproject_text, encoding="utf-8")
    tools = tmp_path / "tools"
    tools.mkdir()
    (tools / "__init__.py").write_text("", encoding="utf-8")
    (tools / "ok.py").write_text("VALUE: int = 1\n", encoding="utf-8")
    shutil.copy(
        REPO_ROOT / "tools" / "verifier_gzip_assets.py",
        tools / "verifier_gzip_assets.py",
    )
    assert not (tools / "verifier_capture_obligation_manifest.py").exists()
    # Strip repo-pointing search paths so CI's PYTHONPATH does not leak the
    # unpruned checkout's tools/verifier_capture_obligation_manifest.py into
    # the sandbox (which turns [import-not-found] into [import-untyped]).
    env = dict(os.environ)
    for var in ("PYTHONPATH", "MYPYPATH", "MYPY_CACHE_DIR"):
        env.pop(var, None)
    return subprocess.run(
        [
            sys.executable,
            "-m",
            "mypy",
            "--config-file",
            "pyproject.toml",
            "--exclude",
            ".workflows-lib",
            ".",
        ],
        cwd=tmp_path,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )


def test_pruned_import_is_not_type_checked(tmp_path: Path) -> None:
    """Issue #2187: ``tools/verifier_gzip_assets.py`` must not break typecheck-mypy."""
    pyproject_text = (REPO_ROOT / "pyproject.toml").read_text(encoding="utf-8")
    result = _run_mypy_without_pruned_module(tmp_path, pyproject_text)
    assert result.returncode == 0, result.stdout + result.stderr


def test_unexcluded_pruned_import_reproduces_import_not_found(tmp_path: Path) -> None:
    """Without the exclude, the same sandbox reproduces the reported mypy error."""
    pyproject_text = (REPO_ROOT / "pyproject.toml").read_text(encoding="utf-8")
    stripped = pyproject_text.replace(r"|^tools/verifier_gzip_assets\\.py", "")
    assert stripped != pyproject_text
    result = _run_mypy_without_pruned_module(tmp_path, stripped)
    assert result.returncode != 0
    assert "tools.verifier_capture_obligation_manifest" in result.stdout
    assert "import-not-found" in result.stdout
