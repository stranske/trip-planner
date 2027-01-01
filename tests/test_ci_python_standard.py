"""Keep repository-owned CI callers on the owner's tested Python standard."""

from __future__ import annotations

import json
import subprocess
import sys
import tomllib
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]
WORKFLOWS = ROOT / ".github" / "workflows"
GATE_EVIDENCE_HELPER = "scripts/verifier/gate_deliberate_break_evidence.py"
DELIBERATE_BREAK_ACCEPTANCE = (
    "## Acceptance Criteria\n"
    "- Deliberate-break: test=tests/test_example.py::test_example "
    "test-file=tests/test_example.py break-file=scripts/example.py\n"
)
ACCEPTANCE_WITHOUT_SPEC = "## Acceptance Criteria\n- The test suite passes.\n"
GATE_JSON_INTEGER_DIGIT_LIMIT = 640
OVERSIZED_JSON_INTEGER = "9" * (GATE_JSON_INTEGER_DIGIT_LIMIT + 1)
RUNTIME_KEYS = {
    "python-version",
    "python-versions",
    "primary-python-version",
    "coverage-python-version",
    "PYTHON_VERSION",
    "COVERAGE_REFERENCE_RUNTIME",
}


def _runtime_pins(node: Any, location: str) -> Iterator[tuple[str, Any]]:
    if isinstance(node, dict):
        for key, value in node.items():
            path = f"{location}.{key}"
            if key in RUNTIME_KEYS:
                yield path, value
            yield from _runtime_pins(value, path)
    elif isinstance(node, list):
        for index, value in enumerate(node):
            yield from _runtime_pins(value, f"{location}[{index}]")


def _contains_old_runtime(value: Any) -> bool:
    if isinstance(value, list):
        return any(_contains_old_runtime(item) for item in value)
    if isinstance(value, str):
        try:
            decoded = json.loads(value)
        except TypeError, ValueError:
            pass
        else:
            if decoded != value:
                return _contains_old_runtime(decoded)
    return str(value) == "3.12" or str(value).startswith("3.12.")


def test_workflow_python_pins_follow_standard() -> None:
    workflows = {
        path.name: yaml.safe_load(path.read_text(encoding="utf-8"))
        for path in sorted(WORKFLOWS.iterdir())
        if path.is_file() and path.suffix in {".yml", ".yaml"}
    }
    assert workflows, "No workflow YAML was inspected"
    offenders = [
        location
        for filename, workflow in workflows.items()
        for location, value in _runtime_pins(workflow, filename)
        if _contains_old_runtime(value)
    ]
    assert not offenders, f"Python 3.12 runtime pins remain: {offenders}"
    for filename, job in (("ci.yml", "python"), ("pr-00-gate.yml", "python-ci")):
        config = workflows[filename]["jobs"][job]
        assert json.loads(config["with"]["python-versions"]) == ["3.14", "3.15"]
        assert config["with"]["primary-python-version"] == "3.15"
        assert not config.get("continue-on-error", False)


def _pyproject_defines_ruff_config(pyproject: Path) -> bool:
    data = tomllib.loads(pyproject.read_text(encoding="utf-8"))
    return "ruff" in data.get("tool", {})


def test_ruff_check_matches_reusable_python_ci_when_ruff_omitted() -> None:
    """When pyproject.toml has no [tool.ruff], CI uses --select E4,E7,E9,F (not the default set)."""
    pyproject = ROOT / "pyproject.toml"
    assert not _pyproject_defines_ruff_config(pyproject), "update this test if [tool.ruff] is added"
    completed = subprocess.run(
        [
            sys.executable,
            "-m",
            "ruff",
            "check",
            "--select",
            "E4,E7,E9,F",
            "--extend-exclude",
            ".workflows-lib",
            ".",
        ],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    assert completed.returncode == 0, completed.stdout + completed.stderr


def test_mypy_matches_reusable_python_ci() -> None:
    """Reusable Python CI runs mypy with pyproject config and .workflows-lib excluded.

    Local ``build/`` output is excluded rather than deleted so developer artifacts survive.
    """
    completed = subprocess.run(
        [
            sys.executable,
            "-m",
            "mypy",
            "--config-file",
            "pyproject.toml",
            "--exclude",
            r"(^|/)(?:\.workflows-lib|build)(?:/|$)",
            ".",
        ],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    assert completed.returncode == 0, completed.stdout + completed.stderr


def test_make_test_matches_reusable_python_ci_pytest() -> None:
    """Reusable Python CI on PR head runs ``python -m pytest``; ``make test`` must match."""
    makefile = (ROOT / "Makefile").read_text(encoding="utf-8")
    recipe: list[str] = []
    in_test_target = False
    for line in makefile.splitlines():
        if line.startswith("test:"):
            in_test_target = True
            continue
        if not in_test_target:
            continue
        if line.startswith("\t"):
            recipe.append(line.strip())
            continue
        if line.strip():
            break
    assert recipe == ["python -m pytest"], f"Makefile test target recipe mismatch: {recipe!r}"


def _run_black_check(root: Path, *args: str) -> subprocess.CompletedProcess[str]:
    # Keep Black's default build exclusion and the extensions in pyproject.toml.
    return subprocess.run(
        [sys.executable, "-m", "black", "--check", *(args or (".",))],
        cwd=root,
        capture_output=True,
        text=True,
        check=False,
    )


def test_black_format_matches_pre_commit_gate() -> None:
    """Check source formatting using the repository's Black configuration."""
    completed = _run_black_check(ROOT)
    assert completed.returncode == 0, completed.stdout + completed.stderr


def test_black_format_ignores_wheel_build_output(tmp_path: Path) -> None:
    source = tmp_path / "scripts" / "example.py"
    source.parent.mkdir()
    source.write_text("value = 1\n", encoding="utf-8")
    generated = tmp_path / "build" / "lib" / source.relative_to(tmp_path)
    generated.parent.mkdir(parents=True)
    unformatted_code = "value=1\n"
    generated.write_text(unformatted_code, encoding="utf-8")

    completed = _run_black_check(tmp_path)
    assert completed.returncode == 0, completed.stdout + completed.stderr

    source.write_text(unformatted_code, encoding="utf-8")
    completed = _run_black_check(tmp_path)
    assert completed.returncode == 1, completed.stdout + completed.stderr
    assert f"would reformat {source}" in completed.stderr


def test_sync_gate_evidence_helper_format_on_python_314() -> None:
    """Check the synced helper against the consumer's Python 3.14 syntax target."""
    assert (
        ROOT / GATE_EVIDENCE_HELPER
    ).is_file(), f"Synced helper is missing: {GATE_EVIDENCE_HELPER}"
    completed = _run_black_check(ROOT, "--diff", "--target-version", "py314", GATE_EVIDENCE_HELPER)
    assert completed.returncode == 0, (
        f"Black's Python 3.14 check failed for {GATE_EVIDENCE_HELPER}\n"
        f"{completed.stdout}{completed.stderr}"
    )


@pytest.mark.parametrize(
    ("raw_input", "requires_gate_evidence"),
    [
        pytest.param(DELIBERATE_BREAK_ACCEPTANCE, True, id="markdown"),
        pytest.param(json.dumps(DELIBERATE_BREAK_ACCEPTANCE), True, id="json-string"),
        pytest.param(
            "## Acceptance Criteria\n"
            "- Named test: `tests/test_example.py::test_example` passes with the fix.\n"
            "- Deliberate-break: revert `scripts/example.py` and verify the test fails.\n",
            True,
            id="markdown-named-test",
        ),
        pytest.param(
            "## Acceptance Criteria\n"
            "- Deliberate-break: test=tests/test_example.py::test_example\n",
            True,
            id="malformed-marker-still-requires-evidence",
        ),
        pytest.param(
            OVERSIZED_JSON_INTEGER + "\n" + DELIBERATE_BREAK_ACCEPTANCE,
            True,
            id="oversized-integer-before-markdown",
        ),
        pytest.param(
            OVERSIZED_JSON_INTEGER,
            False,
            id="oversized-json-integer-without-spec",
        ),
        pytest.param(
            json.dumps([None, ACCEPTANCE_WITHOUT_SPEC, DELIBERATE_BREAK_ACCEPTANCE]),
            True,
            id="json-sections",
        ),
        pytest.param(
            json.dumps([None, ACCEPTANCE_WITHOUT_SPEC]), False, id="json-sections-no-spec"
        ),
        pytest.param(ACCEPTANCE_WITHOUT_SPEC, False, id="markdown-no-spec"),
    ],
)
def test_gate_evidence_accepts_markdown_and_json(
    raw_input: str, requires_gate_evidence: bool
) -> None:
    completed = subprocess.run(
        [
            sys.executable,
            "-X",
            f"int_max_str_digits={GATE_JSON_INTEGER_DIGIT_LIMIT}",
            GATE_EVIDENCE_HELPER,
        ],
        cwd=ROOT,
        input=raw_input,
        capture_output=True,
        text=True,
        check=False,
    )
    assert completed.returncode == 0, completed.stderr
    expected_bindings = []
    if requires_gate_evidence:
        expected_bindings = [
            {
                "artifact_family": "gate-deliberate-break",
                "artifact_name": "gate-deliberate-break",
                "artifact_filename": "gate-deliberate-break.json",
                "workflow_path": ".github/workflows/pr-00-gate.yml",
                "job_id": "test-quality",
                "required": True,
            }
        ]
    assert json.loads(completed.stdout) == expected_bindings


def test_gate_workflow_exposes_python_315_and_cross_repo_smoke_jobs() -> None:
    """Keepalive PR tasks track Gate jobs that map to Python CI / python 3.15 and cross-repo-full-product."""
    gate = yaml.safe_load((WORKFLOWS / "pr-00-gate.yml").read_text(encoding="utf-8"))
    python_ci = gate["jobs"]["python-ci"]
    assert python_ci["uses"].endswith("reusable-10-ci-python.yml@main")
    assert python_ci["with"]["primary-python-version"] == "3.15"
    assert json.loads(python_ci["with"]["python-versions"]) == ["3.14", "3.15"]
    cross_repo = gate["jobs"]["cross-repo-smoke"]
    assert cross_repo["uses"] == "./.github/workflows/cross-repo-smoke.yml"
    smoke = yaml.safe_load((WORKFLOWS / "cross-repo-smoke.yml").read_text(encoding="utf-8"))
    assert "cross-repo-full-product" in smoke["jobs"]


def test_cross_repo_full_product_offline_guards_match_pr_head() -> None:
    """Cross-repo smoke job pin/runtime checks must pass offline before hosted CI is trusted."""
    completed = subprocess.run(
        [
            sys.executable,
            "-m",
            "pytest",
            "tests/scripts/test_cross_repo_smoke_workflow.py",
            "tests/scripts/test_cross_repo_dev_pins.py",
            "-q",
            "-m",
            "not slow",
        ],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    assert completed.returncode == 0, completed.stdout + completed.stderr
