"""Record the demo's answers and turn them into the page's data.

    uv run python scripts/build_demo.py ask     # calls the model once per question not yet asked
    uv run python scripts/build_demo.py build   # writes web/public/answers.json; no model, no SEC

`ask` puts every question of web/questions.json to the agent, once, and keeps the whole answer in
the cache. `build` keeps what the page shows. Every question asked is on the page, whatever came
out of it. `web/review.json` holds what reading the answers against the filings turned up.
"""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Sequence
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any

import anyio
from pydantic import BaseModel

from tieout.agent.backends import build_backend
from tieout.agent.localize import localize
from tieout.agent.orchestrator import AskOptions, Orchestrator
from tieout.agent.schema import PLACEHOLDER_RE, Answer, FigureCheck
from tieout.agent.verifier import undeclared_figures
from tieout.config import get_settings
from tieout.filings.sections import SectionReader
from tieout.retrieval.search import FilingSearcher
from tieout.sec.client import SecClient
from tieout.sec.edgar import EdgarApi
from tieout.verify.tieout import TieOutChecker

QUESTIONS = Path("web/questions.json")
REVIEW = Path("web/review.json")
OUT = Path("web/public/answers.json")
MAX_USD = Decimal("0.50")  # for the whole recording


class DemoQuestion(BaseModel):
    id: str
    ticker: str
    company: str
    question: str


class Recorded(BaseModel):
    asked_at: datetime
    answer: Answer
    sent_back: list[str]  # what the verifier told the model, when it asked for a second draft


def read_questions() -> tuple[str, list[DemoQuestion]]:
    data = json.loads(QUESTIONS.read_text(encoding="utf-8"))
    return data["model"], [DemoQuestion.model_validate(q) for q in data["questions"]]


def recorded_path(question_id: str) -> Path:
    return get_settings().cache_dir / "demo" / f"{question_id}.json"


def sent_back(trace: str | None) -> list[str]:
    if trace is None:
        return []
    events = [json.loads(line) for line in Path(trace).read_text(encoding="utf-8").splitlines()]
    return [str(p) for e in events if e["kind"] == "repair" for p in e["problems"]]


async def ask_all(model: str, questions: Sequence[DemoQuestion]) -> None:
    settings = get_settings()
    spent = Decimal(0)
    async with SecClient(settings) as client:
        api = EdgarApi(client)
        reader = SectionReader(api)
        searcher = FilingSearcher(
            reader,
            mode=settings.retrieval_mode,
            embedder=settings.embedder,
            cache_dir=settings.cache_dir,
        )
        orchestrator = Orchestrator(
            build_backend(model, settings),
            api=api,
            reader=reader,
            searcher=searcher,
            checker=TieOutChecker(api, reader),
            options=AskOptions(
                max_usd=settings.max_usd_per_question,
                trace_dir=settings.cache_dir / "demo" / "traces",
            ),
        )
        for q in questions:
            path = recorded_path(q.id)
            if path.exists():
                continue
            if spent >= MAX_USD:
                sys.exit(f"stopped before {q.id}: ${spent} spent")
            answer = await orchestrator.ask(q.question)
            spent += answer.cost.usd or Decimal(0)
            record = Recorded(
                asked_at=datetime.now(UTC),
                answer=answer,
                sent_back=sent_back(answer.trace_path),
            )
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(record.model_dump_json(indent=1), encoding="utf-8")
            state = "error" if answer.error else "declined" if answer.abstained else "answered"
            print(f"{q.id:16} {state:9} {answer.seconds:6.1f} s  ${answer.cost.usd}", flush=True)
    print(f"spent ${spent}")


def figure_view(n: int, check: FigureCheck, answer: Answer) -> dict[str, Any]:
    draft = answer.draft
    declared = next((f for f in draft.figures if f.id == check.id), None) if draft else None
    derivation = declared.derivation if declared else None
    texts = {i.name: i.text for i in derivation.inputs} if derivation else {}
    cited = check.citation if check.status != "unverifiable" else None
    evidence = check.evidence[0] if check.evidence else None
    return {
        "n": n,
        "text": localize(check.text, answer.lang),
        "status": check.status,
        "message": check.message,
        "source": cited.label if cited else None,
        "url": cited.url if cited else None,
        "excerpt": evidence.excerpt
        if evidence and evidence.kind in {"filing_text", "filing_table"}
        else None,
        "expression": derivation.expression if derivation else None,
        "inputs": [
            {
                "name": name,
                "text": localize(texts[name], answer.lang) if name in texts else None,
                "source": source.label,
                "url": source.url,
            }
            for name, source in check.inputs.items()
        ],
    }


def body_view(answer: Answer) -> list[dict[str, Any]]:
    """The answer in pieces: plain text, figures by number, and digits nobody declared."""
    if answer.draft is None or answer.abstained or answer.error is not None:
        return [{"text": answer.text}]
    prose = answer.draft.answer
    number = {c.id: n for n, c in enumerate(answer.figures, 1)}
    spans: list[tuple[int, int, dict[str, Any]]] = [
        (m.start(), m.end(), {"figure": number.get(m.group(1))})
        for m in PLACEHOLDER_RE.finditer(prose)
    ]
    spans += [(start, end, {"undeclared": text}) for start, end, text in undeclared_figures(prose)]
    out: list[dict[str, Any]] = []
    at = 0
    for start, end, piece in sorted(spans, key=lambda s: s[0]):
        if start > at:
            out.append({"text": prose[at:start]})
        out.append(piece)
        at = end
    if at < len(prose):
        out.append({"text": prose[at:]})
    return out


def view(q: DemoQuestion, record: Recorded, review: dict[str, Any] | None) -> dict[str, Any]:
    a = record.answer
    return {
        "id": q.id,
        "ticker": q.ticker,
        "company": q.company,
        "question": q.question,
        "lang": a.lang,
        "outcome": "error" if a.error else "declined" if a.abstained else "answered",
        "body": body_view(a),
        "reason": a.abstain_reason if a.abstained else None,
        "figures": []
        if a.abstained
        else [figure_view(n, c, a) for n, c in enumerate(a.figures, 1)],
        "sent_back": record.sent_back,
        "seconds": round(a.seconds, 1),
        "usd": str(a.cost.usd) if a.cost.usd is not None else None,
        "tool_calls": a.cost.tool_calls,
        "review": review,
    }


def build(model: str, questions: Sequence[DemoQuestion]) -> None:
    missing = [q.id for q in questions if not recorded_path(q.id).exists()]
    if missing:
        sys.exit(f"not asked yet: {', '.join(missing)}")
    reviews = json.loads(REVIEW.read_text(encoding="utf-8")) if REVIEW.exists() else {}
    records = {
        q.id: Recorded.model_validate_json(recorded_path(q.id).read_text(encoding="utf-8"))
        for q in questions
    }
    data = {
        "model": model,
        "recorded": max(r.asked_at for r in records.values()).date().isoformat(),
        "answers": [view(q, records[q.id], reviews.get(q.id)) for q in questions],
    }
    OUT.write_text(json.dumps(data, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    print(f"wrote {OUT}: {len(questions)} answers, {OUT.stat().st_size:,} bytes")


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("step", choices=("ask", "build"))
    args = parser.parse_args()
    model, questions = read_questions()
    if args.step == "ask":
        anyio.run(ask_all, model, questions)
    else:
        build(model, questions)


if __name__ == "__main__":
    main()
