"""The backplane conformance emitter must run on a Python the package accepts.

Regression for stranske/trip-planner#2132: `emit-reference-run` pinned
Python 3.14 while pyproject.toml requires >=3.15,<3.16, so its guarded
`pip install -e .` step failed with "requires a different Python".
"""

from __future__ import annotations

import re
import tomllib
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
WORKFLOW = ROOT / ".github" / "workflows" / "backplane-conformance.yml"


def _pin() -> tuple[int, ...]:
    data = yaml.safe_load(WORKFLOW.read_text(encoding="utf-8"))
    steps = data["jobs"]["emit-reference-run"]["steps"]
    for step in steps:
        if "setup-python" in str(step.get("uses", "")):
            raw = str(step["with"]["python-version"])
            return tuple(int(p) for p in raw.split(".") if p.isdigit())
    raise AssertionError("emit-reference-run has no setup-python step")


def test_emit_reference_run_python_satisfies_requires_python() -> None:
    spec = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"][
        "requires-python"
    ].replace(" ", "")
    pin = _pin()
    for clause in spec.split(","):
        m = re.fullmatch(r"(>=|<=|>|<|==)(\d+(?:\.\d+)*)", clause)
        assert m, f"unparsed requires-python clause {clause!r}"
        op, wanted = m.group(1), tuple(int(p) for p in m.group(2).split("."))
        n = max(len(pin), len(wanted))
        left, right = pin + (0,) * (n - len(pin)), wanted + (0,) * (n - len(wanted))
        ok = {
            ">=": left >= right,
            "<=": left <= right,
            ">": left > right,
            "<": left < right,
            "==": left == right,
        }[op]
        assert ok, f"emit-reference-run Python {pin} violates requires-python {spec!r}"
