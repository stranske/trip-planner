"""Guard PRODUCT_CONTRACT.md status cells against offline product-probe drift."""

from __future__ import annotations

import json
import re
from collections import Counter
from pathlib import Path
from typing import cast
from unittest.mock import Mock

import pytest
from pypdf import PdfWriter
from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject

from scripts import check_full_product_verification as verifier


def _contract_status_by_id(contract_text: str) -> dict[str, str]:
    rows: dict[str, str] = {}
    for match in re.finditer(
        r"^[ \t]*\|[ \t]*(TP\d+)[ \t]*\|(.*)\|[ \t]*$",
        contract_text,
        re.MULTILINE,
    ):
        contract_id = match.group(1)
        assert contract_id not in rows, f"Duplicate contract ID: {contract_id}"
        cells = [cell.strip() for cell in re.split(r"(?<!\\)\|", match.group(2))]
        assert len(cells) == 4, f"Expected five columns for {contract_id}"
        status = cells[3]
        assert status in verifier.CONTRACT_VERDICTS, f"Invalid status for {contract_id}: {status!r}"
        rows[contract_id] = status
    return rows


def test_product_contract_status_column_matches_offline_probe() -> None:
    contract_path = verifier.REPO_ROOT / "docs" / "PRODUCT_CONTRACT.md"
    contract_text = contract_path.read_text(encoding="utf-8")
    documented = _contract_status_by_id(contract_text)
    probe_rows = verifier.run_contract_report()
    probe = {row["id"]: row["verdict"] for row in probe_rows}
    assert len(probe_rows) == len(probe), "Duplicate contract IDs in offline probe"
    assert documented.keys() == probe.keys() == {f"TP{i}" for i in range(1, 9)}
    mismatches = {
        tp: {"documented": documented[tp], "probe": probe[tp]}
        for tp in documented
        if documented[tp] != probe[tp]
    }
    assert not mismatches, mismatches


def test_product_contract_status_column_matches_cli_report(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    report_path = tmp_path / "product-probe.json"
    assert verifier.main(["--live-tpp", "off", "--contract-report", str(report_path)]) == 0
    report = json.loads(report_path.read_text(encoding="utf-8"))
    documented = _contract_status_by_id(
        (verifier.REPO_ROOT / "docs" / "PRODUCT_CONTRACT.md").read_text(encoding="utf-8")
    )
    assert len(report) == len(documented) == 8
    assert {row["id"]: row["verdict"] for row in report} == documented

    # Derive the expected headline from the document, independently of the report.
    counts = Counter(documented.values())
    expected_headline = (
        "product-probe: "
        + ", ".join(f"{verdict} {counts[verdict]}" for verdict in verifier.CONTRACT_VERDICTS)
        + f" of {len(documented)}"
    )
    assert expected_headline in capsys.readouterr().out.splitlines()


def test_pre_1962_tp3_fabricated_fails_against_works_probe(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Restore TP3 FABRICATED while the probe reports WORKS → drift fails.

    Uses the real ``docs/PRODUCT_CONTRACT.md`` table shape (not a stub row) so a
    parser that only works on minimal fixtures cannot satisfy the deliberate-break
    gate. Probe is monkeypatched to the current offline map with TP3 WORKS.
    """
    real_text = (verifier.REPO_ROOT / "docs" / "PRODUCT_CONTRACT.md").read_text(encoding="utf-8")
    assert _contract_status_by_id(real_text)["TP3"] == "WORKS"

    broken_lines: list[str] = []
    replaced = False
    for line in real_text.splitlines(keepends=True):
        if (
            not replaced
            and re.match(r"^[ \t]*\|[ \t]*TP3[ \t]*\|", line)
            and re.search(r"\|[ \t]*WORKS[ \t]*\|[ \t]*$", line)
        ):
            line = re.sub(r"\|[ \t]*WORKS[ \t]*\|([ \t]*\n?)$", r"| FABRICATED |\1", line, count=1)
            replaced = True
        broken_lines.append(line)
    assert replaced, "TP3 WORKS status cell not found in PRODUCT_CONTRACT.md"
    broken_text = "".join(broken_lines)
    assert _contract_status_by_id(broken_text)["TP3"] == "FABRICATED"

    contract_path = tmp_path / "docs" / "PRODUCT_CONTRACT.md"
    contract_path.parent.mkdir()
    contract_path.write_text(broken_text, encoding="utf-8")
    monkeypatch.setattr(verifier, "REPO_ROOT", tmp_path)
    probe = {f"TP{i}": "WORKS" if i in {1, 2, 3, 5, 6, 8} else "PARTIAL" for i in range(1, 9)}
    monkeypatch.setattr(
        verifier,
        "run_contract_report",
        lambda: [{"id": contract_id, "verdict": status} for contract_id, status in probe.items()],
    )

    with pytest.raises(AssertionError) as failure:
        test_product_contract_status_column_matches_offline_probe()

    assert str({"TP3": {"documented": "FABRICATED", "probe": "WORKS"}}) in str(failure.value)


@pytest.mark.parametrize(
    "changed_verdicts",
    [
        {"TP3": "FABRICATED"},
        {"TP5": "BROKEN"},
        {"TP6": "BROKEN"},
        {"TP7": "BROKEN"},
        # A headline-only comparison would miss this swap between contract IDs.
        {"TP3": "WORKS", "TP5": "PARTIAL"},
    ],
    ids=["stale-tp3", "stale-tp5", "stale-tp6", "stale-tp7", "same-headline"],
)
@pytest.mark.parametrize("changed_source", ["document", "probe"])
def test_drift_guard_rejects_changed_verdicts(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    changed_verdicts: dict[str, str],
    changed_source: str,
) -> None:
    documented = {f"TP{i}": "WORKS" if i in {1, 2, 5, 6, 8} else "PARTIAL" for i in range(1, 9)}
    probe = documented.copy()
    if changed_source == "document":
        documented.update(changed_verdicts)
    else:
        probe.update(changed_verdicts)
    contract_path = tmp_path / "docs" / "PRODUCT_CONTRACT.md"
    contract_path.parent.mkdir()
    contract_path.write_text(
        "\n".join(
            f"| {contract_id} | journey | route | probe | {status} |"
            for contract_id, status in documented.items()
        ),
        encoding="utf-8",
    )
    monkeypatch.setattr(verifier, "REPO_ROOT", tmp_path)
    probe_rows = [{"id": contract_id, "verdict": status} for contract_id, status in probe.items()]
    monkeypatch.setattr(verifier, "run_contract_report", lambda: probe_rows)

    with pytest.raises(AssertionError) as failure:
        test_product_contract_status_column_matches_offline_probe()

    mismatches = {
        contract_id: {"documented": documented[contract_id], "probe": probe[contract_id]}
        for contract_id in changed_verdicts
    }
    assert str(mismatches) in str(failure.value)


@pytest.mark.parametrize("duplicate_verdict", ["WORKS", "BROKEN"])
def test_drift_guard_rejects_duplicate_probe_ids(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, duplicate_verdict: str
) -> None:
    contract_path = tmp_path / "docs" / "PRODUCT_CONTRACT.md"
    contract_path.parent.mkdir()
    contract_path.write_text(
        "\n".join(f"| TP{i} | journey | route | probe | WORKS |" for i in range(1, 9)),
        encoding="utf-8",
    )
    # A later matching verdict must not hide an earlier conflicting observation.
    probe_rows = [{"id": "TP1", "verdict": duplicate_verdict}] + [
        {"id": f"TP{i}", "verdict": "WORKS"} for i in range(1, 9)
    ]
    monkeypatch.setattr(verifier, "REPO_ROOT", tmp_path)
    monkeypatch.setattr(verifier, "run_contract_report", lambda: probe_rows)

    with pytest.raises(AssertionError, match="Duplicate contract IDs in offline probe"):
        test_product_contract_status_column_matches_offline_probe()


@pytest.mark.parametrize(
    "duplicate",
    [
        "| TP1 | current | route | probe | WORKS |",
        "|TP1| current |route|probe|WORKS|",
        "  | TP1 | current | route | probe | WORKS |  ",
        "| TP1 | current | route | probe | works |",
    ],
)
def test_duplicate_contract_id_cannot_hide_stale_status(duplicate: str) -> None:
    text = f"| TP1 | stale | route | probe | BROKEN |\n{duplicate}\n"
    with pytest.raises(AssertionError, match="Duplicate contract ID: TP1"):
        _contract_status_by_id(text)


def test_contract_status_parser_accepts_markdown_table_spacing() -> None:
    text = "  |TP1| traveller | route | probe |WORKS|  \n\t| TP2 | trip |route|probe|PARTIAL|\n"
    assert _contract_status_by_id(text) == {"TP1": "WORKS", "TP2": "PARTIAL"}


@pytest.mark.parametrize("cell_index", range(3), ids=["journey", "route", "probe"])
def test_contract_status_parser_accepts_escaped_pipes(cell_index: int) -> None:
    cells = ["traveller", "route", "probe", "PARTIAL"]
    cells[cell_index] += r" \| alternative"
    assert _contract_status_by_id("| TP3 | " + " | ".join(cells) + " |") == {"TP3": "PARTIAL"}


@pytest.mark.parametrize("status", ["works", "UNKNOWN", ""])
def test_invalid_contract_status_is_reported(status: str) -> None:
    with pytest.raises(AssertionError, match="Invalid status for TP1"):
        _contract_status_by_id(f"| TP1 | traveller | route | probe | {status} |\n")


@pytest.mark.parametrize(
    "row",
    [
        "| TP1 | traveller | route | WORKS |",
        "| TP1 | traveller | route | probe | extra | WORKS |",
        r"| TP1 | traveller \| route | probe | WORKS |",
    ],
)
def test_contract_status_parser_rejects_wrong_column_count(row: str) -> None:
    with pytest.raises(AssertionError, match="Expected five columns for TP1"):
        _contract_status_by_id(row)


def _valid_browser_canary_result(*, commit: str, ci_run_id: str = "run-1") -> dict[str, object]:
    return {
        "schema_version": verifier.BROWSER_CANARY_RESULT_SCHEMA_VERSION,
        "git_commit": commit,
        "ci_run_id": ci_run_id,
        "journey": verifier.APPROVAL_PACKET_JOURNEY_ID,
        "journey_test_title": "approval-packet-journey",
        "outcome": "pass",
        "print_invoked": True,
        "pdf_verified": True,
        "pdf_filename": "approval-packet-print.pdf",
        "trip_title": "Canary Denver client briefing",
        "fare_text": "$486",
        "verdict_text": "Passed the travel policy check",
        "document_assertions": {
            "contains_trip_title": True,
            "contains_fare": True,
            "contains_verdict": True,
            "excludes_print_controls": True,
            "excludes_workspace_navigation": True,
        },
    }


@pytest.fixture
def browser_receipt_with_pdf_text(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> dict[str, object]:
    result = _valid_browser_canary_result(commit="abc", ci_run_id="1")
    (tmp_path / str(result["pdf_filename"])).touch()
    monkeypatch.setattr(
        verifier,
        "_approval_packet_pdf_text",
        lambda path: "Canary Denver client briefing\n$486\nPassed the travel policy check",
    )
    return result


@pytest.mark.parametrize(
    "pdf_text",
    [
        pytest.param(
            "Canary Denver client briefing\n$486\nPassed the travel policy check",
            id="plain",
        ),
        pytest.param(
            "Canary Denver client brieﬁng\n$486\nPassed the travel policy check",
            id="ligature",
        ),
        pytest.param(
            "Canary Denver\nclient briefing  $486  Passed the\ntravel policy check",
            id="wrapped-whitespace",
        ),
    ],
)
def test_tp7_works_when_backend_ready_and_browser_pdf_verified(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    browser_receipt_with_pdf_text: dict[str, object],
    pdf_text: str,
) -> None:
    monkeypatch.setattr(verifier, "_approval_packet_pdf_text", lambda path: pdf_text)
    rows = verifier.run_contract_report(
        browser_canary_result=browser_receipt_with_pdf_text,
        browser_artifact_dir=tmp_path,
        expected_commit="abc",
        expected_ci_run_id="1",
    )
    tp7 = next(row for row in rows if row["id"] == "TP7")
    assert tp7["verdict"] == "WORKS"
    assert tp7["evidence"]["tp7_browser_evidence"]["evidence_level"] == "browser_canary"


@pytest.mark.parametrize(
    ("updates", "omitted_field", "commit", "reason"),
    [
        pytest.param(None, None, "abc", "No browser canary result", id="missing"),
        pytest.param({"outcome": "fail"}, None, "abc", "outcome is 'fail'", id="failed"),
        pytest.param({"schema_version": 2}, None, "abc", "schema_version", id="malformed"),
        pytest.param({"git_commit": "stale"}, None, "abc", "git_commit is stale", id="stale"),
        pytest.param({}, None, "", "Current git commit could not be resolved", id="unknown-head"),
        pytest.param({"ci_run_id": "2"}, None, "abc", "ci_run_id does not match", id="wrong-run"),
        pytest.param({}, "ci_run_id", "abc", "ci_run_id does not match", id="missing-run"),
        pytest.param({"ci_run_id": None}, None, "abc", "ci_run_id does not match", id="null-run"),
        pytest.param({"ci_run_id": ""}, None, "abc", "ci_run_id does not match", id="empty-run"),
        pytest.param({"print_invoked": False}, None, "abc", "window.print", id="print-not-invoked"),
        pytest.param({"pdf_verified": False}, None, "abc", "pdf_verified", id="invocation-only"),
        pytest.param(
            {"document_assertions": {"contains_verdict": False}},
            None,
            "abc",
            "document_assertions are incomplete or false",
            id="false-assertion",
        ),
        pytest.param({}, "trip_title", "abc", "nonempty trip_title", id="missing-title"),
        pytest.param({"fare_text": " "}, None, "abc", "nonempty fare_text", id="empty-fare"),
        pytest.param(
            {"verdict_text": 1}, None, "abc", "nonempty verdict_text", id="nontext-verdict"
        ),
        pytest.param({}, "pdf_filename", "abc", "requires pdf_filename", id="missing-pdf-name"),
    ],
)
def test_tp7_partial_when_browser_evidence_incomplete(
    tmp_path: Path,
    browser_receipt_with_pdf_text: dict[str, object],
    updates: dict[str, object] | None,
    omitted_field: str | None,
    commit: str,
    reason: str,
) -> None:
    result = None
    if updates is not None:
        result = browser_receipt_with_pdf_text
        if "document_assertions" in updates:
            assertions = cast(dict[str, bool], result["document_assertions"])
            assertions.update(cast(dict[str, bool], updates["document_assertions"]))
        else:
            result.update(updates)
        if omitted_field is not None:
            del result[omitted_field]
    rows = verifier.run_contract_report(
        browser_canary_result=result,
        browser_artifact_dir=tmp_path,
        expected_commit=commit,
        expected_ci_run_id="1",
    )
    tp7 = next(row for row in rows if row["id"] == "TP7")
    assert tp7["verdict"] == "PARTIAL"
    assert "reason" in tp7["evidence"]["tp7_browser_evidence"]
    assert reason in tp7["evidence"]["tp7_browser_evidence"]["reason"]


@pytest.mark.parametrize(
    ("receipt_content", "reason"),
    [
        pytest.param(None, "result file missing", id="missing"),
        pytest.param(b"{", "not valid JSON", id="invalid-json"),
        pytest.param(b"\xff", "not valid UTF-8", id="invalid-utf8"),
        pytest.param(b"[]", "must be a JSON object", id="invalid-shape"),
        pytest.param("directory", "Could not read browser canary result", id="unreadable"),
    ],
)
def test_tp7_cli_preserves_browser_result_load_failure(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    receipt_content: bytes | str | None,
    reason: str,
) -> None:
    receipt = tmp_path / "approval-packet-browser-result.json"
    if receipt_content == "directory":
        receipt.mkdir()
    elif isinstance(receipt_content, bytes):
        receipt.write_bytes(receipt_content)
    monkeypatch.setattr(verifier, "run_product_journeys", lambda **kwargs: [])
    report = tmp_path / "report.json"
    assert (
        verifier.main(
            [
                "--live-tpp",
                "off",
                "--contract-report",
                str(report),
                "--browser-canary-result",
                str(receipt),
            ]
        )
        == 0
    )
    tp7 = next(row for row in json.loads(report.read_text(encoding="utf-8")) if row["id"] == "TP7")
    assert tp7["verdict"] == "PARTIAL"
    assert reason in tp7["evidence"]["tp7_browser_evidence"]["reason"]


@pytest.mark.parametrize("schema_version", [True, 1.0], ids=["boolean", "float"])
def test_tp7_rejects_noninteger_browser_result_schema_version(
    tmp_path: Path,
    browser_receipt_with_pdf_text: dict[str, object],
    schema_version: bool | float,
) -> None:
    browser_receipt_with_pdf_text["schema_version"] = schema_version

    accepted, evidence = verifier._assess_tp7_browser_evidence(
        browser_receipt_with_pdf_text,
        browser_artifact_dir=tmp_path,
        expected_commit="abc",
        expected_ci_run_id="1",
    )

    assert not accepted
    assert "schema_version" in evidence["reason"]


def test_tp7_rejects_numeric_browser_result_git_commit(
    tmp_path: Path, browser_receipt_with_pdf_text: dict[str, object]
) -> None:
    expected_commit = "1234567890123456789012345678901234567890"
    browser_receipt_with_pdf_text["git_commit"] = int(expected_commit)

    accepted, evidence = verifier._assess_tp7_browser_evidence(
        browser_receipt_with_pdf_text,
        browser_artifact_dir=tmp_path,
        expected_commit=expected_commit,
        expected_ci_run_id="1",
    )

    assert not accepted
    assert evidence["reason"] == "Browser canary result git_commit must be a string."


@pytest.mark.parametrize(
    ("field", "partial_text"),
    [
        ("trip_title", "Denver"),
        ("fare_text", "486"),
        ("verdict_text", "travel policy"),
    ],
)
def test_tp7_rejects_receipts_with_partial_canary_text(
    tmp_path: Path,
    browser_receipt_with_pdf_text: dict[str, object],
    field: str,
    partial_text: str,
) -> None:
    browser_receipt_with_pdf_text[field] = partial_text

    accepted, evidence = verifier._assess_tp7_browser_evidence(
        browser_receipt_with_pdf_text,
        browser_artifact_dir=tmp_path,
        expected_commit="abc",
        expected_ci_run_id="1",
    )

    assert not accepted
    assert f"unexpected {field}" in evidence["reason"]


@pytest.mark.parametrize(
    ("pdf_text", "reason"),
    [
        pytest.param(
            "Canary Denver client briefing $486 Passed the travel policy check", None, id="valid"
        ),
        pytest.param(
            "Canary Denver client briefing Passed the travel policy check",
            "missing fare",
            id="missing-fare",
        ),
        pytest.param(
            "Canary Denver client briefing $486 Passed the travel policy check Print / Export",
            "Print / Export",
            id="print-controls",
        ),
        pytest.param(
            "Canary Denver client briefing $486 Passed the travel policy check Compare",
            "Compare",
            id="navigation",
        ),
        pytest.param(None, "Verified PDF missing", id="missing-file"),
        pytest.param("", "Could not read approval packet PDF", id="unreadable-file"),
    ],
)
def test_tp7_reads_approval_packet_pdf(
    tmp_path: Path, pdf_text: str | None, reason: str | None
) -> None:
    result = _valid_browser_canary_result(commit="abc", ci_run_id="1")
    pdf = tmp_path / str(result["pdf_filename"])
    if pdf_text:
        writer = PdfWriter()
        page = writer.add_blank_page(width=612, height=792)
        font = DictionaryObject(
            {
                NameObject("/Type"): NameObject("/Font"),
                NameObject("/Subtype"): NameObject("/Type1"),
                NameObject("/BaseFont"): NameObject("/Helvetica"),
            }
        )
        page[NameObject("/Resources")] = DictionaryObject(
            {NameObject("/Font"): DictionaryObject({NameObject("/F1"): font})}
        )
        stream = DecodedStreamObject()
        stream.set_data(f"BT /F1 12 Tf 72 720 Td ({pdf_text}) Tj ET".encode("ascii"))
        page.replace_contents(stream.flate_encode())
        writer.write(pdf)
    elif pdf_text == "":
        pdf.write_bytes(b"not a PDF")

    accepted, evidence = verifier._assess_tp7_browser_evidence(
        result, browser_artifact_dir=tmp_path, expected_commit="abc", expected_ci_run_id="1"
    )
    assert accepted is (reason is None)
    if reason is not None:
        assert reason in evidence["reason"]


def test_tp7_broken_without_backend_even_when_browser_passes(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    browser_receipt_with_pdf_text: dict[str, object],
) -> None:
    original_observe = verifier._observe

    def observe_without_packet(
        client: object,
        evidence: dict[str, object],
        method: str,
        path: str,
        **kwargs: object,
    ) -> dict[str, object]:
        if method == "GET" and "/api/workspace/" in path and not path.endswith("/proposal"):
            workspace = original_observe(client, evidence, method, path, **kwargs)  # type: ignore[arg-type]
            return {key: value for key, value in workspace.items() if key != "proposal_state"}
        return original_observe(client, evidence, method, path, **kwargs)  # type: ignore[arg-type]

    monkeypatch.setattr(verifier, "_observe", observe_without_packet)
    rows = verifier.run_contract_report(
        browser_canary_result=browser_receipt_with_pdf_text,
        browser_artifact_dir=tmp_path,
        expected_commit="abc",
        expected_ci_run_id="1",
    )
    tp7 = next(row for row in rows if row["id"] == "TP7")
    assert tp7["verdict"] == "BROKEN"
    assert tp7["evidence"]["tp7_browser_evidence"]["reason"] == "Backend proposal_state missing."


@pytest.mark.parametrize(
    ("has_saved_verdict", "browser_updates", "expected_verdict", "expected_reason"),
    [
        (False, {}, "BROKEN", "Backend proposal_state has no saved policy verdict."),
        (True, None, "PARTIAL", "No browser canary result supplied."),
        (True, {}, "WORKS", None),
        pytest.param(
            True,
            {"ci_run_id": 1},
            "PARTIAL",
            "Browser canary result ci_run_id must be a string.",
            id="nontext-run-id",
        ),
        pytest.param(
            True,
            {"pdf_filename": None},
            "PARTIAL",
            "Browser canary result requires pdf_filename to be 'approval-packet-print.pdf'.",
            id="null-pdf-name",
        ),
    ],
)
def test_tp7_requires_a_saved_backend_verdict(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    browser_receipt_with_pdf_text: dict[str, object],
    has_saved_verdict: bool,
    browser_updates: dict[str, object] | None,
    expected_verdict: str,
    expected_reason: str | None,
) -> None:
    monkeypatch.setattr(
        verifier,
        "_submit_probe_proposal",
        Mock(return_value=("trip-1", {"proposal_state": {"execution_id": "execution-1"}})),
    )
    workspace = {"proposal_state": {"summary": {"has_saved_verdict": has_saved_verdict}}}
    monkeypatch.setattr(verifier, "_observe", Mock(side_effect=[{}, workspace]))
    evidence: dict[str, object] = {}
    browser_result = None
    if browser_updates is not None:
        browser_result = browser_receipt_with_pdf_text | browser_updates

    verdict = verifier._probe_packet(
        Mock(),
        evidence,
        browser_result=browser_result,
        browser_artifact_dir=tmp_path,
        expected_commit="abc",
        expected_ci_run_id="1",
    )

    assert verdict == expected_verdict
    if expected_reason is not None:
        browser_evidence = cast(dict[str, object], evidence["tp7_browser_evidence"])
        assert browser_evidence["reason"] == expected_reason
        if not has_saved_verdict:
            assert browser_evidence["accepted"] is False


def test_tp7_rejects_wrapped_print_controls_in_pdf(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    browser_receipt_with_pdf_text: dict[str, object],
) -> None:
    monkeypatch.setattr(
        verifier,
        "_approval_packet_pdf_text",
        lambda path: "Canary Denver client briefing\n$486\nPassed the travel policy check\nPrint /\nExport",
    )
    accepted, evidence = verifier._assess_tp7_browser_evidence(
        browser_receipt_with_pdf_text,
        browser_artifact_dir=tmp_path,
        expected_commit="abc",
        expected_ci_run_id="1",
    )

    assert not accepted
    assert "Print / Export" in evidence["reason"]


def test_tp7_rejects_nonstring_reject_reason_as_string(
    tmp_path: Path,
    browser_receipt_with_pdf_text: dict[str, object],
) -> None:
    browser_receipt_with_pdf_text["outcome"] = "reject"
    browser_receipt_with_pdf_text["reject_reason"] = ["unexpected", "list"]

    accepted, evidence = verifier._assess_tp7_browser_evidence(
        browser_receipt_with_pdf_text,
        browser_artifact_dir=tmp_path,
        expected_commit="abc",
        expected_ci_run_id="1",
    )

    assert not accepted
    assert isinstance(evidence["reason"], str)
    assert "outcome is 'reject'" in evidence["reason"]


def test_tp7_cli_handles_missing_tp7_row_when_browser_result_supplied(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    receipt = tmp_path / "approval-packet-browser-result.json"
    receipt.write_text("{}", encoding="utf-8")
    monkeypatch.setattr(verifier, "run_product_journeys", lambda **kwargs: [])
    monkeypatch.setattr(verifier, "run_contract_report", lambda **_kwargs: [])
    report = tmp_path / "report.json"

    assert (
        verifier.main(
            [
                "--live-tpp",
                "off",
                "--contract-report",
                str(report),
                "--browser-canary-result",
                str(receipt),
            ]
        )
        == 0
    )
    assert "product-probe browser-canary: not promoted (TP7 not WORKS)" in capsys.readouterr().out


def test_offline_contract_report_unchanged_without_browser_result() -> None:
    rows = verifier.run_contract_report()
    tp7 = next(row for row in rows if row["id"] == "TP7")
    assert tp7["verdict"] == "PARTIAL"
    assert tp7["evidence"]["tp7_browser_evidence"]["evidence_level"] == "offline_backend"
