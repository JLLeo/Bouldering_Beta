"""Structured outputs: every model reply in this app is one of these Pydantic models, never free text.

Coordinates are normalized to 0-1000 on both axes with y first, the convention Gemini is trained on for
pointing at things in images. (0, 0) is the top-left corner of the image.
"""

from typing import Literal

from pydantic import BaseModel, Field

# --- Indoor: holds ---

HoldType = Literal["jug", "crimp", "sloper", "pinch", "pocket", "volume", "foot_chip"]
HoldRole = Literal["hand", "start", "top", "foot"]
WallAngle = Literal["slab", "vertical", "overhang", "roof", "mixed"]


class SpottedHold(BaseModel):
    """One hold as the Hold Spotter reports it, before code numbers it."""

    y: int = Field(description="Vertical center of the hold: 0 = top edge of the image, 1000 = bottom edge")
    x: int = Field(description="Horizontal center of the hold: 0 = left edge, 1000 = right edge")
    type: HoldType
    role: HoldRole = Field(
        description="start = a start hold (lowest hand holds, often tagged); top = the finishing hold; "
        "foot = too small or placed for feet only; hand = every other hold"
    )


class HoldSpotting(BaseModel):
    is_climbing_wall: bool = Field(description="False if the photo is not an indoor climbing wall")
    route_found: bool = Field(description="False if no holds of the requested route are visible")
    wall_angle: WallAngle
    holds: list[SpottedHold]
    notes: str = Field(description="One sentence about the route, or why it could not be found")


class Hold(BaseModel):
    """A numbered hold. Ids run from 1 at the bottom of the wall upward and never change after detection."""

    id: int
    x: int
    y: int
    type: HoldType
    role: HoldRole


# --- Indoor: beta ---

Limb = Literal["LH", "RH", "LF", "RF"]
Technique = Literal[
    "start", "reach", "cross", "match", "high_step", "rockover", "heel_hook", "toe_hook", "flag",
    "drop_knee", "lock_off", "deadpoint", "dyno", "mantle", "smear", "foot_swap", "bump", "top_out",
]


class BetaStep(BaseModel):
    """The climber's position after one move: which hold each limb is on."""

    lh: int | None = Field(description="Hold id under the left hand, or null if the left hand is off the wall")
    rh: int | None = Field(description="Hold id under the right hand, or null if off the wall")
    lf: int | None = Field(description="Hold id under the left foot, or null if smearing, flagging or cutting loose")
    rf: int | None = Field(description="Hold id under the right foot, or null if smearing, flagging or cutting loose")
    moving: list[Limb] = Field(description="Limbs that moved to reach this position. Empty for the start position")
    technique: Technique
    instruction: str = Field(description="One imperative sentence: what to do in this move")
    tip: str = Field(description="One short body-position cue: hips, center of gravity, arm and leg tension")


class Beta(BaseModel):
    strategy: str = Field(description="Two sentences at most: how to climb this route as a whole")
    crux_step: int = Field(description="Number of the hardest step, counting the start position as step 1")
    crux: str = Field(description="Why that step is hard and the key to doing it")
    steps: list[BetaStep] = Field(description="Step 1 is the start position; the last step matches the top hold")


class CriticVerdict(BaseModel):
    approved: bool
    issues: list[str] = Field(description="Each issue names its step number. Empty if approved")
    advice: str = Field(description="What the setter should change. Empty if approved")


class Climber(BaseModel):
    height_cm: int = Field(170, ge=100, le=230)
    grade: str = Field("", max_length=12, description="The route's grade if known, e.g. V3")
    notes: str = Field("", max_length=500)


# --- Outdoor ---

ClimbType = Literal[
    "boulder", "sport", "trad", "multi_pitch_sport", "multi_pitch_trad", "big_wall", "alpine", "ice_mixed", "other"
]


class Cited(BaseModel):
    """A piece of text and the ids of the sources that support it. Code drops ids it never handed out."""

    text: str
    sources: list[int] = Field(description="Ids of sources ([S3] -> 3) that support this text; empty if none do")


class Pitch(BaseModel):
    number: int
    grade: str
    length: str = Field(description="For example '35 m / 115 ft', or '' if unknown")
    description: str
    features: list[str] = Field(description="Named features on this pitch, e.g. 'King Swing'. May be empty")
    sources: list[int]


class Conflict(BaseModel):
    field: str = Field(description="Which fact disagrees, e.g. 'grade'")
    openbeta: str = Field(description="What OpenBeta says")
    web: str = Field(description="What the web sources say")
    note: str = Field(description="Which to trust and why, in one sentence")


class RouteCard(BaseModel):
    name: str
    location: str = Field(description="Crag, area and region, e.g. 'El Capitan, Yosemite Valley, California'")
    climb_type: ClimbType
    grade: Cited
    length: Cited
    pitch_count: int | None
    first_ascent: Cited
    season: Cited
    overview: Cited
    getting_there: list[Cited] = Field(
        description="In order: where to park or start the hike, the approach, and how to find the start of the climb"
    )
    pitches: list[Pitch] = Field(description="One entry per pitch for multi-pitch routes. Empty for boulders")
    line: Cited | None = Field(description="Boulders and single pitches: the line, key moves and the landing. Else null")
    gear: list[Cited]
    descent: Cited
    hazards: list[Cited]
    conflicts: list[Conflict]


class FollowUp(BaseModel):
    answer: str = Field(description="The answer, citing sources inline as [S3]")
    sources: list[int]
