"""The web layer, with the agents replaced by stubs: no model calls."""

import asyncio
import io
import json

import pytest
from fastapi.testclient import TestClient
from PIL import Image

import app as app_module

client = TestClient(app_module.app)


def photo() -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (640, 480), (80, 100, 140)).save(buf, "JPEG")
    return buf.getvalue()


HOLDS = [
    {"id": 1, "x": 500, "y": 800, "type": "jug", "role": "start"},
    {"id": 2, "x": 500, "y": 200, "type": "jug", "role": "top"},
]


def lines(response) -> list[dict]:
    return [json.loads(line) for line in response.text.splitlines() if line.strip()]


def test_index_and_samples():
    assert "Bouldering Beta" in client.get("/").text
    samples = client.get("/api/samples").json()
    assert len(samples) == 3 and all(s["license"] for s in samples)
    for s in samples:
        assert client.get(s["file"]).status_code == 200


def test_beta_requires_approval():
    """Human in the loop: the server refuses to write beta for holds nobody approved."""
    req = {"holds": HOLDS, "approved": False, "color": "yellow"}
    r = client.post("/api/indoor/beta", files={"image": ("w.jpg", photo(), "image/jpeg")},
                    data={"request": json.dumps(req)})
    assert r.status_code == 409


def test_beta_streams_result(monkeypatch):
    async def fake_write_beta(jpeg, holds, climber, color, wall_angle, trace, feedback="", previous=None):
        trace.stage("Setter is writing draft 1…")
        return {"beta": {"steps": []}, "approved": True, "drafts": 1, "warnings": [], "seen": [h.id for h in holds]}

    monkeypatch.setattr(app_module.indoor, "write_beta", fake_write_beta)
    req = {"holds": HOLDS, "approved": True, "color": "Yellow", "climber": {"height_cm": 160}}
    r = client.post("/api/indoor/beta", files={"image": ("w.jpg", photo(), "image/jpeg")},
                    data={"request": json.dumps(req)})
    msgs = lines(r)
    assert msgs[0]["type"] == "trace" and msgs[0]["event"]["kind"] == "stage"
    assert msgs[-1]["type"] == "result" and msgs[-1]["seen"] == [1, 2]
    assert "totals" in msgs[-1]["trace"]


@pytest.mark.parametrize("color,status", [("magenta-ish", 400)])
def test_holds_rejects_unknown_color(color, status):
    r = client.post("/api/indoor/holds", files={"image": ("w.jpg", photo(), "image/jpeg")}, data={"color": color})
    assert r.status_code == status


def test_holds_rejects_non_image():
    r = client.post("/api/indoor/holds", files={"image": ("w.txt", b"hello", "text/plain")}, data={"color": "yellow"})
    assert r.status_code == 400


def test_quiet_streams_send_keepalive_pings(monkeypatch):
    monkeypatch.setattr(app_module, "HEARTBEAT", 0.05)

    async def slow_route_card(query, trace, uuid=None):
        await asyncio.sleep(0.3)  # a long model call: nothing to report meanwhile
        return {"card": {}, "matched": None, "alternatives": [], "sources": [], "warnings": []}

    monkeypatch.setattr(app_module.outdoor, "route_card", slow_route_card)
    msgs = lines(client.post("/api/outdoor/route", json={"query": "The Nose"}))
    assert any(m["type"] == "ping" for m in msgs)
    assert msgs[-1]["type"] == "result"


def test_errors_stream_as_error_lines(monkeypatch):
    async def broken(*args, **kwargs):
        raise RuntimeError("boom")

    monkeypatch.setattr(app_module.outdoor, "route_card", broken)
    msgs = lines(client.post("/api/outdoor/route", json={"query": "The Nose"}))
    assert msgs[-1]["type"] == "error" and "boom" not in msgs[-1]["message"]
