from __future__ import annotations

import json
from pathlib import Path

import pytest
from typer.testing import CliRunner

from tests.helpers import FakeSec
from tests.unit import test_sections
from tests.unit.test_frames import _sec as frames_sec
from tests.unit.xbrl_data import fake_sec
from tieout import __version__, cli
from tieout.config import Settings
from tieout.sec.client import SecClient

runner = CliRunner()


def _use(monkeypatch: pytest.MonkeyPatch, sec: FakeSec, tmp_path: Path) -> list[Settings]:
    seen: list[Settings] = []

    def make_client(settings: Settings) -> SecClient:
        seen.append(settings)
        return sec.client(tmp_path)

    monkeypatch.setattr(cli, "make_client", make_client)
    monkeypatch.setattr(cli, "_options", cli._Options())
    return seen


def _merged(*secs: FakeSec) -> FakeSec:
    merged = FakeSec()
    for s in secs:
        merged.routes.update(s.routes)
    return merged


def test_version() -> None:
    result = runner.invoke(cli.app, ["--version"])
    assert result.exit_code == 0
    assert result.stdout.strip() == __version__


def test_fact(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    _use(monkeypatch, fake_sec(), tmp_path)
    result = runner.invoke(cli.app, ["fact", "AAPL", "revenue", "FY2024"])
    assert result.exit_code == 0, result.output
    assert "= 391,035,000,000 USD" in result.stdout
    assert "period 2023-10-01..2024-09-28 (FY2024 FY)" in result.stdout

    as_json = runner.invoke(cli.app, ["fact", "AAPL", "revenue", "FY2023", "--original", "--json"])
    assert as_json.exit_code == 0, as_json.output
    assert json.loads(as_json.stdout)["value"] == "383933000000"


def test_fact_miss_exits_1_with_hints(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    _use(monkeypatch, fake_sec(), tmp_path)
    result = runner.invoke(cli.app, ["fact", "AAPL", "revenue", "FY2030"])
    assert result.exit_code == 1
    assert "not found" in result.stderr
    assert "hint:" in result.stderr


def test_bad_input_is_a_clean_error(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    _use(monkeypatch, fake_sec(), tmp_path)
    unknown = runner.invoke(cli.app, ["fact", "NOPE", "revenue", "FY2024"])
    assert unknown.exit_code == 1
    assert "unknown ticker" in unknown.stderr
    assert "hint:" in unknown.stderr
    garbage = runner.invoke(cli.app, ["fact", "AAPL", "revenue", "sometime"])
    assert garbage.exit_code == 1
    assert garbage.stderr.startswith("error:")


def test_offline_flag(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    seen = _use(monkeypatch, fake_sec(), tmp_path)
    result = runner.invoke(cli.app, ["--offline", "fact", "AAPL", "revenue", "FY2024"])
    assert result.exit_code == 0, result.output
    assert seen[-1].offline


def test_frame(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    _use(monkeypatch, frames_sec(), tmp_path)
    result = runner.invoke(cli.app, ["frame", "revenue", "2024", "-t", "AAPL", "-t", "WMT"])
    assert result.exit_code == 0, result.output
    lines = result.stdout.splitlines()
    assert lines[0] == "revenue CY2024 (USD): 3 companies reporting"
    assert lines[1].split()[0] == "WMT"
    assert lines[2].split()[0] == "AAPL"
    as_json = runner.invoke(cli.app, ["frame", "revenue", "2024", "--json", "--limit", "1"])
    assert len(json.loads(as_json.stdout)["rows"]) == 1
    missing = runner.invoke(cli.app, ["frame", "us-gaap:MadeUp", "2024"])
    assert missing.exit_code == 1


def test_filings_and_section(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    _use(monkeypatch, test_sections._sec(), tmp_path)
    listing = runner.invoke(cli.app, ["filings", "AAPL", "--form", "10-K"])
    assert listing.exit_code == 0, listing.output
    assert listing.stdout.splitlines()[0] == "Apple Inc. (AAPL, CIK 320193): 1 filings"
    assert "320193:0000320193-24-000123" in listing.stdout
    as_json = runner.invoke(cli.app, ["filings", "AAPL", "--json", "--limit", "2"])
    listed = json.loads(as_json.stdout)
    assert len(listed["filings"]) == 2
    assert listed["has_more"]
    more = runner.invoke(cli.app, ["filings", "AAPL", "--limit", "1"])
    assert "more match" in more.stdout.splitlines()[0]

    mda = runner.invoke(cli.app, ["section", "320193:0000320193-24-000123", "MD&A"])
    assert mda.exit_code == 0, mda.output
    assert mda.stdout.startswith("Apple Inc. 10-K 7: Management")
    assert "Total net sales increased 2%" in mda.stdout
    page = runner.invoke(cli.app, ["section", "320193:0000320193-24-000123", "8", "--json"])
    assert json.loads(page.stdout)["table_ids"] == ["T1"]


def test_merged_routes_helper() -> None:
    merged = _merged(fake_sec(), frames_sec())
    assert len(merged.routes) > len(fake_sec().routes)
