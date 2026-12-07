"""The orchestrator end to end, on recorded SEC data, with a scripted model instead of an LLM.

The fake model's turns are written here; everything else is real: the tools, the tie-out against
Apple's recorded XBRL facts, the repair round, abstention, rendering, traces and replay.
"""

from __future__ import annotations

import json
import shutil
from collections.abc import AsyncIterator, Callable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, cast

import pytest
from pydantic_ai.messages import (
    ModelMessage,
    ModelRequest,
    ModelResponse,
    ModelResponsePart,
    ToolCallPart,
    ToolReturnPart,
    UserPromptPart,
)
from pydantic_ai.models.function import AgentInfo, FunctionModel
from pydantic_ai.settings import ModelSettings

from tieout.agent.backends import Backend, build_backend
from tieout.agent.orchestrator import AskOptions, Orchestrator
from tieout.agent.render import render_text
from tieout.agent.schema import Answer
from tieout.config import Settings
from tieout.errors import ConfigError
from tieout.filings.sections import SectionReader
from tieout.retrieval.search import FilingSearcher
from tieout.sec.client import SecClient
from tieout.sec.edgar import EdgarApi
from tieout.verify.tieout import TieOutChecker

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "sec"
QUESTION = "What was Apple's revenue in fiscal 2024?"
PREGUNTA = (
    "\N{INVERTED QUESTION MARK}Cu\N{LATIN SMALL LETTER A WITH ACUTE}les fueron los ingresos "
    "de Apple en el ejercicio fiscal 2024?"
)
REV24: dict[str, Any] = {"entity": "AAPL", "concept": "revenue", "period": "FY2024"}
REV23: dict[str, Any] = {"entity": "AAPL", "concept": "revenue", "period": "FY2023"}

pytestmark = pytest.mark.anyio

Step = Sequence[ModelResponsePart] | Callable[[list[ModelMessage]], list[ModelResponsePart]]


def call(tool: str, **args: Any) -> ToolCallPart:
    return ToolCallPart(tool, args)


def submit(answer: str, *figures: dict[str, Any], abstain: bool = False) -> ToolCallPart:
    return ToolCallPart(
        "submit_answer", {"answer": answer, "figures": list(figures), "abstain": abstain}
    )


def figure(fig_id: str, text: str, *, key: bool = True, **source: Any) -> dict[str, Any]:
    return {"id": fig_id, "text": text, "key": key, **source}


def read_events(trace_path: str | None) -> list[dict[str, Any]]:
    assert trace_path is not None
    return [json.loads(line) for line in Path(trace_path).read_text().splitlines()]


def prompts(messages: list[ModelMessage]) -> list[str]:
    """What the user side said, in order: the question and any repair report."""
    return [
        str(p.content)
        for m in messages
        if isinstance(m, ModelRequest)
        for p in m.parts
        if isinstance(p, UserPromptPart)
    ]


@dataclass
class Script:
    """A fake model: turn n answers with steps[n]. Records the messages it was sent."""

    steps: list[Step]
    seen: list[list[ModelMessage]]

    def model(self) -> FunctionModel:
        def respond(messages: list[ModelMessage], _: AgentInfo) -> ModelResponse:
            self.seen.append(list(messages))
            turn = sum(isinstance(m, ModelResponse) for m in messages)
            step = self.steps[min(turn, len(self.steps) - 1)]
            return ModelResponse(parts=step(messages) if callable(step) else list(step))

        return FunctionModel(respond, model_name="scripted")


@dataclass
class Rig:
    api: EdgarApi
    reader: SectionReader
    trace_dir: Path

    def orchestrator(self, model: FunctionModel, **options: Any) -> Orchestrator:
        backend = Backend("test:scripted", model, ModelSettings(), priced=False, free=True)
        return Orchestrator(
            backend,
            api=self.api,
            reader=self.reader,
            searcher=FilingSearcher(self.reader, mode="bm25"),
            checker=TieOutChecker(self.api, self.reader),
            options=AskOptions(trace_dir=self.trace_dir, **options),
        )

    async def ask(self, question: str, *steps: Step, **options: Any) -> tuple[Answer, Script]:
        script = Script(list(steps), [])
        answer = await self.orchestrator(script.model(), **options).ask(question)
        return answer, script


@pytest.fixture
async def rig(tmp_path: Path) -> AsyncIterator[Rig]:
    settings = Settings(
        _env_file=None, sec_user_agent="tieout-tests", cache_dir=FIXTURES, offline=True
    )
    async with SecClient(settings) as client:
        api = EdgarApi(client)
        yield Rig(api, SectionReader(api), tmp_path / "traces")


LOOKUP = [call("get_xbrl_fact", ticker="AAPL", concept="revenue", period="FY2024")]
RIGHT = submit("Apple's revenue in fiscal 2024 was {f1}.", figure("f1", "$391.0 billion", **REV24))
WRONG = submit("Apple's revenue in fiscal 2024 was {f1}.", figure("f1", "$395.0 billion", **REV24))


async def test_a_backed_answer_is_rendered_with_its_source(rig: Rig) -> None:
    answer, script = await rig.ask(QUESTION, LOOKUP, [RIGHT])
    assert not answer.repaired
    assert not answer.abstained
    assert answer.text == "Apple's revenue in fiscal 2024 was $391.0 billion [1]."
    [check] = answer.figures
    assert (check.status, check.reason) == ("verified_xbrl", "match")
    assert check.citation is not None
    assert check.citation.url is not None
    assert check.citation.url.startswith("https://www.sec.gov/Archives/edgar/data/320193/")
    assert "verified in XBRL" in render_text(answer)
    assert prompts(script.seen[0]) == [f"Question: {QUESTION}\n\nAnswer in English."]


async def test_the_verifier_catches_a_wrong_figure_and_the_repair_fixes_it(rig: Rig) -> None:
    answer, script = await rig.ask(QUESTION, LOOKUP, [WRONG], [RIGHT])
    assert answer.repaired
    assert not answer.abstained
    assert answer.figures[0].status == "verified_xbrl"
    assert "$391.0 billion [1]" in answer.text
    report = prompts(script.seen[-1])[-1]
    assert "{f1} = $395.0 billion: unverifiable (contradicted)" in report
    assert "391,035,000,000" in report  # the evidence goes back to the model


async def test_a_wrong_figure_that_stays_wrong_makes_it_abstain(rig: Rig) -> None:
    answer, _ = await rig.ask(QUESTION, LOOKUP, [WRONG], [WRONG])
    assert answer.repaired
    assert answer.abstained
    assert answer.abstain_reason is not None
    assert "contradicted" in answer.abstain_reason
    assert answer.text.startswith("I can't answer this with figures backed by the filings.")
    assert "395" not in answer.text.split(".")[0]  # the wrong figure is not presented as fact


async def test_digits_written_outside_placeholders_are_flagged(rig: Rig) -> None:
    raw = submit("Apple's revenue in fiscal 2024 was $391.0 billion.")
    answer, script = await rig.ask(QUESTION, LOOKUP, [raw], [raw])
    assert answer.undeclared == ["$391.0 billion"]
    assert "'$391.0 billion' is written into the answer as digits" in prompts(script.seen[-1])[-1]
    assert answer.abstained  # nothing declared, so nothing that answers it is backed


async def test_an_unbacked_side_figure_is_marked_but_the_answer_stands(rig: Rig) -> None:
    draft = submit(
        "Apple's revenue in fiscal 2024 was {f1}, with {f2} from services.",
        figure("f1", "$391.0 billion", **REV24),
        figure("f2", "$96.2 billion", key=False),  # no source given
    )
    answer, _ = await rig.ask(QUESTION, LOOKUP, [draft], [draft])
    assert not answer.abstained
    assert answer.text == (
        "Apple's revenue in fiscal 2024 was $391.0 billion [1], with $96.2 billion "
        "[2, unverifiable] from services."
    )
    assert [c.status for c in answer.figures] == ["verified_xbrl", "unverifiable"]


async def test_a_computed_figure_is_recomputed_from_reported_inputs(rig: Rig) -> None:
    growth = figure(
        "f1",
        "2.0%",
        derivation={
            "expression": "pct_change(rev23, rev24)",
            "inputs": [
                {"name": "rev23", "text": "$383,285 million", **REV23},
                {"name": "rev24", "text": "$391,035 million", **REV24},
            ],
        },
    )
    answer, _ = await rig.ask(
        "How much did Apple's revenue grow in fiscal 2024?",
        LOOKUP,
        [submit("Apple's revenue grew {f1} in fiscal 2024.", growth)],
    )
    [check] = answer.figures
    assert check.status == "verified_xbrl"
    assert check.citation is not None
    assert check.citation.kind == "calculation"
    assert set(check.inputs) == {"rev23", "rev24"}


async def test_a_spanish_question_gets_a_spanish_answer(rig: Rig) -> None:
    respuesta = submit(
        "Los ingresos de Apple en el ejercicio fiscal 2024 fueron {f1}.",
        figure("f1", "$391,035 million", **REV24),  # declared in English number format
    )
    answer, script = await rig.ask(PREGUNTA, LOOKUP, [respuesta])
    assert answer.lang == "es"
    assert prompts(script.seen[0])[0].endswith("Answer in Spanish.")
    assert not answer.repaired
    assert answer.figures[0].status == "verified_xbrl"
    assert answer.text == (
        "Los ingresos de Apple en el ejercicio fiscal 2024 fueron 391.035 millones de "
        "d\N{LATIN SMALL LETTER O WITH ACUTE}lares [1]."
    )
    assert (
        "[1] 391.035 millones de d\N{LATIN SMALL LETTER O WITH ACUTE}lares: verificado en XBRL"
        in (render_text(answer))
    )


async def test_a_figure_written_in_spanish_format_is_sent_back_with_the_rule(rig: Rig) -> None:
    ambiguous = submit(  # read as declared, in English format: 391.035 million
        "Los ingresos de Apple en el ejercicio fiscal 2024 fueron {f1}.",
        figure("f1", "391.035 millones de d\N{LATIN SMALL LETTER O WITH ACUTE}lares", **REV24),
    )
    answer, script = await rig.ask(PREGUNTA, LOOKUP, [ambiguous], [ambiguous])
    report = prompts(script.seen[-1])[-1]
    assert "(scale_mismatch)" in report
    assert "Hint: Write figure texts in English number format" in report
    assert answer.abstained


async def test_spanish_words_with_english_separators_are_read_and_rewritten(rig: Rig) -> None:
    mixed = submit(
        "Los ingresos de Apple en el ejercicio fiscal 2024 fueron {f1}.",
        figure("f1", "391,035 millones de d\N{LATIN SMALL LETTER O WITH ACUTE}lares", **REV24),
    )
    answer, _ = await rig.ask(PREGUNTA, LOOKUP, [mixed])
    assert answer.figures[0].status == "verified_xbrl"
    assert "fueron 391.035 millones de d\N{LATIN SMALL LETTER O WITH ACUTE}lares [1]" in answer.text


async def test_an_english_reply_to_a_spanish_question_is_sent_back(rig: Rig) -> None:
    in_english = submit(
        "Apple's revenue in fiscal 2024 was {f1}.", figure("f1", "$391,035 million", **REV24)
    )
    _, script = await rig.ask(PREGUNTA, LOOKUP, [in_english], [in_english])
    assert "The answer is not in Spanish" in prompts(script.seen[-1])[-1]


async def test_without_the_verifier_the_draft_goes_out_unchecked(rig: Rig) -> None:
    answer, script = await rig.ask(QUESTION, LOOKUP, [WRONG], verify=False)
    assert not answer.repaired
    assert not answer.abstained
    assert answer.text == "Apple's revenue in fiscal 2024 was $395.0 billion [1]."
    assert answer.figures[0].status is None
    assert len(script.seen) == 2  # no repair round


async def test_without_the_calculator_the_model_has_no_calculate_tool(rig: Rig) -> None:
    tools: list[set[str]] = []

    def respond(_: list[ModelMessage], info: AgentInfo) -> ModelResponse:
        tools.append({t.name for t in info.function_tools})
        return ModelResponse(parts=[RIGHT])

    await rig.orchestrator(FunctionModel(respond), calc=False).ask(QUESTION)
    await rig.orchestrator(FunctionModel(respond)).ask(QUESTION)
    assert "calculate" not in tools[0]
    assert "calculate" in tools[1]
    assert {"search_filings", "search_filing", "get_section", "get_xbrl_fact"} <= tools[1]
    assert "tie_out" not in tools[1]  # checking is the orchestrator's job, not the model's


async def test_a_tool_error_goes_back_to_the_model_with_hints(rig: Rig) -> None:
    def after_error(messages: list[ModelMessage]) -> list[ModelResponsePart]:
        returned = [
            p for m in messages if isinstance(m, ModelRequest) for p in m.parts if p.part_kind
        ]
        assert any("FY2024" in str(getattr(p, "content", "")) for p in returned)
        return [RIGHT]

    bad_period = [call("get_xbrl_fact", ticker="AAPL", concept="revenue", period="last year")]
    answer, _ = await rig.ask(QUESTION, bad_period, after_error)
    assert not answer.abstained
    events = read_events(answer.trace_path)
    [tool] = [e for e in events if e["kind"] == "tool"]
    assert tool["error"] is not None


async def test_the_request_limit_stops_a_run_that_never_answers(rig: Rig) -> None:
    answer, _ = await rig.ask(QUESTION, LOOKUP, max_requests=3)
    assert answer.error is not None
    assert "UsageLimitExceeded" in answer.error
    assert answer.text == "No answer: the run stopped before finishing."
    assert answer.cost.requests == 3
    assert answer.cost.tool_calls == 3  # one per response, counted from the messages kept
    assert answer.trace_path is not None


async def test_a_submission_that_never_validates_stops_the_run(rig: Rig) -> None:
    # A derivation's inputs as a mapping without names inside a list: what a small local model
    # sent three times before the inputs became a named list.
    bad = call(
        "submit_answer",
        answer="Revenue grew {f1}.",
        figures=[
            {
                "id": "f1",
                "text": "6.4%",
                "derivation": {"expression": "pct_change(a, b)", "inputs": [{"text": "$1"}]},
            }
        ],
    )
    answer, _ = await rig.ask(QUESTION, LOOKUP, [bad])
    assert answer.error is not None
    assert "Exceeded maximum output retries" in answer.error
    assert (answer.cost.requests, answer.cost.tool_calls) == (4, 1)


async def test_the_trace_records_every_step_and_replays(rig: Rig, tmp_path: Path) -> None:
    answer, _ = await rig.ask(QUESTION, LOOKUP, [WRONG], [RIGHT])
    events = read_events(answer.trace_path)
    kinds = [e["kind"] for e in events]
    assert kinds == ["model", "tool", "model", "verify", "repair", "model", "verify", "answer"]
    assert all(e["input_tokens"] > 0 for e in events if e["kind"] == "model")

    assert answer.trace_path is not None
    saved = Path(answer.trace_path.removesuffix(".jsonl") + ".messages.json")
    settings = Settings(_env_file=None, cache_dir=tmp_path)
    replay = build_backend(f"replay:{saved}", settings)
    again = await Orchestrator(
        replay,
        api=rig.api,
        reader=rig.reader,
        searcher=FilingSearcher(rig.reader, mode="bm25"),
        checker=TieOutChecker(rig.api, rig.reader),
    ).ask(QUESTION)
    assert again.text == answer.text
    assert again.repaired
    assert again.cost.usd == 0


async def test_a_folder_of_saved_runs_replays_each_question_it_holds(
    rig: Rig, tmp_path: Path
) -> None:
    """`replay:<folder>` finds a question's saved run by its prompt, repair round included,
    and refuses a question it has no run for (how the CI eval smoke replays a whole run)."""
    answer, _ = await rig.ask(QUESTION, LOOKUP, [WRONG], [RIGHT])
    assert answer.trace_path is not None
    folder = tmp_path / "runs"
    folder.mkdir()
    saved = Path(answer.trace_path.removesuffix(".jsonl") + ".messages.json")
    shutil.copyfile(saved, folder / "q1.messages.json")
    replay = build_backend(f"replay:{folder}", Settings(_env_file=None, cache_dir=tmp_path))
    orchestrator = Orchestrator(
        replay,
        api=rig.api,
        reader=rig.reader,
        searcher=FilingSearcher(rig.reader, mode="bm25"),
        checker=TieOutChecker(rig.api, rig.reader),
    )
    again = await orchestrator.ask(QUESTION)
    assert (again.text, again.repaired) == (answer.text, True)
    with pytest.raises(ConfigError, match="no saved run"):
        await orchestrator.ask("What was Apple's net income in fiscal 2024?")


async def test_messages_sent_to_the_model_carry_the_tool_results(rig: Rig) -> None:
    _, script = await rig.ask(QUESTION, LOOKUP, [RIGHT])
    returns = [
        p
        for m in script.seen[1]
        if isinstance(m, ModelRequest)
        for p in m.parts
        if isinstance(p, ToolReturnPart)
    ]
    [fact] = returns
    assert isinstance(fact.content, dict)
    content = cast(dict[str, Any], fact.content)
    assert content["value"] == "391035000000"
    assert "source_url" in content
    assert all(v is not None for v in content.values())  # nulls are dropped to save tokens


async def test_every_tool_runs_on_recorded_data(rig: Rig) -> None:
    def with_the_filing(messages: list[ModelMessage]) -> list[ModelResponsePart]:
        [found] = [
            p
            for m in messages
            if isinstance(m, ModelRequest)
            for p in m.parts
            if isinstance(p, ToolReturnPart) and p.tool_name == "search_filings"
        ]
        filing_id = cast(dict[str, Any], found.content)["filings"][0]["filing_id"]
        return [
            call("get_section", filing_id=filing_id, item="Item 7"),
            call("search_filing", filing_id=filing_id, query="net sales by segment", k=3),
            call("get_frame", concept="revenue", period="CY2024", tickers=["AAPL", "MSFT"]),
            call(
                "calculate", expression="pct_change(a, b)", variables={"a": "383285", "b": "391035"}
            ),
        ]

    answer, script = await rig.ask(
        QUESTION,
        [call("search_filings", ticker="AAPL", form="10-K", year=2026)],
        with_the_filing,
        [RIGHT],
    )
    assert not answer.abstained
    tools = [e for e in read_events(answer.trace_path) if e["kind"] == "tool"]
    assert [t["name"] for t in tools] == [
        "search_filings",
        "get_section",
        "search_filing",
        "get_frame",
        "calculate",
    ]
    assert all(t["error"] is None for t in tools)
    returns = {
        p.tool_name: cast(dict[str, Any], p.content)
        for m in script.seen[-1]
        if isinstance(m, ModelRequest)
        for p in m.parts
        if isinstance(p, ToolReturnPart)
    }
    assert returns["search_filing"]["mode"] == "bm25"
    assert returns["calculate"]["value"].startswith("2.02199")
    assert returns["get_section"]["title"].startswith("Management")
