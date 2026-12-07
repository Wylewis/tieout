"""`tieout ask` from the command line, replaying a saved run on recorded SEC data."""

from __future__ import annotations

from pathlib import Path

import pytest
from pydantic_ai.messages import (
    ModelMessage,
    ModelMessagesTypeAdapter,
    ModelResponse,
    ToolCallPart,
)
from typer.testing import CliRunner

from tieout import cli
from tieout.config import Settings

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "sec"
REV24 = {"entity": "AAPL", "concept": "revenue", "period": "FY2024"}


def saved_run(path: Path, figure_text: str) -> Path:
    responses: list[ModelMessage] = [
        ModelResponse(
            parts=[
                ToolCallPart(
                    "get_xbrl_fact", {"ticker": "AAPL", "concept": "revenue", "period": "FY2024"}
                )
            ]
        ),
        ModelResponse(
            parts=[
                ToolCallPart(
                    "submit_answer",
                    {
                        "answer": "Apple's revenue in fiscal 2024 was {f1}.",
                        "figures": [{"id": "f1", "text": figure_text, "key": True, **REV24}],
                    },
                )
            ]
        ),
    ]
    path.write_bytes(ModelMessagesTypeAdapter.dump_json(responses))
    return path


@pytest.fixture
def offline(monkeypatch: pytest.MonkeyPatch) -> None:
    settings = Settings(
        _env_file=None,
        sec_user_agent="tieout-tests",
        cache_dir=FIXTURES,
        offline=True,
        retrieval_mode="bm25",
    )
    monkeypatch.setattr(cli, "get_settings", lambda: settings)
    monkeypatch.setattr(cli, "_options", cli._Options())


@pytest.mark.usefixtures("offline")
def test_ask_prints_the_answer_its_sources_and_cost(tmp_path: Path) -> None:
    saved = saved_run(tmp_path / "run.messages.json", "$391.0 billion")
    args = ["ask", "What was Apple's revenue in fiscal 2024?", "--model", f"replay:{saved}"]
    result = CliRunner().invoke(cli.app, [*args, "--no-trace"])
    assert result.exit_code == 0, result.output
    lines = result.stdout.splitlines()
    assert lines[0] == "Apple's revenue in fiscal 2024 was $391.0 billion [1]."
    assert lines[3].startswith("[1] $391.0 billion: verified in XBRL. us-gaap:")
    assert f"replay:{saved}: 2 requests, 1 tool calls" in result.stdout
    assert "$0.0000" in result.stdout


@pytest.mark.usefixtures("offline")
def test_ask_without_the_verifier_and_as_json(tmp_path: Path) -> None:
    saved = saved_run(tmp_path / "run.messages.json", "$395.0 billion")
    args = ["ask", "Apple revenue FY2024", "--model", f"replay:{saved}", "--no-trace"]
    result = CliRunner().invoke(cli.app, [*args, "--no-verify", "--json"])
    assert result.exit_code == 0, result.output
    assert '"status": null' in result.stdout
    assert "$395.0 billion [1]" in result.stdout


@pytest.mark.usefixtures("offline")
def test_ask_with_an_unknown_provider_exits_1() -> None:
    result = CliRunner().invoke(cli.app, ["ask", "q", "--model", "nope:model", "--no-trace"])
    assert result.exit_code == 1
    assert "unknown model provider 'nope'" in result.output
