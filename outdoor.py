"""Outdoor: a route card for any named climb, from OpenBeta plus web research.

The Guide agent runs the job. It calls two tools:
- find_climb, a plain function tool, which matches the name against OpenBeta and records the match.
- research, which is the Researcher agent called as a tool. The Guide asks it several questions in one
  turn; the SDK runs them in parallel. The Researcher searches the web (search.py) and answers with
  [S#] source tags.
Then the Guide writes a RouteCard (structured output). Every field lists the sources behind it, and code
drops any source id that no tool handed out, so the page shows uncited facts as unverified.

A card has to arrive within a few minutes whatever the model does. If the Guide's run takes longer than
GUIDE_DEADLINE or fails, a Writer turns the research notes gathered so far into the card.

All requests are stateless: a follow-up question arrives with the card and its sources.
"""

import asyncio
import json
import re
from dataclasses import dataclass, field

from agents import Agent, RunConfig, RunContextWrapper, Runner, function_tool
from agents.exceptions import AgentsException
from openai.types.shared import Reasoning

import config
import openbeta
from schemas import FollowUp, RouteCard
from search import SourceRegistry, grounded_search
from tracing import Trace, TraceHooks

GUIDE_TURNS = 8
RESEARCHER_TURNS = 4
# Prompts ask for restraint; code enforces it. Without caps, a 31-pitch big wall sent the Guide back for
# more research five times: 101 searches, 5 minutes and 2 USD for one card.
MAX_RESEARCH_CALLS = 4  # one parallel round of research per card
MAX_SEARCH_CALLS = 6  # web_search calls per card, across all Researchers
MAX_FOLLOW_UP_RESEARCH = 2
# Wall-clock limits in seconds. A normal card for The Nose takes 60-100 s. Once a Researcher failed, the
# failure didn't count against the budget, and the Guide retried until it ran out of turns after 160 s.
LOOKUP_TIMEOUT = 25  # OpenBeta sometimes answers 502 or hangs
GUIDE_DEADLINE = 140  # lookup, research and the card
WRITER_DEADLINE = 90  # the fallback card from the notes so far
FOLLOW_UP_DEADLINE = 90
# A model that calls a tool after its budget is spent gets "Tool not found" back instead of ending the run.
RUN_CONFIG = RunConfig(tool_not_found_behavior="return_error_to_model")

CARD_RULES = """Citations: every Cited field and pitch lists the ids of the sources that support it ([S4] -> 4). Use only
ids that appeared in find_climb or research results. If no source supports something, leave its sources
empty rather than guessing an id; the page will mark it unverified. Do not write [S#] tags inside text.

Accuracy: this card may decide whether someone gets hurt. Never invent pitches, distances or gear. If the
research found no pitch-by-pitch detail, return only the pitches it supports (or none) and say so in the
overview. If OpenBeta and the web disagree on grade, length or first ascent, add a conflict and explain
which to trust (OpenBeta often lists big walls only by a simplified free grade).
Write every text field in the language the climber wrote in."""

GUIDE_PROMPT = """You are a climbing guide. A climber names an outdoor climb (a boulder, a sport or trad route,
a multi-pitch or a big wall) and you prepare a route card they can use to plan the day.

1. Call find_climb once with the climb's name and whatever area the climber gave.
2. Then call research several times in the same turn, one specific question each, naming the climb and
   its area in every question:
   - Getting there: parking or trailhead, the approach (time, distance, trail), how to find the start.
   - The climb: for multi-pitch routes, every pitch in order (grade, length, key features); for boulders
     and single pitches, the line, the key moves and the landing.
   - Gear, descent, hazards and the best season.
   That is your one round of research: after it, the research tool goes away. Don't retry a research
   call that failed.
3. Return the route card from what you have.

""" + CARD_RULES

WRITER_PROMPT = """You are a climbing guide. A climber named an outdoor climb, and you have the OpenBeta lookup and
the web research gathered so far. Turn them into a route card the climber can use to plan the day. You
have no tools: write the card from these notes only.

""" + CARD_RULES

RESEARCHER_PROMPT = """You research one question about an outdoor climb on the web. Call web_search once with a
focused query; call it a second time only if the first answer missed the heart of the question. Searches
are limited, so don't retry to fill small gaps: report what is missing instead. Then answer the question
with the facts found.
Keep every [S#] tag that the search results attach to a fact, right after that fact. Never invent a tag.
Say what you could not find. Be concise: short paragraphs or bullet points, no introduction."""

FOLLOW_UP_PROMPT = """You are a climbing guide answering a follow-up question about a route card you prepared.
Answer from the card when it covers the question. If it doesn't, call research with a specific question
that names the climb. Cite sources inline, one tag per source like [S3][S5], using only ids from the card's
source list or research results, and list the ids you used in sources. Never guess safety-critical facts. Answer in the language
of the question. Keep it short, in plain text: no Markdown."""


@dataclass
class OutdoorRun:
    """One request's shared state (the run context). The models never see it directly."""

    trace: Trace
    registry: SourceRegistry
    forced: openbeta.Candidate | None = None
    matched: openbeta.Candidate | None = None
    alternatives: list[openbeta.Candidate] = field(default_factory=list)
    looked_up: bool = False
    lookup: str = ""  # what find_climb told the Guide
    notes: list[str] = field(default_factory=list)  # every research question and answer, for the Writer
    research_calls: int = 0
    search_calls: int = 0
    max_research: int = MAX_RESEARCH_CALLS
    query: str = ""  # the climber's own words, a fallback hint for the lookup


def lookup_left(ctx: RunContextWrapper[OutdoorRun], agent) -> bool:
    return not ctx.context.looked_up


@function_tool(is_enabled=lookup_left)
async def find_climb(ctx: RunContextWrapper[OutdoorRun], climb_name: str, area_hint: str) -> str:
    """Look the climb up in OpenBeta, an open climbing database. Call it once, before researching.

    Args:
        climb_name: Only the climb's name, e.g. "The Nose" or "Midnight Lightning".
        area_hint: The crag, area or region the climber gave, e.g. "El Capitan, Yosemite". Empty if none.
    """
    run = ctx.context
    run.looked_up = True
    run.lookup = await _lookup(run, climb_name, area_hint)
    return run.lookup


async def _find(climb_name: str, area_hint: str, query: str) -> list[openbeta.Candidate]:
    """OpenBeta search only reaches a few levels below the area it starts from. When the Guide's hint is too
    broad ("Yosemite") or empty, the climber's own words ("The Nose on El Capitan") often name the crag."""
    candidates = await openbeta.find_climb(climb_name, area_hint)
    if not candidates and query and query != area_hint:
        candidates = await openbeta.find_climb(climb_name, query)
    return candidates


async def _lookup(run: OutdoorRun, climb_name: str, area_hint: str) -> str:
    if run.forced:  # the climber picked this OpenBeta entry from the alternatives
        candidates = [run.forced]
    else:
        try:
            candidates = await asyncio.wait_for(_find(climb_name, area_hint, run.query), LOOKUP_TIMEOUT)
        except Exception as e:  # noqa: BLE001 - OpenBeta being down shouldn't stop the card
            run.trace.add({"kind": "result", "agent": "OpenBeta", "text": f"lookup failed: {e or 'timed out'}"})
            return "OpenBeta is unavailable. Research the climb on the web instead."
    if not candidates:
        hint = f" in {area_hint!r}" if area_hint else ""
        run.trace.add({"kind": "result", "agent": "OpenBeta", "text": f"no match for {climb_name!r}{hint}"})
        return (f"OpenBeta has no climb named like {climb_name!r}. Research it on the web, and say in the "
                "overview that it is not in OpenBeta.")
    run.matched, run.alternatives = candidates[0], candidates[1:]
    m = run.matched
    source = run.registry.add(f"OpenBeta: {m.name}", m.url)
    run.trace.add({"kind": "result", "agent": "OpenBeta", "text": f"matched {m.name} · {m.where}"})
    facts = {
        "source": f"S{source}", "name": m.name, "area": m.where, "openbeta_grade": m.grade,
        "types": m.types, "first_ascent": m.fa, "length_m": m.length_m,
        "note": "OpenBeta descriptions are usually empty and its grades can be simplified; verify on the web.",
    }
    if run.alternatives:
        facts["other_matches"] = [f"{c.name} ({c.where})" for c in run.alternatives]
    return json.dumps(facts, ensure_ascii=False)


def searches_left(ctx: RunContextWrapper[OutdoorRun], agent) -> bool:
    return ctx.context.search_calls < MAX_SEARCH_CALLS


@function_tool(is_enabled=searches_left)
async def web_search(ctx: RunContextWrapper[OutdoorRun], query: str) -> str:
    """Search the web with Google. Returns findings with [S#] source tags.

    Args:
        query: A focused search query that names the climb and its area.
    """
    run = ctx.context
    if run.search_calls >= MAX_SEARCH_CALLS:  # parallel Researchers can race past is_enabled
        return "The search budget for this card is used up. Answer with what you have."
    run.search_calls += 1
    return await grounded_search(query, run.registry, run.trace)


RESEARCHER = Agent[OutdoorRun](name="Researcher", instructions=RESEARCHER_PROMPT, tools=[web_search])


def research_left(ctx: RunContextWrapper[OutdoorRun], agent) -> bool:
    return ctx.context.research_calls < ctx.context.max_research


async def researcher_answer(result) -> str:
    """Count each finished research call, so the tool disappears once the budget is spent."""
    run: OutdoorRun = result.context_wrapper.context
    run.research_calls += 1
    answer = str(result.final_output)
    run.notes.append(f"Question: {result.input}\n{answer}")
    return answer


def research_failed(ctx: RunContextWrapper[OutdoorRun], error: Exception) -> str:
    """A failed call counts too. Otherwise the Guide retries a failing question until it runs out of turns."""
    ctx.context.research_calls += 1
    ctx.context.trace.add({"kind": "result", "agent": "Researcher", "text": f"research failed: {type(error).__name__}"})
    return "This research call failed. Don't retry it: go on with what you have."


# Compiling notes and cards needs little deliberation; low thinking roughly halves their latency.
FAST = Reasoning(effort="low")


def researcher_tool(hooks: TraceHooks):
    # A Researcher call normally takes 2-9 s; past 20 s it has stalled, and the retry is faster than waiting.
    researcher = RESEARCHER.clone(model=config.model(), model_settings=config.settings(timeout=20, reasoning=FAST))
    return researcher.as_tool(
        tool_name="research",
        tool_description="Ask the Researcher one specific question about the climb. It searches the web and "
        "answers with [S#] source tags. Name the climb and its area in the question.",
        max_turns=RESEARCHER_TURNS,
        hooks=hooks,
        is_enabled=research_left,
        custom_output_extractor=researcher_answer,
        failure_error_function=research_failed,
    )


def guide(hooks: TraceHooks) -> Agent[OutdoorRun]:
    return Agent[OutdoorRun](
        name="Guide",
        instructions=GUIDE_PROMPT,
        model=config.model(),
        model_settings=config.settings(timeout=45, reasoning=FAST),  # a 31-pitch card takes about 10 s
        tools=[find_climb, researcher_tool(hooks)],
        output_type=RouteCard,
    )


def writer() -> Agent[OutdoorRun]:
    return Agent[OutdoorRun](
        name="Writer",
        instructions=WRITER_PROMPT,
        model=config.model(),
        model_settings=config.settings(timeout=60, reasoning=FAST),
        output_type=RouteCard,
    )


def follow_up_agent(hooks: TraceHooks) -> Agent[OutdoorRun]:
    return Agent[OutdoorRun](
        name="Guide (follow-up)",
        instructions=FOLLOW_UP_PROMPT,
        model=config.model(),
        model_settings=config.settings(timeout=40, reasoning=FAST),
        tools=[researcher_tool(hooks)],
        output_type=FollowUp,
    )


CITATION = re.compile(r"(\s*)\[(S\d+(?:\s*,\s*S?\d+)*)\]")  # [S3], also [S3, S5]


def _known_tags(match: re.Match, known: set[int]) -> str:
    kept = [i for i in map(int, re.findall(r"\d+", match.group(2))) if i in known]
    return match.group(1) + "".join(f"[S{i}]" for i in kept) if kept else ""


def keep_known_sources(value, known: set[int]):
    """Walk the card and drop source ids that no tool handed out."""
    if isinstance(value, dict):
        return {k: ([i for i in v if i in known] if k == "sources" else keep_known_sources(v, known))
                for k, v in value.items()}
    if isinstance(value, list):
        return [keep_known_sources(v, known) for v in value]
    if isinstance(value, str):
        return CITATION.sub(lambda m: _known_tags(m, known), value)
    return value


async def route_card(query: str, trace: Trace, uuid: str | None = None) -> dict:
    run = OutdoorRun(trace=trace, registry=SourceRegistry(), query=query)
    if uuid:
        run.forced = await openbeta.get_climb(uuid)
    hooks = TraceHooks(trace)
    trace.stage("Looking the climb up and researching it…")
    request = query if not run.forced else f"{query}\n\n(The climber chose this OpenBeta entry: {run.forced.name}, {run.forced.where}.)"
    warnings = []
    try:
        result = await asyncio.wait_for(
            Runner.run(guide(hooks), request, context=run, hooks=hooks, max_turns=GUIDE_TURNS, run_config=RUN_CONFIG),
            GUIDE_DEADLINE,
        )
        card = result.final_output_as(RouteCard)
    except (TimeoutError, AgentsException) as e:
        if not run.notes and not run.matched:
            raise
        why = "ran out of time" if isinstance(e, TimeoutError) else "stopped early"
        trace.add({"kind": "result", "agent": "Guide", "text": f"{why}; writing the card from the research so far"})
        card = await write_card(request, run, hooks)
        warnings.append("Research was cut short to keep the wait under a few minutes, so some sections may be "
                        "thin. Ask a follow-up question to fill a gap.")
    return {
        "card": keep_known_sources(card.model_dump(), run.registry.ids()),
        "matched": run.matched.to_dict() if run.matched else None,
        "alternatives": [c.to_dict() for c in run.alternatives],
        "sources": run.registry.list(),
        "warnings": warnings,
    }


async def write_card(request: str, run: OutdoorRun, hooks: TraceHooks) -> RouteCard:
    run.trace.stage("Writing the card from the research so far…")
    notes = "\n\n".join(run.notes) or "No web research came back."
    prompt = (f"The climber asked: {request}\n\nOpenBeta lookup:\n{run.lookup or 'none'}\n\n"
              f"Research notes:\n{notes}")
    result = await asyncio.wait_for(Runner.run(writer(), prompt, context=run, hooks=hooks), WRITER_DEADLINE)
    return result.final_output_as(RouteCard)


async def follow_up(question: str, card: dict, sources: list[dict], history: list[dict], trace: Trace) -> dict:
    run = OutdoorRun(trace=trace, registry=SourceRegistry(seed=sources), max_research=MAX_FOLLOW_UP_RESEARCH)
    hooks = TraceHooks(trace)
    trace.stage("Thinking about your question…")
    listing = "\n".join(f"[S{s['id']}] {s['title']} ({s['domain']})" for s in sources)
    past = "\n".join(f"{m['role']}: {m['text']}" for m in history[-6:])
    prompt = (f"Route card:\n{json.dumps(card, ensure_ascii=False)}\n\nSources:\n{listing}\n\n"
              + (f"Conversation so far:\n{past}\n\n" if past else "") + f"Question: {question}")
    result = await asyncio.wait_for(
        Runner.run(follow_up_agent(hooks), prompt, context=run, hooks=hooks, max_turns=GUIDE_TURNS,
                   run_config=RUN_CONFIG),
        FOLLOW_UP_DEADLINE,
    )
    answer = result.final_output_as(FollowUp)
    known = run.registry.ids()
    return {
        "answer": keep_known_sources(answer.answer, known),
        "cited": [i for i in answer.sources if i in known],
        "sources": run.registry.list(),
    }
