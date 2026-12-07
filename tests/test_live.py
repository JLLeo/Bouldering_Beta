"""Smoke tests against the real services. They cost a few cents; run with: uv run pytest -m live"""

from pathlib import Path

import pytest

import indoor
import openbeta
from holds import prepare_image
from tracing import Trace

pytestmark = pytest.mark.live
SAMPLE = Path(__file__).parent.parent / "static" / "samples" / "bouldering-project-yellow.jpg"


async def test_spotter_finds_the_yellow_route():
    jpeg, _, _ = prepare_image(SAMPLE.read_bytes())
    found = await indoor.spot_holds(jpeg, "yellow", False, Trace())
    assert len(found["holds"]) >= 8
    assert any(h["role"] == "top" for h in found["holds"])


async def test_openbeta_matches_the_nose_in_yosemite():
    best = (await openbeta.find_climb("The Nose", "El Capitan, Yosemite"))[0]
    assert best.name == "The Nose" and "Yosemite" in best.where
