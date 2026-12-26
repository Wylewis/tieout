"""The ablation matrix: runs of one split side by side, their paired differences, and the
runs no other run beats on both accuracy and cost (the Pareto frontier).

Every run must have read the same items (same dataset, split and data hash): differences are
then paired item by item, and an ablation's effect is the same model with one part removed.
`excluding` drops the items about some companies from every run first (a sensitivity check
fixed before the runs, decision 045); `of_kinds` keeps some kinds of question only; `shared`
keeps the items every run planned, to set a run over a sample next to runs over the whole split.
"""

from __future__ import annotations

from collections.abc import Callable, Collection, Mapping, Sequence
from decimal import Decimal

from pydantic import BaseModel

from tieout.errors import ConfigError
from tieout.evals.harness import ItemResult, RunConfig
from tieout.evals.report import Comparison, Metric, Summary, compare, summarize

MODEL_NAMES = {
    "anthropic:claude-haiku-5-5": "Haiku 5.5",
    "anthropic:claude-sonnet-5-5": "Sonnet 5.5",
    "anthropic:claude-opus-5-5": "Opus 5.5",
}


def model_name(spec: str) -> str:
    provider, _, name = spec.partition(":")
    if spec in MODEL_NAMES:
        return MODEL_NAMES[spec]
    return f"{name} (local)" if provider == "ollama" else spec


def config_name(verify: bool, calc: bool) -> str:
    return {
        (True, True): "full",
        (False, True): "no verifier",
        (True, False): "no calculator",
        (False, False): "no verifier, no calculator",
    }[(verify, calc)]


class Row(BaseModel):
    label: str  # "Haiku 5.5, full"
    model: str
    verify: bool
    calc: bool
    summary: Summary
    usd_per_item: Decimal | None  # None: unpriced
    pareto: bool = False  # no other run is as cheap or cheaper and at least as accurate


class Ablation(BaseModel):
    """One part removed from one model: `effect` is with the part minus without it."""

    model: str
    part: str  # "verifier" | "calculator"
    effect: Comparison


class Matrix(BaseModel):
    dataset: str
    split: str
    data: str
    items: int
    companies_excluded: list[str] = []
    kinds: list[str] = []  # empty: every kind
    accuracy_withheld: bool = False  # graded in part by a judge not yet validated
    rows: list[Row]
    ablations: list[Ablation]

    @property
    def scope(self) -> str:
        """The items covered: "tieout-xbrl test, without CVX"."""
        kinds = f", {' and '.join(self.kinds)} only" if self.kinds else ""
        out = f", without {', '.join(self.companies_excluded)}" if self.companies_excluded else ""
        return f"{self.dataset} {self.split}{kinds}{out}"


def _accuracy(r: Row) -> float:
    return r.summary.accuracy.value if r.summary.accuracy is not None else 0.0


def _pareto(rows: list[Row]) -> None:
    """Mark the frontier: by cost, then accuracy, each run that beats every cheaper run."""
    priced = sorted(
        (r for r in rows if r.usd_per_item is not None and r.summary.accuracy is not None),
        key=lambda r: (r.usd_per_item or Decimal(0), -_accuracy(r)),
    )
    best = -1.0
    for r in priced:
        if _accuracy(r) > best:
            r.pareto = True
            best = _accuracy(r)


Runs = Sequence[tuple[RunConfig, dict[str, ItemResult]]]


def _keeping(
    runs: Runs, keep: Callable[[str], bool]
) -> list[tuple[RunConfig, dict[str, ItemResult]]]:
    out = []
    for config, results in runs:
        kept = [i for i in config.item_ids if keep(i)]
        out.append(
            (
                config.model_copy(update={"item_ids": kept}),
                {i: results[i] for i in kept if i in results},
            )
        )
    return out


def of_kinds(runs: Runs, kinds: Collection[str]) -> list[tuple[RunConfig, dict[str, ItemResult]]]:
    """The runs with only the items of `kinds`; an item no run graded has no known kind."""
    kind = {r.id: r.kind for _, results in runs for r in results.values()}
    return _keeping(runs, lambda i: kind.get(i) in kinds)


def shared(runs: Runs) -> list[tuple[RunConfig, dict[str, ItemResult]]]:
    """The runs with only the items every one of them planned."""
    common = set.intersection(*(set(config.item_ids) for config, _ in runs)) if runs else set()
    return _keeping(runs, lambda i: i in common)


def excluding(
    runs: Runs, companies: Collection[str], tickers: Mapping[str, Sequence[str]]
) -> list[tuple[RunConfig, dict[str, ItemResult]]]:
    """The runs without every item about one of `companies`: an item is about the companies
    `tickers` lists for it (both of a cross-company question), or else about its cluster."""
    drop = {c.upper() for c in companies}
    cluster = {r.id: [r.cluster] for _, results in runs for r in results.values()}

    def about(item_id: str) -> set[str]:
        return {t.upper() for t in tickers.get(item_id) or cluster.get(item_id, [])}

    return _keeping(runs, lambda i: not about(i) & drop)


def _without_accuracy(s: Summary) -> Summary:
    return s.model_copy(
        update={
            "outcomes": {},
            "accuracy": None,
            "answerable_accuracy": None,
            "within_1pct": None,
            "by_lang": {},
            "by_kind": {},
        }
    )


def build_matrix(
    runs: Runs,
    companies_excluded: Collection[str] = (),
    kinds: Collection[str] = (),
    *,
    judge_validated: bool = False,
) -> Matrix:
    """`companies_excluded` and `kinds` only label the result: filter the runs with `excluding`
    and `of_kinds`. Accuracy that counts a judge's grades is withheld until the judge is
    validated (decision 040)."""
    if not runs:
        msg = "name at least one run"
        raise ConfigError(msg)
    first = runs[0][0]
    for config, _ in runs[1:]:
        same = (config.dataset, config.split, config.data)
        if same != (first.dataset, first.split, first.data):
            msg = (
                f"{config.run_id} ran on {config.dataset} {config.split} ({config.data[:12]}), "
                f"{first.run_id} on {first.dataset} {first.split} ({first.data[:12]}): "
                "a matrix compares runs over the same items"
            )
            raise ConfigError(msg)
        if set(config.item_ids) != set(first.item_ids):
            msg = (
                f"{config.run_id} planned {len(config.item_ids)} items, {first.run_id} "
                f"{len(first.item_ids)}, not the same ones: compare the items both have with "
                "--shared"
            )
            raise ConfigError(msg)
    withheld = not judge_validated and any(
        r.grade.graded_by == "judge" for _, results in runs for r in results.values()
    )
    rows = []
    for config, results in runs:
        summary = summarize(config, results)
        if withheld:
            summary = _without_accuracy(summary)
        rows.append(
            Row(
                label=f"{model_name(config.model)}, {config_name(config.verify, config.calc)}",
                model=config.model,
                verify=config.verify,
                calc=config.calc,
                summary=summary,
                usd_per_item=summary.usage.usd_per_item if summary.usage else None,
            )
        )
    _pareto(rows)
    by_config = {(c.model, c.verify, c.calc): (c, r) for c, r in runs}
    ablations = []
    for config, results in runs:
        if not (config.verify and config.calc):
            continue
        for part, without in (("verifier", (False, True)), ("calculator", (True, False))):
            other = by_config.get((config.model, *without))
            if other is None:
                continue
            names = (other[0].run_id, config.run_id)
            effect = compare(other[1], results, names)
            if withheld:
                effect = effect.model_copy(update={"accuracy": None, "by_lang": {}})
            ablations.append(Ablation(model=config.model, part=part, effect=effect))
    return Matrix(
        dataset=first.dataset,
        split=first.split,
        data=first.data,
        items=len(first.item_ids),
        companies_excluded=sorted(c.upper() for c in companies_excluded),
        kinds=sorted(kinds),
        accuracy_withheld=withheld,
        rows=rows,
        ablations=ablations,
    )


def _cell(m: Metric | None) -> str:
    return "n/a" if m is None else m.pct()


def _points(m: Metric | None) -> str:
    return "n/a" if m is None else m.points()


def matrix_markdown(m: Matrix) -> str:
    lines = [
        f"## {m.scope}: {len(m.rows)} configurations, {m.items} items each",
        "",
        "Intervals: 95%, bootstrap over companies (10,000 resamples); at 0% or 100%, the rule "
        "of three over the items counted. Cost: API-equivalent USD per question at list "
        "prices; local models cost $0. Pareto: no other configuration is as cheap or cheaper "
        "and at least as accurate. Untraced: the answer shows a number tie-out does not trace "
        "to a source, which does not mean it is false.",
        "",
        "| configuration | accuracy | false abstention | fabricated figures "
        "| answers with a fabricated figure | citation precision | untraced answers "
        "| $ / question | p50 s | Pareto |",
        "|---|---|---|---|---|---|---|---|---|---|",
    ]
    if m.accuracy_withheld:
        lines[4:4] = [
            "Accuracy is withheld: a model judge graded part of the answers and has not been "
            "validated against labels written by a person (decision 040).",
            "",
        ]
    for r in m.rows:
        s, u = r.summary, r.summary.usage
        usd = "unpriced" if r.usd_per_item is None else f"${r.usd_per_item:.4f}"
        seconds = "n/a" if u is None else f"{u.seconds_p50}"
        graded = "" if s.graded == s.planned else f" ({s.graded} of {s.planned} graded)"
        lines.append(
            f"| {r.label}{graded} | {_cell(s.accuracy)} | {_cell(s.false_abstention)} "
            f"| {_cell(s.fabricated_figures)} | {_cell(s.answers_fabricating)} "
            f"| {_cell(s.citation_precision)} | {_cell(s.answers_unbacked)} "
            f"| {usd} | {seconds} | {'yes' if r.pareto else ''} |"
        )
    if m.ablations:
        lines += [
            "",
            "Paired differences, with the part minus without it, over the items both runs graded:",
            "",
            "| model: part | items | accuracy | false abstention "
            "| answers with a fabricated figure | untraced answers |",
            "|---|---|---|---|---|---|",
        ]
        for a in m.ablations:
            e = a.effect
            lines.append(
                f"| {model_name(a.model)}: {a.part} | {e.items} | {_points(e.accuracy)} "
                f"| {_points(e.false_abstention)} | {_points(e.answers_fabricating)} "
                f"| {_points(e.answers_unbacked)} |"
            )
    lines += ["", "Runs: " + ", ".join(f"`{r.summary.run_id}`" for r in m.rows) + "."]
    return "\n".join(lines) + "\n"
