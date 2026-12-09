"""The backplane conformance emitter must run on a Python the package accepts.

Regression for stranske/trip-planner#2132 and #2138: Maint 68 sync overwrote
participant tuning and pinned `emit-reference-run` to Python 3.14 while
pyproject.toml requires >=3.15,<3.16, so guarded `pip install -e .` failed.
"""

from __future__ import annotations

import re
import tomllib
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
WORKFLOW = ROOT / ".github" / "workflows" / "backplane-conformance.yml"
CI_PYTHON_VERSIONS = ROOT / ".github" / "workflows" / "ci-python-versions.env"


def _version_tuple(raw: str) -> tuple[int, ...]:
    return tuple(int(p) for p in raw.split(".") if p.isdigit())


def _pin() -> tuple[int, ...]:
    data = yaml.safe_load(WORKFLOW.read_text(encoding="utf-8"))
    steps = data["jobs"]["emit-reference-run"]["steps"]
    for step in steps:
        if "setup-python" not in str(step.get("uses", "")):
            continue
        setup = step.get("with") or {}
        if file_pin := setup.get("python-version-file"):
            path = ROOT / str(file_pin)
            return _version_tuple(path.read_text(encoding="utf-8").strip())
        if literal_pin := setup.get("python-version"):
            return _version_tuple(str(literal_pin))
        raise AssertionError("emit-reference-run setup-python has no python pin")
    raise AssertionError("emit-reference-run has no setup-python step")


def _requires_python_spec() -> str:
    return (
        tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"][
            "requires-python"
        ].replace(" ", "")
    )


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
    _assert_pin_satisfies_requires_python(_pin(), _requires_python_spec())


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
