"""JSONL traces: one line per step of a run, with its tokens, cost and latency.

Steps are model calls, tool calls and figure checks, written in the order they started. The
run's messages are saved next to the trace, so `replay:<file>` can re-run the same answer
without calling a model.
"""

from __future__ import annotations

import json
import re
from collections.abc import Sequence
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any

from pydantic_ai.messages import ModelMessage, ModelMessagesTypeAdapter, ModelResponse, ToolCallPart


def response_usd(response: ModelResponse) -> Decimal | None:
    """List-price cost of one model response (genai-prices); None for an unpriced model."""
    try:
        return response.cost().total_price
    except LookupError:
        return None


def _seconds(duration: object) -> float | None:
    if isinstance(duration, timedelta):
        return duration.total_seconds()
    if isinstance(duration, int | float):
        return float(duration)
    return None


def _now() -> datetime:
    return datetime.now(UTC)


class Tracer:
    """Collects a run's steps; `write` saves them."""

    def __init__(self) -> None:
        self.events: list[dict[str, Any]] = []
        self.started = _now()

    def add(self, kind: str, at: datetime | None = None, **data: Any) -> None:
        self.events.append({"kind": kind, "at": (at or _now()).isoformat(), **data})

    def tool(
        self,
        name: str,
        args: dict[str, Any],
        *,
        at: datetime,
        seconds: float,
        error: str | None = None,
    ) -> None:
        self.add("tool", at, name=name, args=args, seconds=round(seconds, 3), error=error)

    def models(self, messages: Sequence[ModelMessage]) -> None:
        """One step per model response; call once per run with that run's new messages."""
        for message in messages:
            if not isinstance(message, ModelResponse):
                continue
            usage = message.usage
            self.add(
                "model",
                message.request_timestamp or message.timestamp,
                model=message.model_name,
                seconds=_seconds(message.duration),
                input_tokens=usage.input_tokens,
                cache_read_tokens=usage.cache_read_tokens,
                cache_write_tokens=usage.cache_write_tokens,
                output_tokens=usage.output_tokens,
                usd=response_usd(message),
                finish_reason=message.finish_reason,
                tool_calls=[p.tool_name for p in message.parts if isinstance(p, ToolCallPart)],
            )

    def write(self, directory: Path, question: str, messages: Sequence[ModelMessage]) -> Path:
        """Write `<stamp>-<slug>.jsonl` and its `.messages.json`; return the trace path."""
        directory.mkdir(parents=True, exist_ok=True)
        slug = re.sub(r"[^a-z0-9]+", "-", question.lower()).strip("-")[:48] or "question"
        stem = f"{self.started.strftime('%Y%m%dT%H%M%S%f')}-{slug}"
        trace = directory / f"{stem}.jsonl"
        lines = [json.dumps(e, default=str) for e in sorted(self.events, key=lambda e: e["at"])]
        trace.write_text("\n".join(lines) + "\n")
        (directory / f"{stem}.messages.json").write_bytes(
            ModelMessagesTypeAdapter.dump_json(list(messages), indent=1)
        )
        return trace
