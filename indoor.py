"""Indoor: find a route's holds in a photo, then write beta for it with a generator/critic loop.

1. The Hold Spotter looks at the photo and returns every hold of the route's color with its position,
   type and role (structured output). Code numbers them bottom to top.
2. The climber fixes the holds on the page and approves them (human in the loop; app.py refuses beta
   for holds that were not approved).
3. The Setter drafts beta on a copy of the photo with the holds circled and numbered. Code checks the
   draft against hard rules; if it passes, the Critic looks at the photo and judges whether a climber of
   this height could really do each move. Rejected drafts go back to the Setter with the reasons, up to
   MAX_DRAFTS drafts in all.
"""

import asyncio
import json
import time
from typing import Any

from agents import Agent, Runner
from openai.types.shared import Reasoning

import config
from critic_checks import check_beta, sanitize
from holds import holds_table, image_input, number_holds, render_numbered
from schemas import Beta, Climber, CriticVerdict, Hold, HoldSpotting
from tracing import Trace, TraceHooks

MAX_DRAFTS = 3  # one draft plus up to two revisions
# Wall-clock limits in seconds. A draft plus a verdict usually takes 25-45 s, but a stalled call can wait
# out its timeout and retries. Past the deadline the climber gets the best draft so far, marked as such.
SPOT_DEADLINE = 120
BETA_DEADLINE = 170
ROUND_SECONDS = 60  # don't start a revision with less time left than a draft and a verdict need
# At full thinking, one rewrite for "I can't reach from 5 to 8" thought for 16k tokens and 131 s.
# Medium keeps a draft to 15-35 s. The Critic only judges a finished plan, so low thinking is enough: at
# medium it took 20-40 s a verdict, which made three drafts outlast the deadline.
SETTER_THINKING = Reasoning(effort="medium")
CRITIC_THINKING = Reasoning(effort="low")
CALL_TIMEOUT = 60  # a draft or verdict that takes longer has stalled; LiteLLM retries it

SPOTTER_PROMPT = """You find the holds of one indoor bouldering route in a photo of a climbing gym wall.

{route_rule}

For each of the route's holds, return the center point in normalized coordinates (0-1000, y first:
y=0 is the top edge of the photo, x=0 the left edge), its type, and its role:
- start: the hold(s) the route starts on. Usually the lowest hand holds; often marked with a tag or tape.
- top: the finishing hold, usually the highest, often marked with a TOP tag. Normally exactly one.
- foot: holds too small or too low to be used as hand holds (screw-on chips, low jibs).
- hand: every other hold of the route.
Types: jug (big positive), crimp (thin edge), sloper (rounded), pinch, pocket, volume (large shape bolted
to the wall), foot_chip (tiny foothold).

Be thorough: small holds of the route count too. Do not return holds of other routes. Return each hold once.
If the photo is not a climbing wall, set is_climbing_wall to false. If no hold of the route is visible,
set route_found to false and say why in notes."""

COLOR_RULE = "The route is every hold of the color {color}. Ignore holds of any other color."
TAPE_RULE = (
    "Holds on this wall come in mixed colors; the route is marked by {color} tape or tags stuck next to "
    "its holds. Return only holds that have a {color} tape mark beside them. This is hard: be careful."
)

SETTER_PROMPT = """You are an experienced bouldering coach. You write beta: the exact sequence of moves for
one indoor boulder problem, for one climber.

You get a photo with the route's holds circled and numbered, and the hold list (id, position with x to the
right and y down on a 0-1000 scale, type, role). Roles: S = start, T = top, F = foot only.

Rules:
- Step 1 is the start position: both hands on the start hold(s) (matched if there is one start hold), feet
  on footholds or smearing. Its moving list is empty and its technique is "start".
- Every later step moves one limb, or two at once (a hand and a foot, or a hand bump); only a dyno moves more.
  List every limb that changes hold in moving.
- Hands use start, hand and top holds. Feet can use any hold, or null for smearing or flagging.
- Finish with both hands matched on the top hold.
- Use only hold ids from the list. Not every hold has to be used.
- Fit the climber: their height decides which holds they can skip and when they need high feet or
  intermediates. Take the wall angle into account (slab: feet and balance; overhang: body tension, heel
  and toe hooks).
- instruction: one imperative sentence naming the holds, e.g. "Bump your right hand from 4 to the crimp at 7."
- tip: one short cue about the body: hips, center of gravity, straight arms, where to look.
- Write strategy, crux, instruction and tip in the language of the climber's notes or feedback;
  if there are none, write in English."""

CRITIC_PROMPT = """You review beta for one indoor boulder problem before a climber tries it. You get the photo with
the route's holds circled and numbered, the hold list, the climber's height and the proposed beta.

Look at the photo and check that a climber of this height could really do each step:
- Reach: can they get from one hand position to the next, given the hold spacing you see (use the mats,
  the wall panels and any people for scale)?
- Body position: are the feet placed so the next reach works? Are crosses, high steps and hooks possible
  from where the limbs are?
- Sequence: does it skip a hold this climber needs, or add moves that make no sense?
- Wall angle: does the technique fit a slab, vertical wall or overhang?

Approve beta that a coach would give, even if you would climb it a little differently. Reject only for
problems that would make the climber fail, fall or get confused, and say exactly which step and why.
Write issues and advice in English."""


def spotter(taped: bool, color: str) -> Agent:
    rule = (TAPE_RULE if taped else COLOR_RULE).format(color=color)
    return Agent(
        name="Hold Spotter",
        instructions=SPOTTER_PROMPT.format(route_rule=rule),
        model=config.model(config.DETECT_MODEL_NAME),
        model_settings=config.settings(timeout=60),
        output_type=HoldSpotting,
    )


SETTER = Agent(name="Setter", instructions=SETTER_PROMPT, output_type=Beta)
CRITIC = Agent(name="Critic", instructions=CRITIC_PROMPT, output_type=CriticVerdict)


def _with_model(agent: Agent, thinking: Reasoning) -> Agent:
    # Settings read the project at call time, so tests can import this module without Google credentials.
    return agent.clone(model=config.model(), model_settings=config.settings(timeout=CALL_TIMEOUT, reasoning=thinking))


async def spot_holds(jpeg: bytes, color: str, taped: bool, trace: Trace) -> dict:
    trace.stage(f"Spotting the {color} {'tape marks' if taped else 'holds'}…")
    result = await asyncio.wait_for(
        Runner.run(spotter(taped, color), _message(f"Route color: {color}", jpeg), hooks=TraceHooks(trace)),
        SPOT_DEADLINE,
    )
    spotting = result.final_output_as(HoldSpotting)
    holds = number_holds(spotting.holds)
    warnings = []
    if not spotting.is_climbing_wall:
        warnings.append("This doesn't look like a climbing wall. Check the photo.")
    elif not spotting.route_found or not holds:
        warnings.append(f"No {color} route found. Try another color, or add the holds by hand.")
    else:
        if not any(h.role == "start" for h in holds):
            warnings.append("No start hold found. Mark one with the Start role.")
        if not any(h.role == "top" for h in holds):
            warnings.append("No top hold found. Mark one with the Top role.")
    trace.add({"kind": "result", "agent": "Hold Spotter", "text": f"{len(holds)} holds · {spotting.wall_angle} wall"})
    return {"holds": [h.model_dump() for h in holds], "wall_angle": spotting.wall_angle,
            "notes": spotting.notes, "warnings": warnings}


def _message(text: str, jpeg: bytes) -> list[Any]:
    """One user message with text and a photo, in the Agents SDK input format."""
    return [{"role": "user", "content": [{"type": "input_text", "text": text}, image_input(jpeg)]}]


def _route_context(holds: list[Hold], climber: Climber, color: str, wall_angle: str) -> str:
    lines = [
        f"Route color: {color}. Wall angle: {wall_angle}." + (f" Grade: {climber.grade}." if climber.grade else ""),
        f"Climber height: {climber.height_cm} cm.",
    ]
    if climber.notes:
        lines.append(f"Climber's notes: {climber.notes}")
    lines += ["Holds:", holds_table(holds)]
    return "\n".join(lines)


def _setter_input(context: str, numbered: bytes, previous: Beta | None, feedback: str,
                  draft: Beta | None, critique: str) -> list[Any]:
    text = [context]
    if previous and feedback:
        text += ["", "The climber tried this beta:", previous.model_dump_json(), "",
                 f"Their feedback: {feedback}", "Write new beta that answers the feedback."]
    if draft and critique:
        text += ["", "Your last draft:", draft.model_dump_json(), "",
                 "It was rejected for these reasons. Fix them and return the whole beta again:", critique]
    return _message("\n".join(text), numbered)


def _critic_input(context: str, numbered: bytes, beta: Beta) -> list[Any]:
    return _message(f"{context}\n\nProposed beta:\n{beta.model_dump_json(indent=1)}", numbered)


def _draft_event(n: int, beta: Beta) -> dict:
    return {"kind": "draft", "agent": "Setter", "draft": n, "steps": len(beta.steps), "text": beta.strategy,
            "beta": json.loads(beta.model_dump_json())}


async def write_beta(jpeg: bytes, holds: list[Hold], climber: Climber, color: str, wall_angle: str,
                     trace: Trace, feedback: str = "", previous: Beta | None = None) -> dict:
    hooks = TraceHooks(trace)
    setter, critic = _with_model(SETTER, SETTER_THINKING), _with_model(CRITIC, CRITIC_THINKING)
    numbered = render_numbered(jpeg, holds)
    context = _route_context(holds, climber, color, wall_angle)
    deadline = time.monotonic() + BETA_DEADLINE

    def left() -> float:
        return deadline - time.monotonic()

    draft: Beta | None = None
    critique = ""
    best: Beta | None = None  # the latest draft that passed the rule checks
    best_issues: list[str] = []  # what the critic said about it
    drafts = 0
    for n in range(1, MAX_DRAFTS + 1):
        if draft is not None and left() < ROUND_SECONDS:
            trace.add({"kind": "result", "agent": "Setter", "text": "stopped revising to keep the wait short"})
            break
        trace.stage(f"Setter is writing draft {n}…" if n == 1 else f"Setter is revising (draft {n})…")
        try:
            result = await asyncio.wait_for(
                Runner.run(setter, _setter_input(context, numbered, previous, feedback, draft, critique), hooks=hooks),
                left(),
            )
        except TimeoutError:
            if draft is None:
                raise
            trace.add({"kind": "result", "agent": "Setter", "text": f"draft {n} ran out of time"})
            break
        beta = draft = result.final_output_as(Beta)
        drafts = n
        trace.add(_draft_event(n, beta))

        problems = check_beta(beta, holds)
        if problems:
            trace.add({"kind": "verdict", "by": "rules", "draft": n, "approved": False, "issues": problems})
            critique = "\n".join(f"- {p}" for p in problems)
            continue

        best = beta
        trace.stage(f"Critic is checking draft {n} against the wall…")
        try:
            result = await asyncio.wait_for(Runner.run(critic, _critic_input(context, numbered, beta), hooks=hooks),
                                            left())
        except TimeoutError:
            trace.add({"kind": "result", "agent": "Critic", "text": f"no verdict on draft {n} in time"})
            best_issues = ["The critic didn't finish its review in time. These moves passed the rule checks."]
            break
        verdict = result.final_output_as(CriticVerdict)
        trace.add({"kind": "verdict", "by": "critic", "draft": n, "approved": verdict.approved,
                   "issues": verdict.issues, "advice": verdict.advice})
        if verdict.approved:
            return {"beta": beta.model_dump(), "approved": True, "drafts": n, "warnings": []}
        best_issues = verdict.issues + ([f"Advice: {verdict.advice}"] if verdict.advice else [])
        critique = "\n".join(f"- {i}" for i in best_issues)

    assert draft is not None
    # Prefer a draft that passed the rules, even if the critic wasn't happy with it, over one that broke them.
    chosen = best or draft
    issues = check_beta(chosen, holds) or best_issues
    return {
        "beta": sanitize(chosen, holds).model_dump(),
        "approved": False,
        "drafts": drafts,
        "warnings": ["The critic still had concerns about this beta:", *issues],
    }
