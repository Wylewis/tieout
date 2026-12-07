"""`tieout eval`: the held-out gate from the command line, and reports of saved runs."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from typer.testing import CliRunner

from tests.unit.test_report import ROWS, config
from tieout import cli
from tieout.config import Settings
from tieout.evals.harness import open_run, runs_dir

runner = CliRunner()


@pytest.fixture
def cache(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Path:
    settings = Settings(_env_file=None, sec_user_agent="tieout-tests", cache_dir=tmp_path)
    monkeypatch.setattr(cli, "get_settings", lambda: settings)
    monkeypatch.setattr(cli, "_options", cli._Options())
    return tmp_path


def save_run(cache: Path, run_id: str, correct: bool | None = None, data: str = "hash") -> None:
    rows = ROWS
    if correct is not None:
        rows = [
            r.model_copy(update={"grade": r.grade.model_copy(update={"correct": correct})})
            for r in ROWS
        ]
    run_config = config([r.id for r in rows], run_id).model_copy(update={"data": data})
    run_dir, _ = open_run(run_config, runs_dir(cache))
    (run_dir / "results.jsonl").write_text("".join(r.model_dump_json() + "\n" for r in rows))


@pytest.mark.usefixtures("cache")
def test_the_test_split_is_refused_without_final() -> None:
    result = runner.invoke(cli.app, ["eval", "run", "--split", "test"])
    assert result.exit_code == 1
    assert "held out" in result.output


@pytest.mark.usefixtures("cache")
def test_an_unknown_dataset_is_refused() -> None:
    result = runner.invoke(cli.app, ["eval", "run", "--dataset", "squad"])
    assert result.exit_code == 2
    assert "tieout-xbrl, financebench" in result.output


def test_a_saved_run_is_reported_and_compared(cache: Path) -> None:
    save_run(cache, "run-a")
    save_run(cache, "run-b", correct=True)
    result = runner.invoke(cli.app, ["eval", "report", "run-b", "--against", "run-a"])
    assert result.exit_code == 0, result.output
    assert "| accuracy | 100.0%" in result.stdout
    assert "### run-b minus run-a (7 shared items, paired)" in result.stdout
    metrics = json.loads((runs_dir(cache) / "run-b" / "metrics.json").read_text())
    assert metrics["graded"] == 7
    as_json = runner.invoke(cli.app, ["eval", "report", "run-a", "--json"])
    assert json.loads(as_json.stdout)["outcomes"]["right"] == 2


def test_runs_on_different_versions_of_a_set_are_not_paired(cache: Path) -> None:
    save_run(cache, "run-v1")
    save_run(cache, "run-v2", data="rebuilt")
    result = runner.invoke(cli.app, ["eval", "report", "run-v2", "--against", "run-v1"])
    assert result.exit_code == 1
    assert "different versions of the dataset" in result.output


@pytest.mark.usefixtures("cache")
def test_a_missing_run_is_a_clean_error() -> None:
    result = runner.invoke(cli.app, ["eval", "report", "nope"])
    assert result.exit_code == 1
    assert "no eval run" in result.output
