import io

import pytest
from PIL import Image

from holds import BadImage, number_holds, prepare_image, render_numbered
from schemas import Hold, SpottedHold


def spot(x, y, role="hand", type_="jug"):
    return SpottedHold(x=x, y=y, type=type_, role=role)


def jpeg(w=800, h=600):
    buf = io.BytesIO()
    Image.new("RGB", (w, h), (90, 120, 160)).save(buf, "JPEG")
    return buf.getvalue()


def test_numbers_bottom_to_top_then_left_to_right():
    holds = number_holds([spot(500, 100, "top"), spot(700, 900), spot(300, 900, "start"), spot(400, 500)])
    assert [(h.id, h.x, h.y) for h in holds] == [(1, 300, 900), (2, 700, 900), (3, 400, 500), (4, 500, 100)]
    assert holds[0].role == "start" and holds[-1].role == "top"


def test_drops_duplicates_and_clamps():
    holds = number_holds([spot(500, 500), spot(505, 503), spot(1200, -40)])
    assert len(holds) == 2
    assert {(h.x, h.y) for h in holds} == {(500, 500), (1000, 0)}


def test_prepare_image_shrinks_and_rejects_garbage():
    data, w, h = prepare_image(jpeg(3200, 2400))
    assert (w, h) == (1600, 1200)
    assert Image.open(io.BytesIO(data)).format == "JPEG"
    with pytest.raises(BadImage):
        prepare_image(b"not an image")


def test_render_numbered_keeps_size():
    holds = [Hold(id=1, x=100, y=900, type="jug", role="start"), Hold(id=2, x=500, y=100, type="jug", role="top")]
    out = Image.open(io.BytesIO(render_numbered(jpeg(), holds)))
    assert out.size == (800, 600)
