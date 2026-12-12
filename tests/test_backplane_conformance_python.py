"""The backplane conformance emitter must run on a Python the package accepts.

Regression for stranske/trip-planner#2132 and #2138: Maint 68 sync overwrote
participant tuning and pinned `emit-reference-run` to Python 3.14 while
pyproject.toml then required >=3.15,<3.16, so guarded `pip install -e .` failed.
"""

from __future__ import annotations

import re
import tomllib
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]
WORKFLOW = ROOT / ".github" / "workflows" / "backplane-conformance.yml"
CI_PYTHON_VERSIONS = ROOT / ".github" / "workflows" / "ci-python-versions.env"


def _version_tuple(raw: str) -> tuple[int, ...]:
    return tuple(int(p) for p in raw.split(".") if p.isdigit())


def _effective_version_from_file(path: Path) -> tuple[int, ...]:
    lines = [
        line.strip()
        for line in path.read_text(encoding="utf-8").splitlines()
        if line.strip() and not line.strip().startswith("#")
    ]
    assert lines, f"no python version entries in {path}"
    # setup-python installs file versions in order; the job ends on the last entry.
    return _version_tuple(lines[-1])


def _version_from_setup_python_inputs(setup: dict[str, object], *, root: Path) -> tuple[int, ...]:
    # Matches actions/setup-python: python-version wins when both inputs are set.
    if literal_pin := setup.get("python-version"):
        return _version_tuple(str(literal_pin))
    if file_pin := setup.get("python-version-file"):
        return _effective_version_from_file(root / str(file_pin))
    raise AssertionError("setup-python has no python-version or python-version-file input")


def _emit_setup() -> dict[str, object]:
    data = yaml.safe_load(WORKFLOW.read_text(encoding="utf-8"))
    steps = data["jobs"]["emit-reference-run"]["steps"]
    for step in steps:
        if "setup-python" not in str(step.get("uses", "")):
            continue
        return step.get("with") or {}
    raise AssertionError("emit-reference-run has no setup-python step")


def _pin() -> tuple[int, ...]:
    return _version_from_setup_python_inputs(_emit_setup(), root=ROOT)


def _requires_python_spec() -> str:
    return tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"][
        "requires-python"
    ].replace(" ", "")


def _assert_pin_satisfies_requires_python(pin: tuple[int, ...], spec: str) -> None:
    for clause in spec.split(","):
        m = re.fullmatch(r"(>=|<=|>|<|==)(\d+(?:\.\d+)*)", clause)
        assert m, f"unparsed requires-python clause {clause!r}"
        op, wanted = m.group(1), _version_tuple(m.group(2))
        n = max(len(pin), len(wanted))
        left, right = pin + (0,) * (n - len(pin)), wanted + (0,) * (n - len(wanted))
        ok = {
            ">=": left >= right,
            "<=": left <= right,
            ">": left > right,
            "<": left < right,
            "==": left == right,
        }[op]
        assert ok, f"Python {pin} violates requires-python {spec!r}"


def test_emit_reference_run_python_satisfies_requires_python() -> None:
    setup = _emit_setup()
    assert not setup.get("python-version"), (
        "emit-reference-run must not set python-version when using "
        "python-version-file; a literal would override the file and defeat "
        "single-source policy"
    )
    assert setup.get("python-version-file") == ".python-version", (
        "emit-reference-run must single-source its Python from repo-owned "
        ".python-version so a synced workflow literal cannot drift from it"
    )
    _assert_pin_satisfies_requires_python(_pin(), _requires_python_spec())


def test_setup_python_literal_precedes_version_file() -> None:
    pin = _version_from_setup_python_inputs(
        {"python-version": "3.13", "python-version-file": ".python-version"},
        root=ROOT,
    )
    assert pin == (3, 13)
    with pytest.raises(AssertionError):
        _assert_pin_satisfies_requires_python(pin, _requires_python_spec())


def test_version_file_effective_version_is_last_line(tmp_path: Path) -> None:
    version_file = tmp_path / ".python-version"
    version_file.write_text("3.15.0\n3.13\n", encoding="utf-8")
    assert _effective_version_from_file(version_file) == (3, 13)
    with pytest.raises(AssertionError):
        _assert_pin_satisfies_requires_python(
            _effective_version_from_file(version_file), _requires_python_spec()
        )


def test_setup_python_version_file_resolution(tmp_path: Path) -> None:
    (tmp_path / ".python-version").write_text("3.15.0\n3.14\n", encoding="utf-8")
    pin = _version_from_setup_python_inputs(
        {"python-version-file": ".python-version"}, root=tmp_path
    )
    assert pin == (3, 14)


def test_ci_python_versions_primary_satisfies_requires_python() -> None:
    spec = _requires_python_spec()
    values = {}
    for line in CI_PYTHON_VERSIONS.read_text(encoding="utf-8").splitlines():
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        values[key.strip()] = value.strip()
    primary = values.get("CI_PYTHON_VERSION")
    assert primary, "CI_PYTHON_VERSION missing from ci-python-versions.env"
    _assert_pin_satisfies_requires_python(_version_tuple(primary), spec)
