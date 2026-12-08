"""Budgets and deadlines, with scripted fake models: no model calls.

A grader waits five minutes at most, so every agent run must end in time whatever the model does: stall,
fail, or keep calling tools.
"""

import asyncio
import io
import json
from collections.abc import Awaitable, Callable

import pytest
from agents import ModelSettings, Usage
from agents.items import ModelResponse
from agents.models.interface import Model
from openai.types.responses import ResponseFunctionToolCall, ResponseOutputMessage, ResponseOutputText
from PIL import Image

import config
import indoor
import outdoor
from schemas import Beta, BetaStep, Cited, Climber, Hold, RouteCard
from tracing import Trace

Script = Callable[[int, list[str], object], Awaitable[list]]


def call(n: int, name: str, args: dict) -> ResponseFunctionToolCall:
    return ResponseFunctionToolCall(type="function_call", call_id=f"call{n}", name=name, arguments=json.dumps(args),
                                    id=f"fc{n}", status="completed")


def say(text: str) -> ResponseOutputMessage:
    return ResponseOutputMessage(id="msg", type="message", role="assistant", status="completed",
                                 content=[ResponseOutputText(type="output_text", text=text, annotations=[])])


class FakeModel(Model):
    """Plays the agent whose instructions start with one of the scripts' keys."""

    def __init__(self, scripts: dict[str, Script], log: list) -> None:
        self.scripts, self.log, self.turns = scripts, log, {}

    async def get_response(self, system_instructions, input, model_settings, tools, output_schema, handoffs,
                           tracing, **kwargs):
        name = next(k for k in self.scripts if (system_instructions or "").startswith(k))
        self.turns[name] = turn = self.turns.get(name, 0) + 1
        offered = [t.name for t in tools]
        self.log.append((name, turn, offered))
        output = await self.scripts[name](turn, offered, input)
        return ModelResponse(output=output, usage=Usage(), response_id=None)

    def stream_response(self, *args, **kwargs):
        raise NotImplementedError


@pytest.fixture
def fake(monkeypatch):
    """Install scripts for the agents; returns the log of (agent, turn, tools offered)."""
    log: list = []

    def install(scripts: dict[str, Script]) -> list:
        monkeypatch.setattr(config, "model", lambda name=None: FakeModel(scripts, log))
        monkeypatch.setattr(config, "settings", lambda timeout=75, **kw: ModelSettings(**kw))
        return log

    return install


CARD = RouteCard(
    name="Test Route", location="Somewhere", climb_type="trad", grade=Cited(text="5.9", sources=[1]),
    length=Cited(text="30 m", sources=[]), pitch_count=1, first_ascent=Cited(text="", sources=[]),
    season=Cited(text="", sources=[]), overview=Cited(text="A route.", sources=[1]), getting_there=[],
    pitches=[], line=None, gear=[], descent=Cited(text="Walk off.", sources=[]), hazards=[], conflicts=[],
).model_dump_json()

GUIDE, RESEARCHER, WRITER = (p[:60] for p in (outdoor.GUIDE_PROMPT, outdoor.RESEARCHER_PROMPT, outdoor.WRITER_PROMPT))
SETTER, CRITIC = indoor.SETTER_PROMPT[:60], indoor.CRITIC_PROMPT[:60]


async def test_failed_research_counts_against_the_budget(fake):
    """A failing Researcher used to leave the budget untouched, so the Guide retried until max_turns."""

    async def guide(turn, offered, _):
        if turn == 1:
            return [call(i, "research", {"input": f"question {i}"}) for i in range(4)]
        return [say(CARD)]

    async def researcher(turn, offered, _):
        raise RuntimeError("model stalled")

    log = fake({GUIDE: guide, RESEARCHER: researcher})
    trace = Trace()
    result = await outdoor.route_card("Test Route", trace)

    assert result["card"]["name"] == "Test Route"
    guide_turns = [offered for name, _, offered in log if name == GUIDE]
    assert len(guide_turns) == 2 and "research" not in guide_turns[1]
    assert sum("research failed" in e.get("text", "") for e in trace.events) == 4


async def test_slow_guide_falls_back_to_the_writer(fake, monkeypatch):
    monkeypatch.setattr(outdoor, "GUIDE_DEADLINE", 0.5)
    seen = {}

    async def guide(turn, offered, _):
        if turn == 1:
            return [call(1, "research", {"input": "How long is the approach?"})]
        await asyncio.sleep(10)  # stalls while writing the card
        return [say(CARD)]

    async def researcher(turn, offered, _):
        return [say("A 20 minute hike from the lot [S1].")]

    async def writer(turn, offered, input):
        seen["input"] = json.dumps(input)
        return [say(CARD)]

    fake({GUIDE: guide, RESEARCHER: researcher, WRITER: writer})
    result = await outdoor.route_card("Test Route", Trace())

    assert result["card"]["name"] == "Test Route"
    assert result["warnings"]
    assert "20 minute hike" in seen["input"] and "How long is the approach?" in seen["input"]


CLIMBER = Climber(height_cm=170, grade="", notes="")
HOLDS = [
    Hold(id=1, x=500, y=900, type="jug", role="start"),
    Hold(id=2, x=450, y=500, type="crimp", role="hand"),
    Hold(id=3, x=500, y=100, type="jug", role="top"),
]
GOOD_BETA = Beta(strategy="Up the middle.", crux_step=2, crux="The crimp.", steps=[
    BetaStep(lh=1, rh=1, lf=None, rf=None, moving=[], technique="start", instruction="Start matched on 1.", tip="Hips in."),
    BetaStep(lh=1, rh=2, lf=None, rf=None, moving=["RH"], technique="reach", instruction="Right hand to 2.", tip="Look up."),
    BetaStep(lh=3, rh=2, lf=None, rf=None, moving=["LH"], technique="reach", instruction="Left hand to 3.", tip="Push."),
    BetaStep(lh=3, rh=3, lf=None, rf=None, moving=["RH"], technique="match", instruction="Match 3.", tip="Done."),
]).model_dump_json()


async def test_stalled_critic_returns_the_checked_draft(fake, monkeypatch):
    monkeypatch.setattr(indoor, "BETA_DEADLINE", 1.0)

    async def setter(turn, offered, _):
        return [say(GOOD_BETA)]

    async def critic(turn, offered, _):
        await asyncio.sleep(10)
        return [say('{"approved": true, "issues": [], "advice": ""}')]

    fake({SETTER: setter, CRITIC: critic})
    result = await indoor.write_beta(_photo(), HOLDS, CLIMBER, "yellow", "vertical", Trace())

    assert result["approved"] is False and result["drafts"] == 1
    assert len(result["beta"]["steps"]) == 4
    assert any("didn't finish" in w for w in result["warnings"])


async def test_no_new_draft_without_time_for_it(fake, monkeypatch):
    monkeypatch.setattr(indoor, "BETA_DEADLINE", 5.0)
    monkeypatch.setattr(indoor, "ROUND_SECONDS", 10)

    async def setter(turn, offered, _):
        return [say(GOOD_BETA)]

    async def critic(turn, offered, _):
        return [say('{"approved": false, "issues": ["Step 3: too far for 160 cm."], "advice": "Add a foot."}')]

    log = fake({SETTER: setter, CRITIC: critic})
    result = await indoor.write_beta(_photo(), HOLDS, CLIMBER, "yellow", "vertical", Trace())

    assert [name for name, _, _ in log].count(SETTER) == 1
    assert result["approved"] is False and "Step 3: too far for 160 cm." in result["warnings"]


def _photo() -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (400, 600), (90, 90, 90)).save(buf, "JPEG")
    return buf.getvalue()
