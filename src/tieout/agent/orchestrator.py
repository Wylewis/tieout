"""One question, end to end: draft, tie out, repair once, abstain or answer.

1. The model works with the tools and calls `submit_answer` with a draft: prose with placeholders
   and the figures declared apart, each with its source.
2. The verifier ties out every figure the prose uses, flags digits written outside placeholders
   and a reply in the wrong language. No model is involved in this step.
3. If anything is wrong, the model gets the report in the same conversation and one chance to
   fix, cite or drop each figure, or to abstain. The new draft is checked again.
4. If a figure that answers the question is still not backed, TieOut abstains.

`verify=False` skips steps 2 to 4 (the no-verifier ablation); `calc=False` takes the calculator
away from the model (the no-calculator ablation). Every run is bounded by a request limit and,
for priced models, a cost limit, and leaves a JSONL trace.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path

from pydantic_ai import Agent, capture_run_messages
from pydantic_ai.exceptions import AgentRunError
from pydantic_ai.messages import ModelMessage, ModelResponse, ToolCallPart
from pydantic_ai.output import ToolOutput
from pydantic_ai.usage import RunUsage, UsageLimits

from tieout.agent.backends import Backend
from tieout.agent.language import detect_language
from tieout.agent.prompts import instructions, question_message, repair_message
from tieout.agent.render import ABSTAIN, STOPPED, render_body
from tieout.agent.schema import Answer, DraftAnswer, RunCost
from tieout.agent.tools import AgentDeps, build_tools
from tieout.agent.trace import Tracer, response_usd
from tieout.agent.verifier import Report, abstain_reason, check_draft
from tieout.errors import TieOutError
from tieout.filings.sections import SectionReader
from tieout.retrieval.search import FilingSearcher
from tieout.sec.edgar import EdgarApi
from tieout.verify.quantity import Lang
from tieout.verify.tieout import TieOutChecker

SUBMIT_DESCRIPTION = (
    "Submit the final answer: prose with a placeholder for every figure, and each figure "
    "declared with its source. Call it once, when done."
)
MAX_REQUESTS = 25
SUBMIT_TOOL = "submit_answer"
MAX_INPUT_TOKENS_PER_REQUEST = 100_000  # above this, some models bill the whole prompt higher


@dataclass(frozen=True)
class AskOptions:
    verify: bool = True
    calc: bool = True
    max_requests: int = MAX_REQUESTS
    max_usd: Decimal | None = None  # enforced only for priced models
    trace_dir: Path | None = None  # None: no trace written


@dataclass
class _Draft:
    draft: DraftAnswer
    report: Report


class Orchestrator:
    """Answers questions with one backend over one set of SEC tools."""

    def __init__(
        self,
        backend: Backend,
        *,
        api: EdgarApi,
        reader: SectionReader,
        searcher: FilingSearcher,
        checker: TieOutChecker,
        options: AskOptions | None = None,
    ) -> None:
        self.backend = backend
        self.api, self.reader, self.searcher, self.checker = api, reader, searcher, checker
        self.options = options or AskOptions()
        self.agent: Agent[AgentDeps, DraftAnswer] = Agent(
            backend.model,
            output_type=ToolOutput(DraftAnswer, name=SUBMIT_TOOL, description=SUBMIT_DESCRIPTION),
            instructions=instructions(calc=self.options.calc),
            deps_type=AgentDeps,
            tools=build_tools(calc=self.options.calc),
            model_settings=backend.settings,
            retries=2,  # malformed submit_answer arguments: let the model correct them
        )

    def _limits(self) -> UsageLimits:
        opts = self.options
        return UsageLimits(
            request_limit=opts.max_requests,
            per_request_input_tokens_limit=MAX_INPUT_TOKENS_PER_REQUEST,
            cost_limit=opts.max_usd if self.backend.priced else None,
        )

    async def _verify(self, draft: DraftAnswer, lang: Lang, tracer: Tracer) -> Report:
        started = time.perf_counter()
        checker = self.checker if self.options.verify and not draft.abstain else None
        report = await check_draft(draft, lang, checker)
        tracer.add(
            "verify",
            seconds=round(time.perf_counter() - started, 3),
            checks=[
                {"id": c.id, "text": c.text, "key": c.key, "status": c.status, "reason": c.reason}
                for c in report.checks
            ],
            undeclared=[text for _, _, text in report.undeclared],
            missing=report.missing,
            wrong_language=report.wrong_language,
            problems=len(report.problems),
        )
        return report

    async def _run(
        self,
        prompt: str,
        deps: AgentDeps,
        history: list[ModelMessage] | None = None,
        usage: RunUsage | None = None,
    ) -> tuple[DraftAnswer | None, list[ModelMessage], RunUsage | None, str | None]:
        """One agent run: the draft, every message so far, usage, and the error if it failed."""
        with capture_run_messages() as captured:
            try:
                run = await self.agent.run(
                    prompt,
                    message_history=history,
                    deps=deps,
                    usage_limits=self._limits(),
                    usage=usage,  # a repair round counts on: the limits cover both rounds
                )
            except AgentRunError as err:
                error = f"{type(err).__name__}: {err}"
                deps.tracer.add("error", error=error)
                return None, list(captured) or list(history or []), usage, error
        return run.output, run.all_messages(), run.usage, None

    async def ask(self, question: str) -> Answer:
        started = time.perf_counter()
        lang = detect_language(question)
        tracer = Tracer()
        deps = AgentDeps(self.api, self.reader, self.searcher, tracer)
        answer = Answer(
            question=question, lang=lang, model=self.backend.spec, text="", abstained=False
        )
        final: _Draft | None = None
        draft, messages, usage, error = await self._run(question_message(question, lang), deps)
        try:
            if draft is not None:
                final = _Draft(draft, await self._verify(draft, lang, tracer))
                if final.report.problems:
                    tracer.add("repair", problems=final.report.problems)
                    answer.repaired = True
                    repaired, messages, usage, repair_error = await self._run(
                        repair_message(final.report.problems, lang), deps, messages, usage
                    )
                    # A failed repair round keeps the first draft and its report.
                    if repaired is not None:
                        final = _Draft(repaired, await self._verify(repaired, lang, tracer))
                    elif repair_error is not None:
                        tracer.add("repair_failed", error=repair_error)
        except TieOutError as err:  # SEC unreachable while checking: no verdict, no answer
            error, final = f"{type(err).__name__}: {err}", None
            tracer.add("error", error=error)

        tracer.models(messages)
        if final is not None:
            self._settle(answer, final, lang)
        else:
            answer.error = error
            answer.text = STOPPED[lang]
        answer.cost = self._cost(messages)
        answer.seconds = round(time.perf_counter() - started, 2)
        tracer.add(
            "answer",
            abstained=answer.abstained,
            error=answer.error,
            cost=answer.cost.model_dump(mode="json"),
        )
        if self.options.trace_dir is not None:
            answer.trace_path = str(tracer.write(self.options.trace_dir, question, messages))
        return answer

    def _settle(self, answer: Answer, final: _Draft, lang: Lang) -> None:
        draft, report = final.draft, final.report
        answer.draft = draft
        answer.figures = report.checks
        answer.undeclared = [text for _, _, text in report.undeclared]
        reason = draft.abstain_reason if draft.abstain else None
        if not draft.abstain and self.options.verify:
            reason = abstain_reason(report)
            answer.abstained = reason is not None
        else:
            answer.abstained = draft.abstain
        if answer.abstained:
            answer.abstain_reason = reason
            answer.text = f"{ABSTAIN[lang]} {reason or ''}".strip()
            return
        undeclared = report.undeclared if self.options.verify else []
        answer.text = render_body(draft, report.checks, undeclared, lang)

    def _cost(self, messages: list[ModelMessage]) -> RunCost:
        responses = [m for m in messages if isinstance(m, ModelResponse)]
        prices = [response_usd(r) for r in responses]
        usd: Decimal | None
        if self.backend.free:
            usd = Decimal(0)
        elif responses and all(p is not None for p in prices):
            usd = sum((p for p in prices if p is not None), Decimal(0))
        else:
            usd = None
        return RunCost(
            requests=len(responses),
            input_tokens=sum(r.usage.input_tokens for r in responses),
            cache_read_tokens=sum(r.usage.cache_read_tokens for r in responses),
            cache_write_tokens=sum(r.usage.cache_write_tokens for r in responses),
            output_tokens=sum(r.usage.output_tokens for r in responses),
            # Counted from the messages, which a failed run keeps too (its usage is lost).
            tool_calls=sum(
                isinstance(p, ToolCallPart) and p.tool_name != SUBMIT_TOOL
                for r in responses
                for p in r.parts
            ),
            usd=usd,
        )
