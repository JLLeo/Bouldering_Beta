"""What one request did, for the "How this was made" panel: every model call, tool call and critic verdict,
with token counts and an estimated cost.

Trace collects events and passes each one to an optional emit callback, which app.py streams to the page
as it happens. TraceHooks plugs the Agents SDK's lifecycle hooks into a Trace.
"""

import time
from collections.abc import Callable
from typing import Any

from agents import RunHooks

# USD per token or per search. Vertex AI list prices for gemini-3.5-flash; thinking tokens bill as output.
PRICE_INPUT = 1.50 / 1_000_000
PRICE_OUTPUT = 9.00 / 1_000_000
PRICE_SEARCH = 14.00 / 1_000  # Grounding with Google Search, per search query the model runs


class Trace:
    def __init__(self, emit: Callable[[dict], Any] | None = None) -> None:
        self.events: list[dict] = []
        self._emit = emit
        self._start = time.monotonic()

    def add(self, event: dict) -> None:
        event = {"t": round(time.monotonic() - self._start, 1), **event}
        self.events.append(event)
        if self._emit:
            self._emit({"type": "trace", "event": event})

    def stage(self, text: str) -> None:
        """A line of progress for the user, e.g. 'Spotting the yellow holds…'."""
        self.add({"kind": "stage", "text": text})

    def llm(self, agent: str, model: str, input_tokens: int, output_tokens: int, seconds: float,
            searches: int = 0) -> None:
        self.add({
            "kind": "llm", "agent": agent, "model": model, "input_tokens": input_tokens,
            "output_tokens": output_tokens, "searches": searches, "seconds": round(seconds, 1),
        })

    def totals(self) -> dict:
        calls = [e for e in self.events if e["kind"] == "llm"]
        tokens_in = sum(e["input_tokens"] for e in calls)
        tokens_out = sum(e["output_tokens"] for e in calls)
        searches = sum(e["searches"] for e in calls)
        cost = tokens_in * PRICE_INPUT + tokens_out * PRICE_OUTPUT + searches * PRICE_SEARCH
        return {
            "llm_calls": len(calls), "input_tokens": tokens_in, "output_tokens": tokens_out,
            "searches": searches, "cost_usd": round(cost, 4),
            "seconds": round(time.monotonic() - self._start, 1),
        }

    def summary(self) -> dict:
        return {"events": self.events, "totals": self.totals()}


def model_name(agent: Any) -> str:
    name = getattr(agent.model, "model", None) or str(agent.model or "")
    return name.removeprefix("vertex_ai/")


class TraceHooks(RunHooks):
    """Records each model call's tokens and time, and each tool call, into a Trace."""

    def __init__(self, trace: Trace) -> None:
        self.trace = trace
        self._started: dict[tuple[str, int], float] = {}

    async def on_llm_start(self, context, agent, system_prompt, input_items) -> None:
        # Nested agent-as-tool runs get their own context wrapper, so parallel calls don't collide.
        self._started[(agent.name, id(context))] = time.monotonic()

    async def on_llm_end(self, context, agent, response) -> None:
        started = self._started.pop((agent.name, id(context)), time.monotonic())
        usage = response.usage
        self.trace.llm(agent.name, model_name(agent), usage.input_tokens, usage.output_tokens,
                       time.monotonic() - started)

    async def on_tool_start(self, context, agent, tool) -> None:
        self.trace.add({"kind": "tool", "agent": agent.name, "tool": tool.name})
