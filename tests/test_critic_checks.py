from critic_checks import check_beta, sanitize
from schemas import Beta, BetaStep, Hold

HOLDS = [
    Hold(id=1, x=400, y=950, type="foot_chip", role="foot"),
    Hold(id=2, x=600, y=950, type="foot_chip", role="foot"),
    Hold(id=3, x=500, y=700, type="jug", role="start"),
    Hold(id=4, x=400, y=450, type="crimp", role="hand"),
    Hold(id=5, x=600, y=300, type="sloper", role="hand"),
    Hold(id=6, x=500, y=100, type="jug", role="top"),
]


def step(lh, rh, lf, rf, moving=(), technique="reach"):
    return BetaStep(lh=lh, rh=rh, lf=lf, rf=rf, moving=list(moving), technique=technique, instruction="x", tip="y")


def beta(*steps, crux=2):
    return Beta(strategy="s", crux_step=crux, crux="c", steps=list(steps))


GOOD = beta(
    step(3, 3, 1, 2, technique="start"),
    step(4, 3, 1, 2, ["LH"]),
    step(4, 5, 1, 2, ["RH"]),
    step(6, 5, 1, 2, ["LH"]),
    step(6, 6, 1, 2, ["RH"], technique="match"),
)


def test_good_beta_passes():
    assert check_beta(GOOD, HOLDS) == []


def test_unknown_hold_and_hand_on_foot_hold():
    b = beta(step(3, 3, 1, 2, technique="start"), step(9, 3, 1, 2, ["LH"]), step(9, 1, 1, 2, ["RH"]),
             step(6, 6, 1, 2, ["LH", "RH"]))
    problems = check_beta(b, HOLDS)
    assert any("#9, which doesn't exist" in p for p in problems)
    assert any("foot-only" in p for p in problems)


def test_must_start_on_start_and_finish_matched_on_top():
    b = beta(step(4, 3, 1, 2, technique="start"), step(6, 3, 1, 2, ["LH"]))
    problems = check_beta(b, HOLDS)
    assert any(p.startswith("Step 1") for p in problems)
    assert any(p.startswith("Last step") for p in problems)


def test_moves_must_be_declared_and_small():
    b = beta(step(3, 3, 1, 2, technique="start"), step(4, 5, 1, 2, ["LH"]), step(6, 6, 4, 5, ["LH", "RH"]))
    problems = check_beta(b, HOLDS)
    assert any("RH changed hold but" in p for p in problems)
    assert any("4 limbs move at once" in p for p in problems)


def test_dyno_may_move_everything_and_nothing_moving_is_flagged():
    b = beta(step(3, 3, 1, 2, technique="start"), step(3, 3, 1, 2), step(6, 6, 4, 5, ["LH", "RH", "LF", "RF"], "dyno"))
    problems = check_beta(b, HOLDS)
    assert any("nothing moves" in p for p in problems)
    assert not any("limbs move at once" in p for p in problems)


def test_bad_crux_step():
    assert any("crux_step" in p for p in check_beta(GOOD.model_copy(update={"crux_step": 9}), HOLDS))


def test_sanitize_blanks_unknown_ids():
    b = beta(step(3, 99, 1, 2, technique="start"))
    assert sanitize(b, HOLDS).steps[0].rh is None
