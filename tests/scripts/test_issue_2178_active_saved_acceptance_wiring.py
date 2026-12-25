"""Structural guards for issue #2178 / PR active saved-scenario acceptance.

Keeps named API tests, the deliberate-break gate, frontend coverage, and TP8
product-contract wiring discoverable without relying on PR checkbox state.
"""

from __future__ import annotations

import ast
from pathlib import Path

import pytest

API_TEST_MODULE = Path("tests/app/test_active_saved_scenario.py")
WORKSPACE_PAGE_TEST = Path("frontend/src/routes/WorkspacePage.test.tsx")
WORKSPACE_PAGE = Path("frontend/src/routes/WorkspacePage.tsx")
WORKSPACE_API = Path("frontend/src/api/workspace.ts")
WORKSPACE_ROUTE = Path("trip_planner/app/routes/workspace.py")
ACTIVE_SAVED_SERVICE = Path("trip_planner/app/services/workspace_active_saved_scenario.py")
PRODUCT_CONTRACT = Path("docs/PRODUCT_CONTRACT.md")

NAMED_API_TESTS = (
    "test_proposal_follows_the_chosen_idea",
    "test_idea_from_another_trip_is_refused",
    "test_proposal_ignores_unpersisted_active_switch",
)


def _function_names(module_path: Path) -> set[str]:
    tree = ast.parse(module_path.read_text(encoding="utf-8"))
    return {
        node.name
        for node in tree.body
        if isinstance(node, ast.FunctionDef) and node.name.startswith("test_")
    }


def test_named_api_acceptance_tests_exist() -> None:
    names = _function_names(API_TEST_MODULE)
    missing = [name for name in NAMED_API_TESTS if name not in names]
    assert not missing, missing


def test_deliberate_break_gate_documents_issue_2178() -> None:
    source = API_TEST_MODULE.read_text(encoding="utf-8")
    assert "Issue #2178 deliberate-break gate" in source
    assert "test_proposal_ignores_unpersisted_active_switch" in source


def test_frontend_switch_test_is_registered() -> None:
    text = WORKSPACE_PAGE_TEST.read_text(encoding="utf-8")
    assert 'it("switches the active saved idea"' in text
    assert "scenario-card-active" in text
    assert "Use this idea" in text


def test_workspace_plan_tab_wires_active_saved_scenario() -> None:
    workspace = WORKSPACE_PAGE.read_text(encoding="utf-8")
    api = WORKSPACE_API.read_text(encoding="utf-8")
    assert "Use this idea" in workspace
    assert "setWorkspaceActiveSavedScenario" in workspace
    assert "/active-saved-scenario" in api


def test_backend_route_and_service_persist_active_choice() -> None:
    route = WORKSPACE_ROUTE.read_text(encoding="utf-8")
    service = ACTIVE_SAVED_SERVICE.read_text(encoding="utf-8")
    assert "/workspace/{trip_id}/active-saved-scenario" in route
    assert "set_workspace_active_saved_scenario" in route
    assert "current_saved_scenario_id = saved_scenario_id" in service
    assert "last_updated_at" in service


def test_product_contract_registers_tp8() -> None:
    contract = PRODUCT_CONTRACT.read_text(encoding="utf-8")
    assert "| TP8 |" in contract
    assert "active-saved-scenario" in contract


def _frontend_vitest_available() -> bool:
    return (Path("frontend/node_modules/.bin/vitest")).is_file()


@pytest.mark.parametrize(
    "command",
    [
        "python3 -m pytest tests/app/test_active_saved_scenario.py::test_proposal_follows_the_chosen_idea -q -m 'not slow'",
        "python3 -m pytest tests/app/test_active_saved_scenario.py::test_idea_from_another_trip_is_refused -q -m 'not slow'",
        "python3 -m pytest tests/app/test_active_saved_scenario.py::test_proposal_ignores_unpersisted_active_switch -q -m 'not slow'",
    ],
)
def test_named_acceptance_pytest_commands_pass(command: str) -> None:
    import subprocess

    completed = subprocess.run(
        command,
        shell=True,
        check=False,
        capture_output=True,
        text=True,
        cwd=Path.cwd(),
    )
    assert completed.returncode == 0, completed.stdout + completed.stderr


@pytest.mark.skipif(
    not _frontend_vitest_available(),
    reason="Python CI installs backend only; frontend Vitest runs under Runtime CI",
)
def test_frontend_named_acceptance_command_passes() -> None:
    import subprocess

    completed = subprocess.run(
        [
            "npm",
            "test",
            "--",
            "--run",
            "src/routes/WorkspacePage.test.tsx",
            "-t",
            "switches the active saved idea",
        ],
        cwd=Path("frontend"),
        check=False,
        capture_output=True,
        text=True,
    )
    assert completed.returncode == 0, completed.stdout + completed.stderr
