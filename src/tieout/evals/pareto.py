"""The Pareto plot of an ablation matrix: accuracy against cost per question.

One point per configuration, its 95% interval as a vertical bar. Color and marker shape say
which parts were on (three configurations: the series cap for a scatter whose colors must stay
apart for color-blind readers); each model is named in text by its points, and the frontier
joins the configurations no other beats on both axes. Written in a light and a dark version,
each as SVG and PNG. Needs the plots extra (matplotlib).
"""

from __future__ import annotations

from decimal import Decimal
from pathlib import Path
from typing import TYPE_CHECKING

from tieout.evals.matrix import Matrix, Row, config_name, model_name

if TYPE_CHECKING:
    from matplotlib.axes import Axes

# Categorical slots 1-3 of the reference palette, validated all-pairs in both modes.
THEMES = {
    "light": {
        "surface": "#ffffff",
        "text": "#191919",
        "muted": "#666666",
        "grid": "#e6e6e6",
        "series": ("#257de0", "#f47230", "#00b894"),
    },
    "dark": {
        "surface": "#191919",
        "text": "#efefef",
        "muted": "#9c9c9c",
        "grid": "#333333",
        "series": ("#338ced", "#e76624", "#00a888"),
    },
}
CONFIGS = ("full", "no verifier", "no calculator")
MARKERS = {"full": "o", "no verifier": "s", "no calculator": "^"}
LINEAR_BELOW = 1e-4  # dollars: the axis is linear below this, so local models ($0) have a place


def _x(r: Row) -> float:
    return float(r.usd_per_item or Decimal(0))


def _draw(ax: Axes, m: Matrix, colors: dict[str, str]) -> None:
    rows = [r for r in m.rows if r.summary.accuracy is not None and r.usd_per_item is not None]
    frontier = sorted((r for r in rows if r.pareto), key=_x)
    if len(frontier) > 1:
        ax.plot(
            [_x(r) for r in frontier],
            [r.summary.accuracy.value * 100 for r in frontier if r.summary.accuracy],
            color=colors["muted"],
            linewidth=2,
            drawstyle="steps-post",  # the best accuracy reached at each cost
            zorder=1,
            label="Pareto frontier",
        )
    for i, name in enumerate(CONFIGS):
        group = [r for r in rows if config_name(r.verify, r.calc) == name]
        if not group:
            continue
        color = colors[f"series{i}"]
        for r in group:
            acc = r.summary.accuracy
            assert acc is not None  # noqa: S101 - filtered above
            ax.plot(
                [_x(r), _x(r)],
                [acc.low * 100, acc.high * 100],
                color=color,
                linewidth=1.5,
                solid_capstyle="round",
                zorder=2,
            )
        ax.scatter(
            [_x(r) for r in group],
            [r.summary.accuracy.value * 100 for r in group if r.summary.accuracy],
            s=64,
            marker=MARKERS[name],
            color=color,
            edgecolors=colors["surface"],
            linewidths=1.5,
            zorder=3,
            label=name,
        )
    # Each model named once, above its highest point (a model's configurations cost about the same).
    by_model: dict[str, list[Row]] = {}
    for r in rows:
        by_model.setdefault(r.model, []).append(r)
    for model, group in by_model.items():
        top = max(group, key=lambda r: r.summary.accuracy.high if r.summary.accuracy else 0)
        acc = top.summary.accuracy
        assert acc is not None  # noqa: S101 - filtered above
        ax.annotate(
            model_name(model),
            (_x(top), acc.high * 100),
            xytext=(0, 6),
            textcoords="offset points",
            ha="center",
            va="bottom",
            fontsize=9,
            color=colors["muted"],
            # a surface box, not a stroke: text with path effects is drawn as outlines
            bbox={
                "boxstyle": "square,pad=0.15",
                "facecolor": colors["surface"],
                "edgecolor": "none",
            },
            zorder=4,
        )


def plot_pareto(m: Matrix, out: Path) -> list[Path]:
    """Writes `<out>-light.svg`, `-light.png`, `-dark.svg` and `-dark.png`; returns their paths."""
    import matplotlib  # noqa: PLC0415 - plots extra

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt  # noqa: PLC0415
    from matplotlib.ticker import FuncFormatter  # noqa: PLC0415

    written = []
    for theme, palette in THEMES.items():
        colors = {k: v for k, v in palette.items() if isinstance(v, str)}
        colors.update({f"series{i}": c for i, c in enumerate(palette["series"])})
        plt.rcParams["svg.fonttype"] = "none"  # text stays text: searchable, and smaller
        fig, ax = plt.subplots(figsize=(8, 5))
        fig.patch.set_facecolor(colors["surface"])
        ax.set_facecolor(colors["surface"])
        _draw(ax, m, colors)
        ax.set_xscale("symlog", linthresh=LINEAR_BELOW, linscale=0.4)
        ax.margins(x=0.06, y=0.08)
        ax.xaxis.set_major_formatter(
            FuncFormatter(lambda v, _: "$0 (local)" if v == 0 else f"${v:g}")
        )
        ax.set_xlabel("API-equivalent cost per question (USD, log scale)", color=colors["muted"])
        ax.set_ylabel("Accuracy (%)", color=colors["muted"])
        ax.grid(axis="y", color=colors["grid"], linewidth=1)
        ax.set_axisbelow(True)
        for side in ("top", "right", "left"):
            ax.spines[side].set_visible(False)
        ax.spines["bottom"].set_color(colors["muted"])
        ax.tick_params(colors=colors["muted"], length=0)
        ax.set_title(
            "Accuracy against cost per question",
            loc="left",
            color=colors["text"],
            fontsize=13,
            pad=24,
        )
        ax.text(
            0,
            1.02,
            f"{m.scope}, {m.items} items; bars: 95% intervals",
            transform=ax.transAxes,
            color=colors["muted"],
            fontsize=9,
        )
        legend = ax.legend(
            loc="lower right",
            fontsize=9,
            facecolor=colors["surface"],
            edgecolor="none",
            framealpha=1,
        )
        for text in legend.get_texts():
            text.set_color(colors["text"])
        fig.tight_layout()
        for suffix in ("svg", "png"):
            path = out.with_name(f"{out.name}-{theme}.{suffix}")
            path.parent.mkdir(parents=True, exist_ok=True)
            fig.savefig(path, dpi=200, facecolor=colors["surface"])
            written.append(path)
        plt.close(fig)
    return written
