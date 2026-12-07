"""The rule half of the critic: checks any climber could make without looking at the wall.

Each problem names its step so the Setter can fix it. These run before the model critic, because a draft
that uses a hold that doesn't exist isn't worth a model's time to review.
"""

from schemas import Beta, BetaStep, Hold

LIMBS = {"LH": "lh", "RH": "rh", "LF": "lf", "RF": "rf"}
HANDS = ("lh", "rh")
MAX_STEPS = 40
ALL_LIMB_MOVES = {"dyno"}  # the only technique where three or four limbs leave their holds at once


def position(step: BetaStep) -> dict[str, int | None]:
    return {limb: getattr(step, limb) for limb in LIMBS.values()}


def check_beta(beta: Beta, holds: list[Hold]) -> list[str]:
    by_id = {h.id: h for h in holds}
    starts = {h.id for h in holds if h.role == "start"}
    tops = {h.id for h in holds if h.role == "top"}
    problems: list[str] = []

    if not beta.steps:
        return ["The beta has no steps."]
    if len(beta.steps) > MAX_STEPS:
        problems.append(f"The beta has {len(beta.steps)} steps; keep it under {MAX_STEPS}.")
    if not 1 <= beta.crux_step <= len(beta.steps):
        problems.append(f"crux_step {beta.crux_step} is not one of the steps 1-{len(beta.steps)}.")

    for n, step in enumerate(beta.steps, 1):
        pos = position(step)
        for limb, hold_id in pos.items():
            if hold_id is None:
                continue
            if hold_id not in by_id:
                problems.append(f"Step {n}: {limb.upper()} is on hold #{hold_id}, which doesn't exist.")
            elif limb in HANDS and by_id[hold_id].role == "foot":
                problems.append(f"Step {n}: {limb.upper()} is on #{hold_id}, a foot-only hold.")
        if pos["lh"] is None and pos["rh"] is None and step.technique != "dyno":
            problems.append(f"Step {n}: both hands are off the wall.")

    first = position(beta.steps[0])
    if starts:
        hands_on = [first[h] for h in HANDS if first[h] is not None]
        if not hands_on or any(h not in starts for h in hands_on):
            problems.append(
                f"Step 1: both hands must start on the start hold(s) {sorted(starts)}, not {hands_on or 'nothing'}."
            )

    last = position(beta.steps[-1])
    if tops and not (last["lh"] in tops and last["rh"] in tops):
        problems.append(f"Last step: finish with both hands matched on the top hold {sorted(tops)}.")

    for n in range(2, len(beta.steps) + 1):
        before, step = position(beta.steps[n - 2]), beta.steps[n - 1]
        after = position(step)
        changed = {name for name, limb in LIMBS.items() if before[limb] != after[limb]}
        declared = set(step.moving)
        if not changed and not declared:
            problems.append(f"Step {n}: nothing moves. Merge it into the step before or after.")
        if missing := changed - declared:
            problems.append(f"Step {n}: {', '.join(sorted(missing))} changed hold but are not listed in moving.")
        if len(changed) > 2 and step.technique not in ALL_LIMB_MOVES:
            problems.append(
                f"Step {n}: {len(changed)} limbs move at once ({', '.join(sorted(changed))}). "
                "Split it into smaller moves, or mark it as a dyno if it really is one."
            )
    return problems


def sanitize(beta: Beta, holds: list[Hold]) -> Beta:
    """Last resort for a draft that never passed: blank out hold ids that don't exist so the page can draw it."""
    ids = {h.id for h in holds}
    steps = [
        s.model_copy(update={k: (v if v in ids else None) for k, v in position(s).items()})
        for s in beta.steps
    ]
    return beta.model_copy(update={"steps": steps})
