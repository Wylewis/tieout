"""A run's metrics, with 95% intervals from a bootstrap over companies.

    accuracy              items graded correct, over all items (an unanswerable item is
                          correct when the agent declines it)
    answerable accuracy   right answers over the questions that have one
    within 1%             answers within 1% of the gold, over the questions that have one
    correct abstention    declined, over the questions that have no answer
    false abstention      declined, over the questions that have one
    fabricated figures    figures no reported value backs (TieOut-XBRL's oracle), over the
                          figures it could read
    answers fabricating   answers with at least one such figure, over the answers given
    citation precision    declared figures their own citation backs (tie-out), over the
                          declared figures of the answers given
    errors                runs that stopped (budget, model or tool failure), over all items

Cost and latency are per item. Reports name items by id only: FinanceBench's text is not
reproduced (CC BY-NC).
"""

from __future__ import annotations

import statistics
from collections import Counter
from collections.abc import Callable, Sequence
from decimal import Decimal
from pathlib import Path

from pydantic import BaseModel

from tieout.evals.harness import ItemResult, RunConfig
from tieout.evals.stats import Estimate, cluster_bootstrap, paired_difference

ANSWERED = ("right", "wrong", "answered_unanswerable")


class Metric(BaseModel):
    value: float
    low: float
    high: float
    n: int  # the denominator: items, or figures
    clusters: int

    @classmethod
    def of(cls, e: Estimate) -> Metric:
        return cls(value=e.value, low=e.low, high=e.high, n=e.n, clusters=e.clusters)

    def pct(self, places: int = 1) -> str:
        return (
            f"{self.value * 100:.{places}f}% "
            f"[{self.low * 100:.{places}f}, {self.high * 100:.{places}f}]"
        )

    def points(self, places: int = 1) -> str:
        """A difference in percentage points."""
        return (
            f"{self.value * 100:+.{places}f} pp "
            f"[{self.low * 100:+.{places}f}, {self.high * 100:+.{places}f}]"
        )


def _estimate(
    rows: Sequence[ItemResult],
    numerator: Callable[[ItemResult], float],
    denominator: Callable[[ItemResult], float] | None = None,
) -> Metric | None:
    if not rows:
        return None
    den = [denominator(r) for r in rows] if denominator else None
    if den is not None and sum(den) == 0:
        return None
    return Metric.of(
        cluster_bootstrap([numerator(r) for r in rows], [r.cluster for r in rows], den)
    )


def shows_unbacked(r: ItemResult) -> bool:
    """The reader sees at least one number tie-out does not trace to a source: a declared figure
    that is unverifiable, or digits typed into the prose. Says nothing about it being false."""
    if r.grade.outcome not in ANSWERED or r.answer.abstained:
        return False
    return r.grade.undeclared > 0 or any(
        s not in ("verified_xbrl", "found_in_text") for s in r.statuses or []
    )


class Usage(BaseModel):
    items: int
    usd_total: Decimal | None  # None: some model has no known price
    usd_per_item: Decimal | None
    requests: float
    tool_calls: float
    input_tokens: float  # per item, cache reads and writes included
    cache_read_tokens: float
    cache_write_tokens: float
    output_tokens: float
    seconds_mean: float
    seconds_p50: float
    seconds_p90: float


def usage(rows: Sequence[ItemResult]) -> Usage | None:
    if not rows:
        return None
    costs = [r.usd for r in rows]
    known = [c for c in costs if c is not None]
    total = sum(known, Decimal(0)) if len(known) == len(costs) else None
    seconds = sorted(r.answer.seconds for r in rows)

    def mean(get: Callable[[ItemResult], float]) -> float:
        return round(statistics.fmean(get(r) for r in rows), 1)

    def quantile(q: float) -> float:
        return round(seconds[min(len(seconds) - 1, int(q * len(seconds)))], 1)

    return Usage(
        items=len(rows),
        usd_total=total,
        usd_per_item=None if total is None else round(total / len(rows), 5),
        requests=mean(lambda r: r.answer.cost.requests),
        tool_calls=mean(lambda r: r.answer.cost.tool_calls),
        input_tokens=mean(lambda r: r.answer.cost.input_tokens),
        cache_read_tokens=mean(lambda r: r.answer.cost.cache_read_tokens),
        cache_write_tokens=mean(lambda r: r.answer.cost.cache_write_tokens),
        output_tokens=mean(lambda r: r.answer.cost.output_tokens),
        seconds_mean=round(statistics.fmean(seconds), 1),
        seconds_p50=quantile(0.5),
        seconds_p90=quantile(0.9),
    )


class Summary(BaseModel):
    run_id: str
    dataset: str
    split: str
    model: str
    verify: bool
    calc: bool
    final: bool
    planned: int  # items in the run's configuration
    graded: int  # items with a result
    outcomes: dict[str, int]
    graded_by: dict[str, int]
    accuracy: Metric | None
    answerable_accuracy: Metric | None
    within_1pct: Metric | None
    correct_abstention: Metric | None
    false_abstention: Metric | None
    fabricated_figures: Metric | None
    answers_fabricating: Metric | None
    citation_precision: Metric | None
    answers_unbacked: Metric | None = None  # over every item: declining shows no number
    errors: Metric | None
    by_lang: dict[str, Metric]
    by_kind: dict[str, Metric]
    usage: Usage | None


def summarize(config: RunConfig, results: dict[str, ItemResult]) -> Summary:
    rows = [results[i] for i in config.item_ids if i in results]
    answerable = [r for r in rows if r.answerable]
    unanswerable = [r for r in rows if not r.answerable]
    answered = [r for r in rows if r.grade.outcome in ANSWERED]
    oracle = [r for r in rows if r.grade.fabricated is not None and r.grade.outcome != "error"]
    cited = [r for r in answered if r.grade.backed is not None]

    def correct(r: ItemResult) -> float:
        return float(r.grade.correct)

    def by(key: Callable[[ItemResult], str]) -> dict[str, Metric]:
        groups: dict[str, list[ItemResult]] = {}
        for r in rows:
            groups.setdefault(key(r), []).append(r)
        out = {k: _estimate(v, correct) for k, v in sorted(groups.items())}
        return {k: m for k, m in out.items() if m is not None}

    return Summary(
        run_id=config.run_id,
        dataset=config.dataset,
        split=config.split,
        model=config.model,
        verify=config.verify,
        calc=config.calc,
        final=config.final,
        planned=len(config.item_ids),
        graded=len(rows),
        outcomes=dict(Counter(r.grade.outcome for r in rows).most_common()),
        graded_by=dict(Counter(r.grade.graded_by for r in rows).most_common()),
        accuracy=_estimate(rows, correct),
        answerable_accuracy=_estimate(answerable, correct),
        within_1pct=_estimate(answerable, lambda r: float(r.grade.close)),
        correct_abstention=_estimate(unanswerable, lambda r: float(r.grade.outcome == "abstained")),
        false_abstention=_estimate(
            answerable, lambda r: float(r.grade.outcome == "false_abstention")
        ),
        fabricated_figures=_estimate(
            oracle, lambda r: float(r.grade.fabricated or 0), lambda r: float(r.grade.readable)
        ),
        answers_fabricating=_estimate(
            [r for r in answered if r.grade.fabricated is not None],
            lambda r: float((r.grade.fabricated or 0) > 0),
        ),
        citation_precision=_estimate(
            cited, lambda r: float(r.grade.backed or 0), lambda r: float(r.grade.figures)
        ),
        answers_unbacked=_estimate(rows, lambda r: float(shows_unbacked(r))),
        errors=_estimate(rows, lambda r: float(r.grade.outcome == "error")),
        by_lang=by(lambda r: r.lang),
        by_kind=by(lambda r: r.kind),
        usage=usage(rows),
    )


class Comparison(BaseModel):
    first: str
    second: str
    items: int  # items both runs graded
    accuracy: Metric | None  # second minus first
    false_abstention: Metric | None
    answers_fabricating: Metric | None
    answers_unbacked: Metric | None = None
    by_lang: dict[str, Metric]


def compare(
    first: dict[str, ItemResult], second: dict[str, ItemResult], names: tuple[str, str]
) -> Comparison:
    """Paired differences (second - first) over the items both runs graded."""
    shared = [i for i in first if i in second]

    def paired(ids: Sequence[str], get: Callable[[ItemResult], float]) -> Metric | None:
        if not ids:
            return None
        return Metric.of(
            paired_difference(
                [get(first[i]) for i in ids],
                [get(second[i]) for i in ids],
                [first[i].cluster for i in ids],
            )
        )

    def fabricating(r: ItemResult) -> float:
        return float((r.grade.fabricated or 0) > 0 and r.grade.outcome in ANSWERED)

    langs = sorted({first[i].lang for i in shared})
    by_lang = {
        lang: paired([i for i in shared if first[i].lang == lang], lambda r: float(r.grade.correct))
        for lang in langs
    }
    oracle = [i for i in shared if first[i].grade.fabricated is not None]
    answerable = [i for i in shared if first[i].answerable]
    return Comparison(
        first=names[0],
        second=names[1],
        items=len(shared),
        accuracy=paired(shared, lambda r: float(r.grade.correct)),
        false_abstention=paired(answerable, lambda r: float(r.grade.outcome == "false_abstention")),
        answers_fabricating=paired(oracle, fabricating),
        answers_unbacked=paired(shared, lambda r: float(shows_unbacked(r))),
        by_lang={k: v for k, v in by_lang.items() if v is not None},
    )


# --------------------------------------------------------------------------------------------
# Markdown
# --------------------------------------------------------------------------------------------


def _cell(m: Metric | None) -> str:
    return "n/a" if m is None else f"{m.pct()} (n={m.n})"


def markdown(s: Summary) -> str:
    title = f"{s.dataset} {s.split}" + (" (final)" if s.final else "")
    config = f"`{s.model}`, verifier {'on' if s.verify else 'off'}, calculator " + (
        "on" if s.calc else "off"
    )
    lines = [
        f"## {title}: {s.run_id}",
        "",
        f"{config}. {s.graded} of {s.planned} items graded.",
        "Intervals: 95%, bootstrap over companies (10,000 resamples); at 0% or 100%, the rule "
        "of three over the items counted.",
        "",
        "| metric | value |",
        "|---|---|",
    ]
    rows = [
        ("accuracy", s.accuracy),
        ("answerable accuracy", s.answerable_accuracy),
        ("within 1%", s.within_1pct),
        ("correct abstention", s.correct_abstention),
        ("false abstention", s.false_abstention),
        ("fabricated figures", s.fabricated_figures),
        ("answers with a fabricated figure", s.answers_fabricating),
        ("citation precision", s.citation_precision),
        ("answers with a number not traced to a source", s.answers_unbacked),
        ("errors", s.errors),
    ]
    lines += [f"| {name} | {_cell(m)} |" for name, m in rows]
    lines += ["", "Outcomes: " + ", ".join(f"{k} {v}" for k, v in s.outcomes.items())]
    lines += ["Graded by: " + ", ".join(f"{k} {v}" for k, v in s.graded_by.items())]
    for label, groups in (("language", s.by_lang), ("kind", s.by_kind)):
        lines += ["", f"| accuracy by {label} | value |", "|---|---|"]
        lines += [f"| {k} | {_cell(m)} |" for k, m in groups.items()]
    u = s.usage
    if u is not None:
        usd = "unpriced" if u.usd_total is None else f"${u.usd_total:.4f} (${u.usd_per_item}/item)"
        lines += [
            "",
            f"Cost: {usd}. Per item: {u.requests} requests, {u.tool_calls} tool calls, "
            f"{u.input_tokens:,.0f} input tokens ({u.cache_read_tokens:,.0f} read from the "
            f"cache, {u.cache_write_tokens:,.0f} written to it), {u.output_tokens:,.0f} output "
            "tokens. "
            f"Latency: mean {u.seconds_mean} s, p50 {u.seconds_p50} s, p90 {u.seconds_p90} s.",
        ]
    return "\n".join(lines) + "\n"


def comparison_markdown(c: Comparison) -> str:
    def cell(m: Metric | None) -> str:
        return "n/a" if m is None else m.points()

    lines = [
        f"### {c.second} minus {c.first} ({c.items} shared items, paired)",
        "",
        "| difference | value |",
        "|---|---|",
        f"| accuracy | {cell(c.accuracy)} |",
        f"| false abstention | {cell(c.false_abstention)} |",
        f"| answers with a fabricated figure | {cell(c.answers_fabricating)} |",
        f"| answers with a number not traced to a source | {cell(c.answers_unbacked)} |",
    ]
    lines += [f"| accuracy, {k} | {cell(m)} |" for k, m in c.by_lang.items()]
    return "\n".join(lines) + "\n"


def write_report(run_dir: Path, summary: Summary) -> str:
    """metrics.json and report.md in the run's directory; returns the markdown."""
    text = markdown(summary)
    (run_dir / "metrics.json").write_text(summary.model_dump_json(indent=1), encoding="utf-8")
    (run_dir / "report.md").write_text(text, encoding="utf-8")
    return text
