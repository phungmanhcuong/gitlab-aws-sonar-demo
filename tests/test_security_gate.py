"""scripts/security_gate.py, run the way the security-gate CI job runs it."""

import json
import runpy
import sys
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "security_gate.py"


def finding(severity: str | None, name: str = "finding") -> dict[str, object]:
    item: dict[str, object] = {"name": name, "location": {"file": "app/src/x.py", "start_line": 7}}
    if severity is not None:
        item["severity"] = severity
    return item


def write_report(path: Path, scan_type: str, findings: list[dict[str, object]]) -> str:
    path.write_text(json.dumps({"scan": {"type": scan_type}, "vulnerabilities": findings}))
    return str(path)


def run_gate(monkeypatch: pytest.MonkeyPatch, *argv: str) -> object:
    monkeypatch.setattr(sys, "argv", [str(SCRIPT), *argv])
    with pytest.raises(SystemExit) as exit_info:
        runpy.run_path(str(SCRIPT), run_name="__main__")
    return exit_info.value.code


def test_passes_on_clean_reports_and_skips_reports_that_were_not_produced(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    sast = write_report(tmp_path / "gl-sast-report.json", "sast", [])
    missing = str(tmp_path / "gl-secret-detection-report.json")

    assert run_gate(monkeypatch, sast, missing) == 0

    out = capsys.readouterr().out
    assert f"{sast}: sast, 0 finding(s)" in out
    assert f"{missing}: not produced" in out
    assert "security gate: passed" in out


def test_findings_below_the_floor_are_listed_but_do_not_block(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    findings = [finding("Medium", "weak hash"), finding("Low"), finding(None, "no severity")]
    sast = write_report(tmp_path / "sast.json", "sast", findings)

    assert run_gate(monkeypatch, sast) == 0

    out = capsys.readouterr().out
    assert "note  Medium   app/src/x.py:7  weak hash" in out
    assert "note  Unknown  app/src/x.py:7  no severity" in out
    assert "BLOCK" not in out


@pytest.mark.parametrize("severity", ["High", "Critical"])
def test_high_and_critical_sast_findings_fail_the_gate(
    severity: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    sast = write_report(tmp_path / "sast.json", "sast", [finding("Medium"), finding(severity, "sql injection")])

    assert run_gate(monkeypatch, sast) == 1

    out = capsys.readouterr().out
    assert f"BLOCK {severity:<8} app/src/x.py:7  sql injection" in out
    assert "security gate: FAILED, 1 blocking finding(s)" in out


@pytest.mark.parametrize(
    ("fail_on", "expected"),
    [("Medium", 1), ("High", 0), ("Critical", 0)],
)
def test_fail_on_moves_the_floor(
    fail_on: str, expected: int, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    sast = write_report(tmp_path / "sast.json", "sast", [finding("Medium")])

    assert run_gate(monkeypatch, "--fail-on", fail_on, sast) == expected


def test_any_secret_detection_finding_blocks_whatever_its_severity(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    sast = write_report(tmp_path / "sast.json", "sast", [finding("Low")])
    secrets = write_report(tmp_path / "secrets.json", "secret_detection", [finding("Low"), finding("Info")])

    assert run_gate(monkeypatch, sast, secrets) == 1
    assert "security gate: FAILED, 2 blocking finding(s)" in capsys.readouterr().out


def test_a_finding_without_location_or_name_is_still_reported(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    report = tmp_path / "sast.json"
    report.write_text(json.dumps({"vulnerabilities": [{"severity": "High", "message": "from message"}]}))

    assert run_gate(monkeypatch, str(report)) == 1

    out = capsys.readouterr().out
    assert f"{report}: unknown, 1 finding(s)" in out
    assert "BLOCK High     ?:?  from message" in out


def test_a_report_that_cannot_be_read_never_passes_the_gate(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    truncated = tmp_path / "truncated.json"
    truncated.write_text('{"scan": {"type": "sast"}, "vulnerabilities": [')
    odd_severity = write_report(tmp_path / "odd.json", "sast", [finding("Catastrophic")])

    for report in (str(truncated), odd_severity):
        monkeypatch.setattr(sys, "argv", [str(SCRIPT), report])
        with pytest.raises(ValueError):  # json.JSONDecodeError is a ValueError too
            runpy.run_path(str(SCRIPT), run_name="__main__")


def test_an_unknown_fail_on_level_is_a_usage_error(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    sast = write_report(tmp_path / "sast.json", "sast", [])

    assert run_gate(monkeypatch, "--fail-on", "Severe", sast) == 2
