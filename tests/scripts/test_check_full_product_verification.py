import os
import stat
import time
from pathlib import Path

import pytest

from scripts import check_full_product_verification as verifier


def _is_tp3_comparison_price_path(path: str) -> bool:
    """TP3 comparison probes use trip ids derived from title Contract comparison."""
    return "/trip-contract-comparison-" in path and path.endswith("/prices")


def _make_repo_with_venv(tmp_path: Path) -> tuple[Path, Path]:
    repo_path = tmp_path / "Travel-Plan-Permission"
    venv_python = repo_path / ".venv" / "bin" / "python"
    venv_python.parent.mkdir(parents=True)
    venv_python.write_text("#!/usr/bin/env python\n", encoding="utf-8")
    return repo_path, venv_python


def _make_runnable_tpp_repo(tmp_path: Path) -> tuple[Path, Path]:
    repo_path, venv_python = _make_repo_with_venv(tmp_path)
    package_path = repo_path / "src" / "travel_plan_permission"
    package_path.mkdir(parents=True)
    (package_path / "__init__.py").write_text("", encoding="utf-8")
    (package_path / "http_service.py").write_text(
        """
import argparse
import time


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--host", required=True)
    parser.add_argument("--port", type=int, required=True)
    parser.parse_args()
    while True:
        time.sleep(0.1)


if __name__ == "__main__":
    main()
""".strip() + "\n",
        encoding="utf-8",
    )
    venv_python.write_text(
        f'#!/usr/bin/env bash\nexec {verifier.sys.executable} "$@"\n',
        encoding="utf-8",
    )
    venv_python.chmod(venv_python.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    return repo_path, venv_python


def _make_missing_deps_tpp_repo(tmp_path: Path) -> tuple[Path, Path]:
    repo_path, venv_python = _make_repo_with_venv(tmp_path)
    package_path = repo_path / "src" / "travel_plan_permission"
    package_path.mkdir(parents=True)
    (package_path / "__init__.py").write_text("", encoding="utf-8")
    (package_path / "http_service.py").write_text(
        """
import definitely_missing_dependency
""".strip() + "\n",
        encoding="utf-8",
    )
    venv_python.write_text(
        f'#!/usr/bin/env bash\nexec {verifier.sys.executable} "$@"\n',
        encoding="utf-8",
    )
    venv_python.chmod(venv_python.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    return repo_path, venv_python


def test_started_tpp_service_starts_and_terminates_cleanly(monkeypatch, tmp_path: Path) -> None:
    repo_path, _ = _make_repo_with_venv(tmp_path)

    class FakeProcess:
        def __init__(self, command, **kwargs):
            self.command = command
            self.kwargs = kwargs
            self._poll = None
            self.terminated = False
            self.wait_calls = 0

        def poll(self):
            return self._poll

        def terminate(self):
            self.terminated = True
            self._poll = 0

        def wait(self, timeout):
            self.wait_calls += 1
            return 0

    process_holder: dict[str, FakeProcess] = {}

    def fake_popen(command, **kwargs):
        proc = FakeProcess(command, **kwargs)
        process_holder["proc"] = proc
        return proc

    monkeypatch.setattr(verifier.subprocess, "Popen", fake_popen)
    monkeypatch.setattr(verifier, "_wait_for_http", lambda _url: None)
    monkeypatch.setattr(verifier, "_free_local_port", lambda _preferred: 42123)

    with verifier._started_tpp_service(
        {
            "TPP_REPO_PATH": str(repo_path),
            "TPP_ACCESS_TOKEN": "token",
            "TPP_OIDC_PROVIDER": "google",
        }
    ) as (base_url, process):
        assert base_url.startswith("http://127.0.0.1:")
        assert process is process_holder["proc"]

    captured_process = process_holder["proc"]
    assert captured_process.command[0] == str(repo_path / ".venv" / "bin" / "python")
    assert captured_process.command[1:3] == [
        "-m",
        "travel_plan_permission.http_service",
    ]
    assert captured_process.terminated is True
    assert captured_process.wait_calls == 1


def test_started_tpp_service_starts_known_good_repo_and_tears_down(
    monkeypatch, tmp_path: Path
) -> None:
    repo_path, venv_python = _make_runnable_tpp_repo(tmp_path)
    env = {
        "TPP_REPO_PATH": str(repo_path),
        "TPP_ACCESS_TOKEN": "token",
        "TPP_OIDC_PROVIDER": "google",
    }
    monkeypatch.setattr(verifier, "_wait_for_http", lambda _url: None)
    monkeypatch.setattr(verifier, "_free_local_port", lambda _preferred: 42124)

    with verifier._started_tpp_service(env) as (_base_url, process):
        assert process is not None
        assert process.poll() is None
        process_args = process.args
        assert isinstance(process_args, (list, tuple))
        assert process_args[0] == str(venv_python)

    assert process.poll() is not None


def test_started_tpp_service_base_url_skips_auto_start(monkeypatch, tmp_path: Path) -> None:
    repo_path, _venv_python = _make_repo_with_venv(tmp_path)

    def fail_resolve(_repo_path: Path) -> list[str]:
        raise AssertionError("TPP_BASE_URL should bypass interpreter resolution")

    def fail_popen(*_args, **_kwargs):
        raise AssertionError("TPP_BASE_URL should not launch a local TPP process")

    monkeypatch.setattr(verifier, "_resolve_tpp_interpreter", fail_resolve)
    monkeypatch.setattr(verifier.subprocess, "Popen", fail_popen)

    with verifier._started_tpp_service(
        {
            "TPP_BASE_URL": "http://tpp.example.test/",
            "TPP_REPO_PATH": str(repo_path),
            "TPP_ACCESS_TOKEN": "token",
            "TPP_OIDC_PROVIDER": "google",
        }
    ) as (base_url, process):
        assert base_url == "http://tpp.example.test"
        assert process is None


def test_started_tpp_service_readiness_failure_includes_captured_stderr(
    monkeypatch, tmp_path: Path
) -> None:
    repo_path, venv_python = _make_repo_with_venv(tmp_path)

    class FakeProcess:
        def __init__(self, command, **kwargs):
            self.command = command
            stdout_lines = "\n".join(f"stdout-{index}" for index in range(60)) + "\n"
            stderr_lines = "\n".join(f"stderr-{index}" for index in range(60)) + "\n"
            kwargs["stdout"].write(stdout_lines.encode("utf-8"))
            kwargs["stdout"].flush()
            kwargs["stderr"].write(stderr_lines.encode("utf-8"))
            kwargs["stderr"].write(b"ModuleNotFoundError: No module named 'jinja2'\n")
            kwargs["stderr"].flush()

        def poll(self):
            return 1

        def terminate(self):  # pragma: no cover - process has already exited
            raise AssertionError("process already exited")

    monkeypatch.setattr(verifier.subprocess, "Popen", FakeProcess)
    monkeypatch.setattr(
        verifier,
        "_wait_for_http",
        lambda _url: (_ for _ in ()).throw(verifier.VerificationFailure("not ready")),
    )
    monkeypatch.setattr(verifier, "_free_local_port", lambda _preferred: 43123)

    with (
        pytest.raises(verifier.VerificationFailure) as exc_info,
        verifier._started_tpp_service(
            {
                "TPP_REPO_PATH": str(repo_path),
                "TPP_ACCESS_TOKEN": "token",
                "TPP_OIDC_PROVIDER": "google",
            }
        ),
    ):
        pass

    message = str(exc_info.value)
    assert str(venv_python) in message
    assert '"interpreter"' in message
    assert "ModuleNotFoundError: No module named 'jinja2'" in message
    assert "stdout_tail" in message
    assert "stderr_tail" in message
    assert "stdout-59" in message
    assert "stderr-59" in message
    assert "stdout-9" not in message
    assert "stderr-9" not in message


def test_started_tpp_service_launch_failure_cleans_temp_files(monkeypatch, tmp_path: Path) -> None:
    repo_path, _ = _make_repo_with_venv(tmp_path)
    created_paths: list[Path] = []
    real_named_temporary_file = verifier.tempfile.NamedTemporaryFile

    def tracked_named_temporary_file(*args, **kwargs):
        temp_file = real_named_temporary_file(*args, **kwargs)
        created_paths.append(Path(temp_file.name))
        return temp_file

    def fail_popen(*_args, **_kwargs):
        raise OSError("cannot start")

    monkeypatch.setattr(verifier.tempfile, "NamedTemporaryFile", tracked_named_temporary_file)
    monkeypatch.setattr(verifier.subprocess, "Popen", fail_popen)
    monkeypatch.setattr(verifier, "_free_local_port", lambda _preferred: 43125)

    with (
        pytest.raises(OSError, match="cannot start"),
        verifier._started_tpp_service(
            {
                "TPP_REPO_PATH": str(repo_path),
                "TPP_ACCESS_TOKEN": "token",
                "TPP_OIDC_PROVIDER": "google",
            }
        ),
    ):
        pass

    assert len(created_paths) == 2
    assert all(not path.exists() for path in created_paths)


def test_tail_file_limits_bytes_before_splitting_lines(tmp_path: Path) -> None:
    output_path = tmp_path / "service.log"
    output_path.write_text("prefix\n" + ("x" * 70000) + "\nlast\n", encoding="utf-8")

    tail = verifier._tail_file(output_path, line_count=2, max_bytes=32)

    assert "prefix" not in tail
    assert "last" in tail
    assert len(tail) < 40


def test_tail_file_drops_partial_first_line(tmp_path: Path) -> None:
    output_path = tmp_path / "service.log"
    output_path.write_text(
        "header\n" + ("x" * 80) + "\ncomplete-1\ncomplete-2\n",
        encoding="utf-8",
    )

    tail = verifier._tail_file(output_path, line_count=2, max_bytes=24)

    assert tail == "complete-1\ncomplete-2"


def test_started_tpp_service_readiness_failure_quotes_command(monkeypatch, tmp_path: Path) -> None:
    repo_path = tmp_path / "Travel Plan Permission"
    venv_python = repo_path / ".venv" / "bin" / "python"
    venv_python.parent.mkdir(parents=True)
    venv_python.write_text("#!/usr/bin/env python\n", encoding="utf-8")

    class FakeProcess:
        def __init__(self, _command, **_kwargs):
            pass

        def poll(self):
            return 1

        def terminate(self):  # pragma: no cover - process has already exited
            raise AssertionError("process already exited")

    monkeypatch.setattr(verifier.subprocess, "Popen", FakeProcess)
    monkeypatch.setattr(
        verifier,
        "_wait_for_http",
        lambda _url: (_ for _ in ()).throw(verifier.VerificationFailure("not ready")),
    )
    monkeypatch.setattr(verifier, "_free_local_port", lambda _preferred: 43126)

    with (
        pytest.raises(verifier.VerificationFailure) as exc_info,
        verifier._started_tpp_service(
            {
                "TPP_REPO_PATH": str(repo_path),
                "TPP_ACCESS_TOKEN": "token",
                "TPP_OIDC_PROVIDER": "google",
            }
        ),
    ):
        pass

    message = str(exc_info.value)
    assert f"'{venv_python}'" in message
    assert f"'{venv_python}' -m travel_plan_permission.http_service" in message


def test_started_tpp_service_missing_deps_failure_includes_stderr(
    monkeypatch, tmp_path: Path
) -> None:
    repo_path, venv_python = _make_missing_deps_tpp_repo(tmp_path)
    monkeypatch.setattr(verifier, "_free_local_port", lambda _preferred: 43124)

    def fail_readiness_after_process_boot(_url: str) -> None:
        time.sleep(1.0)
        raise verifier.VerificationFailure("not ready")

    monkeypatch.setattr(verifier, "_wait_for_http", fail_readiness_after_process_boot)

    with (
        pytest.raises(verifier.VerificationFailure) as exc_info,
        verifier._started_tpp_service(
            {
                "TPP_REPO_PATH": str(repo_path),
                "TPP_ACCESS_TOKEN": "token",
                "TPP_OIDC_PROVIDER": "google",
            }
        ),
    ):
        pass

    message = str(exc_info.value)
    assert str(venv_python) in message
    assert "ModuleNotFoundError" in message
    assert "definitely_missing_dependency" in message
    assert "stderr_tail" in message


def test_resolve_tpp_interpreter_prefers_repo_venv(tmp_path: Path) -> None:
    repo_path, venv_python = _make_repo_with_venv(tmp_path)
    (repo_path / "uv.lock").write_text("", encoding="utf-8")
    resolved = verifier._resolve_tpp_interpreter(repo_path)
    assert resolved == [str(venv_python)]


def test_resolve_tpp_interpreter_uses_uv_when_lock_present(monkeypatch, tmp_path: Path) -> None:
    repo_path = tmp_path / "Travel-Plan-Permission"
    repo_path.mkdir(parents=True)
    (repo_path / "uv.lock").write_text("", encoding="utf-8")
    monkeypatch.setattr(
        verifier.shutil,
        "which",
        lambda command: "/usr/bin/uv" if command == "uv" else None,
    )
    resolved = verifier._resolve_tpp_interpreter(repo_path)
    assert resolved == ["uv", "run", "--directory", str(repo_path), "python"]


def test_resolve_tpp_interpreter_fails_fast_when_no_venv_or_uv(monkeypatch, tmp_path: Path) -> None:
    repo_path = tmp_path / "Travel-Plan-Permission"
    repo_path.mkdir(parents=True)
    monkeypatch.setattr(verifier.shutil, "which", lambda _command: None)
    with pytest.raises(verifier.VerificationFailure) as exc_info:
        verifier._resolve_tpp_interpreter(repo_path)
    message = str(exc_info.value)
    assert str(repo_path / ".venv" / "bin" / "python") in message
    assert f"uv run --directory {repo_path} python" in message


def _business_details(
    *, evaluation_status: str = "compliant", status_poll: str = "deferred"
) -> dict[str, object]:
    return {
        "trip_id": "trip-business",
        "proposal_id": "proposal:trip-business",
        "evaluation_status": evaluation_status,
        "status_poll": status_poll,
    }


@pytest.mark.parametrize(
    "broken_evidence, message",
    [
        (None, None),
        ("missing-submission", "native submission response"),
        ("wrong-submission-execution", "native submission response"),
        ("missing-response", "actual compliant evaluation response"),
        ("missing-proposal-id", "match the submitted proposal identity"),
        ("wrong-proposal-id", "match the submitted proposal identity"),
        ("wrong-readback-version", "match the submitted proposal identity"),
        ("missing-evaluation-id", "match the persisted evaluation identity"),
        ("wrong-readback-status", "match the persisted evaluation identity and status"),
    ],
)
def test_compliant_response_needs_producer_proof_for_the_same_proposal(broken_evidence, message):
    identity = {
        "trip_id": "trip-1",
        "proposal_id": "proposal:trip-1",
        "proposal_version": "proposal-v3",
        "execution_id": "execution-1",
    }
    response = {**identity, "outcome": "compliant", "request_id": "evaluation-1"}
    evaluation = {
        "evaluation_id": "evaluation-1",
        "proposal_id": identity["proposal_id"],
        "status": "compliant",
    }
    readback = {**identity, "evaluation": {"evaluation_result": evaluation}}
    if broken_evidence == "missing-proposal-id":
        response.pop("proposal_id")
    elif broken_evidence == "wrong-proposal-id":
        response["proposal_id"] = "proposal:other-trip"
    elif broken_evidence == "wrong-readback-version":
        readback["proposal_version"] = "proposal-v4"
    elif broken_evidence == "missing-evaluation-id":
        response.pop("request_id")
    elif broken_evidence == "wrong-readback-status":
        evaluation["status"] = "non_compliant"

    responses = {
        "/api/planner/proposals": {"result_payload": {"execution_id": "execution-1"}},
        "/api/planner/executions/execution-1/evaluation-result": response,
    }
    if broken_evidence == "missing-submission":
        responses.pop("/api/planner/proposals")
    elif broken_evidence == "wrong-submission-execution":
        responses["/api/planner/proposals"] = {"result_payload": {"execution_id": "execution-2"}}
    elif broken_evidence == "missing-response":
        responses.pop("/api/planner/executions/execution-1/evaluation-result")

    kwargs = {
        "trip_id": identity["trip_id"],
        "submitted_state": identity,
        "readback_state": readback,
        "responses": responses,
    }
    if message:
        with pytest.raises(verifier.VerificationFailure, match=message):
            verifier._assert_live_tpp_compliant_response(**kwargs)
    else:
        assert verifier._assert_live_tpp_compliant_response(**kwargs) == {
            **identity,
            "evaluation_id": "evaluation-1",
            "status": "compliant",
        }


def test_verifier_fails_when_local_and_live_verdicts_disagree() -> None:
    with pytest.raises(verifier.VerificationFailure, match="statuses disagree"):
        verifier._assert_business_verification_outcomes(
            _business_details(),
            expected_evaluation_status="compliant",
            live_details=_business_details(evaluation_status="non_compliant"),
        )


def test_verifier_fails_on_failed_status_poll() -> None:
    with pytest.raises(verifier.VerificationFailure, match="status poll reported failure"):
        verifier._assert_business_verification_outcomes(
            _business_details(status_poll="failed"),
            expected_evaluation_status="compliant",
        )


def test_verifier_fails_on_failed_live_status_poll() -> None:
    with pytest.raises(verifier.VerificationFailure, match="status poll reported failure"):
        verifier._assert_business_verification_outcomes(
            _business_details(),
            expected_evaluation_status="compliant",
            live_details=_business_details(status_poll="failed"),
        )


def test_temporary_tpp_client_environment_restores_missing_keys(monkeypatch) -> None:
    for key in ("TPP_BASE_URL", "TPP_ACCESS_TOKEN", "TPP_OIDC_PROVIDER"):
        monkeypatch.delenv(key, raising=False)
        assert key not in os.environ

    with verifier._temporary_tpp_client_environment(
        "http://127.0.0.1:9",
        {
            "TPP_ACCESS_TOKEN": "token",
            "TPP_OIDC_PROVIDER": "google",
        },
    ):
        assert os.environ["TPP_BASE_URL"] == "http://127.0.0.1:9"
        assert os.environ["TPP_ACCESS_TOKEN"] == "token"
        assert os.environ["TPP_OIDC_PROVIDER"] == "google"

    for key in ("TPP_BASE_URL", "TPP_ACCESS_TOKEN", "TPP_OIDC_PROVIDER"):
        assert key not in os.environ


def test_temporary_tpp_client_environment_restores_prior_values_on_exception(
    monkeypatch,
) -> None:
    monkeypatch.setenv("TPP_BASE_URL", "http://prior.example")
    monkeypatch.setenv("TPP_ACCESS_TOKEN", "prior-token")
    monkeypatch.delenv("TPP_OIDC_PROVIDER", raising=False)

    with (
        pytest.raises(RuntimeError),
        verifier._temporary_tpp_client_environment(
            "http://127.0.0.1:9",
            {
                "TPP_ACCESS_TOKEN": "token",
                "TPP_OIDC_PROVIDER": "google",
            },
        ),
    ):
        assert os.environ["TPP_BASE_URL"] == "http://127.0.0.1:9"
        assert os.environ["TPP_ACCESS_TOKEN"] == "token"
        raise RuntimeError("boom")

    assert os.environ["TPP_BASE_URL"] == "http://prior.example"
    assert os.environ["TPP_ACCESS_TOKEN"] == "prior-token"
    assert "TPP_OIDC_PROVIDER" not in os.environ


def test_evaluation_fixture_name_maps_expected_status() -> None:
    assert verifier._evaluation_fixture_name("compliant") == "approved_evaluation.json"
    assert verifier._evaluation_fixture_name("non_compliant") == "non_compliant_evaluation.json"


def test_verifier_requires_the_declared_expected_business_outcome() -> None:
    with pytest.raises(verifier.VerificationFailure, match="expected outcome"):
        verifier._assert_business_verification_outcomes(
            _business_details(evaluation_status="non_compliant"),
            expected_evaluation_status="compliant",
        )


def test_verifier_summary_marks_skipped_surfaces_as_uncovered(capsys) -> None:
    verifier._print_results(
        [
            verifier.CheckResult("local-business-journey", "PASS", _business_details()),
            verifier.CheckResult("planner-llm", "SKIPPED", {"reason": "not configured"}),
        ]
    )

    assert "WARNING uncovered surface: planner-llm" in capsys.readouterr().out


@pytest.mark.parametrize("error_category", ["policy", "transport"])
def test_live_negative_journey_requires_completed_policy_refusal(
    error_category: str,
) -> None:
    local = _business_details(evaluation_status="non_compliant")
    live = _business_details(evaluation_status="non_compliant", status_poll="failed")
    live.update(
        submission_outcome="blocked_by_policy",
        evaluation_transport_status="succeeded",
        submission_error={
            "category": error_category,
            "code": "proposal_blocked_by_policy",
        },
    )
    if error_category == "policy":
        verifier._assert_business_verification_outcomes(
            local, expected_evaluation_status="non_compliant", live_details=live
        )
    else:
        with pytest.raises(verifier.VerificationFailure, match="live TPP proposal status poll"):
            verifier._assert_business_verification_outcomes(
                local, expected_evaluation_status="non_compliant", live_details=live
            )


@pytest.mark.parametrize(
    ("vary_destination", "vary_price", "vary_party", "expected"),
    [
        (False, False, False, "FABRICATED"),
        (True, True, True, "WORKS"),
        (True, False, True, "PARTIAL"),
        (False, True, True, "PARTIAL"),
        (False, False, True, "FABRICATED"),
    ],
    ids=[
        "constant-figures",
        "varying-figures",
        "destination-only",
        "price-only",
        "party-only",
    ],
)
def test_product_probe_report_marks_constant_figures_fabricated(
    monkeypatch, vary_destination, vary_price, vary_party, expected
):
    from trip_planner.app.services import workspace

    original = workspace._build_runtime_scenario_search_for_trip

    def scenario_engine(**kwargs):
        result = original(**kwargs)
        record = kwargs["record"]
        multiplier = 1
        if vary_destination:
            multiplier += 10 if "Reykjavik" in record.primary_regions[0] else 0
        if vary_party:
            multiplier += record.traveler_count
        for row in result["scenarios"]:
            row["scenario_summary"].update(
                estimated_total={"currency": "USD", "typical_amount": 100 * multiplier},
                total_travel_minutes=60 * multiplier,
                total_transfer_count=multiplier,
            )
        return result

    monkeypatch.setattr(workspace, "_build_runtime_scenario_search_for_trip", scenario_engine)
    if not vary_price:
        # Keep the final figures constant even when the comparison reads an entered price.
        monkeypatch.setattr(
            workspace,
            "_apply_entered_total",
            lambda planner_total, _entered_total: planner_total,
        )
    rows = verifier.run_contract_report()
    comparison = next(row for row in rows if row["id"] == "TP3")
    assert comparison["verdict"] == expected
    pairs = comparison["evidence"]["pairs"]
    assert set(pairs) == {"destination", "price"}
    assert [item["destination"] for item in pairs["destination"]] == [
        "Chicago",
        "Reykjavik, Iceland",
    ]
    party_control = comparison["evidence"]["controls"]["party"]
    assert [item["party"] for item in party_control] == [1, 8]
    assert (party_control[0]["figures"] != party_control[1]["figures"]) is vary_party
    assert all(item["figures"] for pair in pairs.values() for item in pair)
    assert all(request["status"] == 200 for request in comparison["evidence"]["requests"])


@pytest.mark.parametrize(
    "party_response", ["unchanged", "empty", "unavailable", "malformed", "interrupted"]
)
def test_tp3_probe_price_pair_enters_distinct_component_totals(monkeypatch, party_response):
    import httpx
    from fastapi.testclient import TestClient

    original = TestClient.request
    party_paths = set()
    price_puts = []
    trip_frames = {}

    def control_response(self, method, url, **kwargs):
        path = str(url)
        if method.upper() == "PUT" and _is_tp3_comparison_price_path(path):
            price_puts.append((path, kwargs["json"]))
        if method.upper() == "GET" and str(url) in party_paths:
            if party_response == "empty":
                return httpx.Response(200, json={"scenarios": []})
            if party_response == "unavailable":
                return httpx.Response(503, json={"detail": "party control unavailable"})
            if party_response == "malformed":
                return httpx.Response(200, json={"scenarios": None})
            if party_response == "interrupted":
                raise httpx.ReadError("party control response interrupted")
        response = original(self, method, url, **kwargs)
        if method.upper() == "POST" and str(url) == "/api/trips":
            frame = kwargs["json"]["trip_frame"]
            trip = response.json()["trip"]
            trip_frames[f"/api/workspace/{trip['trip_id']}/prices"] = trip["trip_frame"]
            if frame["traveler_party"]["traveler_count"] == 8:
                trip_id = trip["trip_id"]
                party_paths.add(f"/api/workspace/{trip_id}/scenarios/compare")
        return response

    monkeypatch.setattr(TestClient, "request", control_response)
    rows = verifier.run_contract_report()
    comparison = next(row for row in rows if row["id"] == "TP3")
    evidence = comparison["evidence"]
    price_pair = evidence["pairs"]["price"]
    assert [(item["destination"], item["party"]) for item in price_pair] == [
        ("Chicago", 1),
        ("Chicago", 1),
    ]

    price_requests = [
        request for request in evidence["requests"] if request["path"].endswith("/prices")
    ]
    assert [request["method"] for request in price_requests] == [
        "PUT",
        "GET",
        "PUT",
        "GET",
    ]
    first_put, first_read, second_put, second_read = price_requests
    assert first_put["path"] == first_read["path"]
    assert second_put["path"] == second_read["path"]
    assert first_put["path"] != second_put["path"]
    assert all(request["status"] == 200 for request in price_requests)
    tp3_price_paths = {request["path"] for request in price_requests}
    assert [put for put in price_puts if put[0] in tp3_price_paths] == [
        (
            first_put["path"],
            {"component": "transport", "amount": 250.0, "currency": "USD"},
        ),
        (
            second_put["path"],
            {"component": "transport", "amount": 700.0, "currency": "USD"},
        ),
    ]
    # Bind the price requests to persisted trips so a second changed determinant
    # cannot masquerade as sensitivity to entered prices.
    first_frame = trip_frames[first_put["path"]]
    second_frame = trip_frames[second_put["path"]]
    assert first_frame["origin"] == second_frame["origin"] == "Seattle"
    assert first_frame["primary_regions"] == second_frame["primary_regions"] == ["Chicago"]
    assert first_frame["traveler_party"] == second_frame["traveler_party"]
    assert first_frame["traveler_party"]["traveler_count"] == 1
    for field in ("start_date", "end_date", "duration_days"):
        assert first_frame[field] is not None
        assert first_frame[field] == second_frame[field]

    persisted_totals = [
        read["body"]["total"]["typical_amount"] for read in (first_read, second_read)
    ]
    assert persisted_totals == [250.0, 700.0]
    assert [item["requested_total"] for item in price_pair] == persisted_totals
    assert [item["entered_total"] for item in price_pair] == persisted_totals
    for item, total in zip(price_pair, persisted_totals, strict=True):
        measured_totals = [
            (figure["estimated_total"] or {}).get("typical_amount") for figure in item["figures"]
        ]
        assert measured_totals and set(measured_totals) == {total}

    assert set(evidence["pairs"]) == {"destination", "price"}
    controls = evidence["controls"]
    if party_response in {"unavailable", "malformed", "interrupted"}:
        expected_error = {
            "unavailable": "contract route failed",
            "malformed": "NoneType",
            "interrupted": "party control response interrupted",
        }[party_response]
        assert expected_error in controls["party_error"]
        assert "party" not in controls
        if party_response == "unavailable":
            assert evidence["requests"][-1]["status"] == 503
            assert evidence["requests"][-1]["body"] == {"detail": "party control unavailable"}
        elif party_response == "malformed":
            assert evidence["requests"][-1]["status"] == 200
            assert evidence["requests"][-1]["body"] == {"scenarios": None}
    else:
        party_control = controls["party"]
        assert [item["party"] for item in party_control] == [1, 8]
        assert party_control[0]["figures"]
        if party_response == "empty":
            assert party_control[1]["figures"] == []
        else:
            assert party_control[0]["figures"] == party_control[1]["figures"]
    assert comparison["verdict"] == "WORKS", comparison


@pytest.mark.parametrize("failed_method", ["PUT", "GET"])
@pytest.mark.parametrize("failed_amount", [250.0, 700.0])
def test_tp3_probe_price_request_failures_are_broken(monkeypatch, failed_method, failed_amount):
    import httpx
    from fastapi.testclient import TestClient

    original = TestClient.request
    price_amounts = {}
    failed_requests = []

    def fail_price_request(self, method, url, **kwargs):
        method = method.upper()
        path = str(url)
        if method == "PUT" and _is_tp3_comparison_price_path(path):
            price_amounts[path] = kwargs["json"]["amount"]
        if (
            method == failed_method
            and _is_tp3_comparison_price_path(path)
            and price_amounts.get(path) == failed_amount
        ):
            failed_requests.append((method, path))
            return httpx.Response(503, json={"detail": "entered price unavailable"})
        return original(self, method, url, **kwargs)

    monkeypatch.setattr(TestClient, "request", fail_price_request)
    rows = verifier.run_contract_report()
    comparison = next(row for row in rows if row["id"] == "TP3")
    assert comparison["verdict"] == "BROKEN", comparison
    assert len(failed_requests) == 1
    failed_request = comparison["evidence"]["requests"][-1]
    assert (failed_request["method"], failed_request["path"]) == failed_requests[0]
    assert failed_request["status"] == 503
    assert failed_request["body"] == {"detail": "entered price unavailable"}
    error = comparison["evidence"]["exception"]
    assert error["type"] == "VerificationFailure"
    assert "contract route failed" in error["message"]
    # A required determinant failure must remain local to TP3's report row.
    assert [row["id"] for row in rows] == [f"TP{index}" for index in range(1, 9)]
    assert all(row["verdict"] != "BROKEN" for row in rows[3:])


@pytest.mark.parametrize("control_failure", ["malformed", "interrupted"])
@pytest.mark.parametrize(
    ("vary_destination", "vary_price", "expected"),
    [
        (True, True, "WORKS"),
        (True, False, "PARTIAL"),
        (False, True, "PARTIAL"),
        (False, False, "FABRICATED"),
    ],
    ids=["working", "destination-only", "price-only", "fabricated"],
)
def test_tp3_control_errors_do_not_change_determinant_verdict(
    monkeypatch, control_failure, vary_destination, vary_price, expected
):
    import httpx

    error = (
        TypeError("malformed party control")
        if control_failure == "malformed"
        else httpx.ReadError("party control response interrupted")
    )

    def observe_pair(_client, _evidence, inputs):
        if inputs[0][1] != inputs[1][1]:
            raise error
        return [
            {
                "requested_total": amount,
                "entered_total": amount,
                "figures": [
                    {
                        "estimated_total": {
                            "currency": "USD",
                            "typical_amount": amount if vary_price else 100.0,
                        },
                        "travel_minutes": 120 if vary_destination and "Iceland" in region else 60,
                    }
                ],
            }
            for region, _count, amount in inputs
        ]

    monkeypatch.setattr(verifier, "_comparison_pair", observe_pair)
    evidence = {}
    assert verifier._probe_comparison(None, evidence) == expected
    assert evidence["controls"] == {"party_error": str(error)}
    assert set(evidence["pairs"]) == {"destination", "price"}


@pytest.mark.parametrize("corrupt_amounts", [(250.0,), (700.0,), (250.0, 700.0)])
def test_tp3_probe_rejects_incorrect_persisted_price_totals(monkeypatch, corrupt_amounts):
    from fastapi.testclient import TestClient

    original = TestClient.request
    requested_amounts = []

    def corrupt_price_write(self, method, url, **kwargs):
        path = str(url)
        if method.upper() == "PUT" and _is_tp3_comparison_price_path(path):
            amount = kwargs["json"]["amount"]
            requested_amounts.append((str(url), amount))
            if amount in corrupt_amounts:
                # Simulate a write bug through the real persistence and workspace routes.
                kwargs["json"] = {**kwargs["json"], "amount": amount * 2}
        return original(self, method, url, **kwargs)

    monkeypatch.setattr(TestClient, "request", corrupt_price_write)
    rows = verifier.run_contract_report()
    comparison = next(row for row in rows if row["id"] == "TP3")
    price_pair = comparison["evidence"]["pairs"]["price"]
    tp3_price_paths = {
        request["path"]
        for request in comparison["evidence"]["requests"]
        if request["path"].endswith("/prices")
    }
    requested_amounts = [amount for url, amount in requested_amounts if url in tp3_price_paths]
    assert requested_amounts == [250.0, 700.0]
    assert [item["requested_total"] for item in price_pair] == requested_amounts
    expected_totals = [
        amount * 2 if amount in corrupt_amounts else amount for amount in requested_amounts
    ]
    assert [item["entered_total"] for item in price_pair] == expected_totals
    # Displaying the same wrong totals must not count as preserving entered prices.
    for item, total in zip(price_pair, expected_totals, strict=True):
        assert item["figures"]
        assert {figure["estimated_total"]["typical_amount"] for figure in item["figures"]} == {
            total
        }
    assert comparison["verdict"] == "PARTIAL", comparison


@pytest.mark.parametrize("corrupt_amount", [250.0, 700.0])
@pytest.mark.parametrize("corruption", ["none", "missing", "stale", "empty"])
def test_tp3_probe_checks_compare_tab_response(monkeypatch, corrupt_amount, corruption):
    import json

    import httpx

    trips = {}
    prices = {}
    corrupted_paths = []

    def create_trip(_client, **kwargs):
        trip_id = f"trip-{len(trips)}"
        trips[trip_id] = kwargs
        return trip_id

    def respond(request):
        path = request.url.path
        trip_id = path.split("/")[3]
        if path.endswith("/prices"):
            if request.method == "PUT":
                prices[trip_id] = json.loads(request.content)["amount"]
            return httpx.Response(
                200, json={"total": {"currency": "USD", "typical_amount": prices[trip_id]}}
            )
        minutes = 120 if trips[trip_id]["region"] == "Reykjavik, Iceland" else 60
        scenarios = [
            {
                "scenario_id": f"scenario-{rank}",
                "rank": rank,
                "metrics": {
                    "estimated_total": {
                        "currency": "USD",
                        "typical_amount": prices.get(trip_id),
                    },
                    "travel_minutes": minutes,
                    "transfers": 0,
                },
            }
            for rank in (1, 2)
        ]
        if prices.get(trip_id) == corrupt_amount and corruption != "none":
            if corruption == "empty":
                scenarios.clear()
            else:
                # One bad displayed total must invalidate the price determinant
                # even though persistence and the remaining scenario are correct.
                scenarios[0]["metrics"]["estimated_total"] = (
                    None
                    if corruption == "missing"
                    else {"currency": "USD", "typical_amount": 999.0}
                )
            if path == f"/api/workspace/{trip_id}":
                corrupted_paths.append(path)
        if path.endswith("/scenarios/compare"):
            return httpx.Response(200, json={"scenarios": scenarios})
        assert path == f"/api/workspace/{trip_id}"
        assert request.method == "GET"
        return httpx.Response(200, json={"route_comparison": {"scenarios": scenarios}})

    monkeypatch.setattr(verifier, "_create_trip", create_trip)
    evidence = {}
    with httpx.Client(
        transport=httpx.MockTransport(respond), base_url="http://testserver"
    ) as client:
        verdict = verifier._probe_comparison(client, evidence)
    assert len(corrupted_paths) == (0 if corruption == "none" else 1)
    assert [item["entered_total"] for item in evidence["pairs"]["price"]] == [250.0, 700.0]
    price_requests = [
        request for request in evidence["requests"] if request["path"].endswith("/prices")
    ]
    assert [request["method"] for request in price_requests] == ["PUT", "GET", "PUT", "GET"]
    assert [request["body"]["total"]["typical_amount"] for request in price_requests] == [
        250.0,
        250.0,
        700.0,
        700.0,
    ]
    assert all(request["status"] == 200 for request in evidence["requests"])
    assert verdict == ("WORKS" if corruption == "none" else "PARTIAL"), evidence


@pytest.mark.parametrize("mismatch", ["price", "policy_preview", "scenario_id"])
def test_tp3_probe_comparison_pair_asserts_compare_endpoint_parity(monkeypatch, mismatch):
    import json

    import httpx

    trips = {}
    prices = {}

    def create_trip(_client, **kwargs):
        trip_id = f"trip-{len(trips)}"
        trips[trip_id] = kwargs
        return trip_id

    def build_scenarios(amount, *, policy_status, id_prefix="scenario"):
        return [
            {
                "scenario_id": f"{id_prefix}-{rank}",
                "rank": rank,
                "metrics": {
                    "estimated_total": (
                        None if amount is None else {"currency": "USD", "typical_amount": amount}
                    ),
                    "travel_minutes": 60,
                    "transfers": 0,
                },
                "policy_preview": {
                    "status": policy_status,
                    "snapshot_available": False,
                },
            }
            for rank in (1, 2)
        ]

    def respond(request):
        path = request.url.path
        trip_id = path.split("/")[3]
        if path.endswith("/prices"):
            if request.method == "PUT":
                prices[trip_id] = json.loads(request.content)["amount"]
            return httpx.Response(
                200, json={"total": {"currency": "USD", "typical_amount": prices[trip_id]}}
            )
        amount = prices.get(trip_id)
        if path == f"/api/workspace/{trip_id}":
            return httpx.Response(
                200,
                json={
                    "route_comparison": {
                        "scenarios": build_scenarios(amount, policy_status="preview_unavailable")
                    }
                },
            )
        assert path == f"/api/workspace/{trip_id}/scenarios/compare"
        compare_amount = None if mismatch == "price" else amount
        compare_policy = "not_applicable" if mismatch == "policy_preview" else "preview_unavailable"
        compare_prefix = "other-scenario" if mismatch == "scenario_id" else "scenario"
        return httpx.Response(
            200,
            json={
                "scenarios": build_scenarios(
                    compare_amount,
                    policy_status=compare_policy,
                    id_prefix=compare_prefix,
                )
            },
        )

    monkeypatch.setattr(verifier, "_create_trip", create_trip)
    evidence = {}
    with (
        httpx.Client(
            transport=httpx.MockTransport(respond), base_url="http://testserver"
        ) as client,
        pytest.raises(
            verifier.VerificationFailure,
            match="scenario comparison endpoint did not match workspace route_comparison",
        ),
    ):
        verifier._comparison_pair(client, evidence, (("Chicago", 1, 250.0), ("Chicago", 1, 700.0)))
    assert any(request["path"].endswith("/scenarios/compare") for request in evidence["requests"])


@pytest.mark.parametrize("corrupt_amount", [250.0, 700.0])
@pytest.mark.parametrize("displayed_total", [None, 999.0], ids=["missing", "stale"])
def test_tp3_probe_rejects_one_incorrect_scenario_total(
    monkeypatch, corrupt_amount, displayed_total
):
    destination_pair = [
        {"figures": [{"travel_minutes": 60}]},
        {"figures": [{"travel_minutes": 120}]},
    ]
    price_pair = [
        {
            "requested_total": amount,
            "entered_total": amount,
            "figures": [
                {"estimated_total": {"currency": "USD", "typical_amount": amount}} for _ in range(2)
            ],
        }
        for amount in (250.0, 700.0)
    ]
    # Persistence is correct and one scenario still displays the entered price.
    # A single missing or stale scenario in either observation must prevent WORKS.
    corrupt_observation = next(
        item for item in price_pair if item["entered_total"] == corrupt_amount
    )
    corrupt_observation["figures"][0]["estimated_total"] = (
        None if displayed_total is None else {"currency": "USD", "typical_amount": displayed_total}
    )

    def observe_pair(_client, _evidence, inputs):
        if inputs[0][2] is not None:
            return price_pair
        if inputs[0][0] != inputs[1][0]:
            return destination_pair
        return [
            {"figures": [{"travel_minutes": 60}]},
            {"figures": [{"travel_minutes": 60}]},
        ]

    monkeypatch.setattr(verifier, "_comparison_pair", observe_pair)
    evidence = {}
    assert verifier._probe_comparison(None, evidence) == "PARTIAL", evidence
    corrupt_observation["figures"][0]["estimated_total"] = {
        "currency": "USD",
        "typical_amount": corrupt_amount,
    }
    assert verifier._probe_comparison(None, evidence) == "WORKS", evidence


def test_product_probe_report_lists_every_contract_id():
    import re

    contract = (verifier.REPO_ROOT / "docs/PRODUCT_CONTRACT.md").read_text()
    ids = re.findall(r"^\| (TP\d+) \|", contract, re.MULTILINE)
    rows = verifier.run_contract_report()
    assert [row["id"] for row in rows] == ids
    assert len(rows) == 8
    assert all(row["verdict"] in verifier.CONTRACT_VERDICTS and row["evidence"] for row in rows)
    planner = rows[3]
    assert planner["verdict"] == "PARTIAL"
    assert len(set(planner["evidence"]["reply_sha256"])) == 2
    assert all(item["mode"] == "fallback" for item in planner["evidence"]["runtimes"])


def test_contract_report_tp8_switches_active_saved_scenarios():
    rows = verifier.run_contract_report()
    active_saved = next(row for row in rows if row["id"] == "TP8")
    assert active_saved["verdict"] == "WORKS", active_saved
    observation = active_saved["evidence"]["active_saved_scenario"]
    assert observation["before"] == observation["first_id"]
    assert observation["after"] == observation["second_id"]
    assert active_saved["evidence"]["saved_scenario_count"] >= 2

    active_puts = [
        request
        for request in active_saved["evidence"]["requests"]
        if request["method"] == "PUT" and "/active-saved-scenario" in str(request["path"])
    ]
    assert len(active_puts) >= 2, active_puts
    assert (
        active_puts[-2]["body"]["session"]["current_saved_scenario_id"] == observation["second_id"]
    )
    assert (
        active_puts[-1]["body"]["session"]["current_saved_scenario_id"] == observation["first_id"]
    )
    assert observation["proposal_after_second"] == observation["second_id"]
    assert observation["proposal_after_restore"] == observation["first_id"]


def test_tp8_probe_broken_when_active_switch_not_persisted(monkeypatch):
    import copy

    import httpx
    from fastapi.testclient import TestClient

    original = TestClient.request

    def corrupt_active_switch(self, method, url, **kwargs):
        response = original(self, method, url, **kwargs)
        if method.upper() != "PUT" or "/active-saved-scenario" not in str(url):
            return response
        requested_id = (kwargs.get("json") or {}).get("saved_scenario_id")
        if not requested_id:
            return response
        body = copy.deepcopy(response.json())
        saved_scenarios = body.get("saved_scenarios") or []
        first_id = saved_scenarios[0]["saved_scenario_id"] if saved_scenarios else None
        if (
            first_id
            and requested_id != first_id
            and body["session"]["current_saved_scenario_id"] == requested_id
        ):
            body["session"]["current_saved_scenario_id"] = first_id
            return httpx.Response(response.status_code, json=body)
        return response

    monkeypatch.setattr(TestClient, "request", corrupt_active_switch)
    rows = verifier.run_contract_report()
    active_saved = next(row for row in rows if row["id"] == "TP8")
    assert active_saved["verdict"] == "BROKEN", active_saved


def test_tp8_probe_broken_when_restore_keeps_second_idea(monkeypatch):
    import copy

    import httpx
    from fastapi.testclient import TestClient

    original = TestClient.request
    requested_ids: list[str] = []

    def retain_second_on_restore(self, method, url, **kwargs):
        response = original(self, method, url, **kwargs)
        if method.upper() != "PUT" or "/active-saved-scenario" not in str(url):
            return response
        requested_id = (kwargs.get("json") or {}).get("saved_scenario_id")
        if not requested_id:
            return response
        previous_id = requested_ids[-1] if requested_ids else None
        requested_ids.append(requested_id)
        body = copy.deepcopy(response.json())
        # The probe's first PUT seeds the first idea; only the later restore PUT to that
        # idea (after the second one) misbehaves.
        first_id = requested_ids[0]
        if (
            requested_id == first_id
            and previous_id not in (None, first_id)
            and body["session"]["current_saved_scenario_id"] == requested_id
        ):
            body["session"]["current_saved_scenario_id"] = previous_id
            return httpx.Response(response.status_code, json=body)
        return response

    monkeypatch.setattr(TestClient, "request", retain_second_on_restore)
    rows = verifier.run_contract_report()
    active_saved = next(row for row in rows if row["id"] == "TP8")
    assert active_saved["verdict"] == "BROKEN", active_saved
    observation = active_saved["evidence"]["active_saved_scenario"]
    assert observation["after"] == observation["second_id"]
    active_puts = [
        request
        for request in active_saved["evidence"]["requests"]
        if request["method"] == "PUT" and "/active-saved-scenario" in str(request["path"])
    ]
    restore_put = active_puts[-1]
    assert restore_put["body"]["session"]["current_saved_scenario_id"] == observation["second_id"]


def test_tp8_probe_broken_when_proposal_source_mismatch(monkeypatch):
    import copy

    import httpx
    from fastapi.testclient import TestClient

    original = TestClient.request

    def corrupt_proposal_submit(self, method, url, **kwargs):
        response = original(self, method, url, **kwargs)
        if method.upper() != "POST" or not str(url).endswith("/proposal/submit"):
            return response
        body = copy.deepcopy(response.json())
        proposal = dict(dict(body.get("proposal_state") or {}).get("proposal") or {})
        source_version = dict(proposal.get("source_version") or {})
        if source_version.get("saved_scenario_id"):
            source_version["saved_scenario_id"] = "saved-scenario:wrong-id"
            proposal["source_version"] = source_version
            body["proposal_state"]["proposal"] = proposal
        return httpx.Response(response.status_code, json=body)

    monkeypatch.setattr(TestClient, "request", corrupt_proposal_submit)
    rows = verifier.run_contract_report()
    active_saved = next(row for row in rows if row["id"] == "TP8")
    assert active_saved["verdict"] == "BROKEN", active_saved


def test_contract_report_tp8_partial_without_two_saved_scenarios(monkeypatch):
    import copy

    import httpx
    from fastapi.testclient import TestClient

    original = TestClient.request

    def trim_saved_scenarios(self, method, url, **kwargs):
        response = original(self, method, url, **kwargs)
        if method.upper() != "GET" or "trip-contract-active-saved-idea" not in str(url):
            return response
        payload = copy.deepcopy(response.json())
        saved_scenarios = payload.get("saved_scenarios") or []
        if len(saved_scenarios) > 1:
            payload["saved_scenarios"] = saved_scenarios[:1]
            payload["session"]["current_saved_scenario_id"] = saved_scenarios[0][
                "saved_scenario_id"
            ]
            return httpx.Response(response.status_code, json=payload)
        return response

    monkeypatch.setattr(TestClient, "request", trim_saved_scenarios)
    rows = verifier.run_contract_report()
    active_saved = next(row for row in rows if row["id"] == "TP8")
    assert active_saved["verdict"] == "PARTIAL", active_saved
    assert active_saved["evidence"]["saved_scenario_count"] == 1


@pytest.mark.parametrize(
    ("first_reply", "second_reply", "mode", "expected"),
    [
        (
            "Static canned planner reply.",
            "Static canned planner reply.",
            "model",
            "FABRICATED",
        ),
        (
            "Understood, canceling this trip now.",
            "Could you clarify what you need?",
            "fallback",
            "PARTIAL",
        ),
        (
            "You asked: Cancel my trip. I no longer want to travel.",
            "Unrecognized input.",
            "model",
            "PARTIAL",
        ),
        (
            "Understood, canceling this trip and holding bookings.",
            "Could you clarify your travel request?",
            "model",
            "WORKS",
        ),
        (
            "I cannot help with cancelling this trip",
            "Could you clarify your travel request?",
            "model",
            "PARTIAL",
        ),
        (
            "Understood, cancelling this trip and holding bookings.",
            "Could you clarify your travel request?",
            "model",
            "WORKS",
        ),
        (
            "I cannot issue a refund, but I am cancelling your trip.",
            "Could you clarify your travel request?",
            "model",
            "WORKS",
        ),
        (
            "I cannot issue a refund but I am cancelling your trip.",
            "Could you clarify your travel request?",
            "model",
            "WORKS",
        ),
    ],
    ids=[
        "byte-identical",
        "fallback-mode",
        "echoed-request",
        "cancellation-acknowledged",
        "cancellation-refused",
        "cancelling-acknowledged",
        "refund-refused-cancellation-acknowledged",
        "refund-refused-cancellation-acknowledged-without-comma",
    ],
)
def test_product_probe_planner_cancellation_classifications(
    monkeypatch, first_reply, second_reply, mode, expected
):
    import httpx
    from fastapi.testclient import TestClient

    replies = iter((first_reply, second_reply))
    original = TestClient.request

    def turn_override(self, method, url, **kwargs):
        response = original(self, method, url, **kwargs)
        if method.upper() == "POST" and str(url).endswith("/turns"):
            payload = response.json()
            payload["messages"].append({"role": "assistant", "content": next(replies)})
            payload["runtime"] = {**payload.get("runtime", {}), "mode": mode}
            return httpx.Response(response.status_code, json=payload)
        return response

    monkeypatch.setattr(TestClient, "request", turn_override)
    rows = verifier.run_contract_report()
    planner = next(row for row in rows if row["id"] == "TP4")
    assert planner["verdict"] == expected
    assert len(planner["evidence"]["reply_sha256"]) == 2


def test_contract_report_survives_negative_journey_and_keeps_exit_zero(
    monkeypatch, tmp_path, capsys
):
    import json

    def failed_journey(**kwargs):
        raise verifier.VerificationFailure("deliberately failed strict journey")

    monkeypatch.setattr(verifier, "run_product_journeys", failed_journey)
    target = tmp_path / "product-probe.json"
    assert verifier.main(["--live-tpp", "off", "--contract-report", str(target)]) == 0
    rows = json.loads(target.read_text())
    assert len(rows) == 8
    assert verifier.contract_headline(rows) in capsys.readouterr().out


def test_contract_report_captures_route_failure_and_continues(monkeypatch):
    import httpx
    from fastapi.testclient import TestClient

    original = TestClient.request

    def failed_request(self, method, url, **kwargs):
        if str(url).endswith("/scenarios/compare"):
            return httpx.Response(503, json={"detail": "probe transport unavailable"})
        return original(self, method, url, **kwargs)

    monkeypatch.setattr(TestClient, "request", failed_request)
    rows = verifier.run_contract_report()
    assert rows[2]["verdict"] == "BROKEN"
    assert rows[2]["evidence"]["requests"][0]["status"] == 503
    assert rows[6]["evidence"]["requests"]


def test_contract_report_tp3_not_fabricated_without_monkeypatch():
    rows = verifier.run_contract_report()
    comparison = next(row for row in rows if row["id"] == "TP3")
    assert comparison["verdict"] in {"WORKS", "PARTIAL"}, comparison

    trips = next(row for row in rows if row["id"] == "TP2")
    assert [
        request["body"]["trip"]["trip_frame"]["origin"] for request in trips["evidence"]["requests"]
    ] == ["Seattle", "Seattle"], trips

    destinations = comparison["evidence"]["pairs"]["destination"]
    assert [item["destination"] for item in destinations] == [
        "Chicago",
        "Reykjavik, Iceland",
    ]
    assert [item["party"] for item in destinations] == [1, 1]
    travel_minutes = [
        [figure["travel_minutes"] for figure in item["figures"]] for item in destinations
    ]
    # Changing another metric must not hide the local-only 45-minute fallback.
    assert all(
        minutes and all(value > 45 for value in minutes) for minutes in travel_minutes
    ), comparison
    assert set(travel_minutes[0]) != set(travel_minutes[1]), comparison


def test_contract_report_missing_origin_exposes_local_only_destination_figures(
    monkeypatch,
):
    from fastapi.testclient import TestClient

    original_request = TestClient.request

    def omit_origin(self, method, url, **kwargs):
        # Change only the probe input; keep the real routes and scenario engine.
        if method.upper() == "POST" and str(url) == "/api/trips":
            kwargs["json"]["trip_frame"].pop("origin", None)
        return original_request(self, method, url, **kwargs)

    with monkeypatch.context() as patch:
        patch.setattr(TestClient, "request", omit_origin)
        rows = verifier.run_contract_report()

    trips = next(row for row in rows if row["id"] == "TP2")
    assert len(trips["evidence"]["requests"]) == 2, trips
    assert all(
        not request["body"]["trip"]["trip_frame"].get("origin")
        for request in trips["evidence"]["requests"]
    ), trips

    comparison = next(row for row in rows if row["id"] == "TP3")
    assert comparison["verdict"] == "PARTIAL", comparison
    destinations = comparison["evidence"]["pairs"]["destination"]
    assert [item["destination"] for item in destinations] == [
        "Chicago",
        "Reykjavik, Iceland",
    ]
    assert [item["party"] for item in destinations] == [1, 1]
    for item in destinations:
        assert item["figures"], comparison
        assert {figure["travel_minutes"] for figure in item["figures"]} == {45}, comparison
