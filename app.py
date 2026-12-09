"""Bouldering Beta: the web server.

Every agent endpoint streams NDJSON: one {"type": "trace"} line per step as it happens (the page shows
them as progress and in the "How this was made" panel), then a final {"type": "result"} or
{"type": "error"} line. {"type": "ping"} lines keep a quiet stream alive. The server keeps no sessions:
the page sends back whatever a step needs.
"""

import asyncio
import json
import logging
from collections.abc import Awaitable, Callable
from pathlib import Path

import uvicorn
from fastapi import FastAPI, File, Form, HTTPException, UploadFile
from fastapi.responses import FileResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field, ValidationError

import config  # noqa: F401 - loads .env and turns off OpenAI tracing before the agents import
import indoor
import outdoor
from holds import MAX_HOLDS, BadImage, prepare_image
from schemas import Beta, Climber, Hold, WallAngle
from tracing import Trace

HERE = Path(__file__).parent
STATIC = HERE / "static"
MAX_UPLOAD = 15 * 1024 * 1024
# A model call can leave the stream silent for 30 s or more. Proxies on the way may close a connection
# that carries no data for a while, so a silent stream sends a keep-alive line the page ignores.
HEARTBEAT = 10
PING = json.dumps({"type": "ping"}) + "\n"
COLORS = {"yellow", "green", "blue", "red", "pink", "purple", "orange", "black", "white", "grey", "teal", "brown"}

log = logging.getLogger("bouldering-beta")
app = FastAPI(title="Bouldering Beta")
app.mount("/static", StaticFiles(directory=STATIC), name="static")


class UserError(Exception):
    """A problem the climber can fix; its message goes to the page as is."""


def stream(job: Callable[[Trace], Awaitable[dict]]) -> StreamingResponse:
    queue: asyncio.Queue[dict | None] = asyncio.Queue()
    trace = Trace(emit=queue.put_nowait)

    async def run() -> None:
        try:
            result = await job(trace)
            queue.put_nowait({"type": "result", **result, "trace": trace.summary()})
        except UserError as e:
            queue.put_nowait({"type": "error", "message": str(e), "trace": trace.summary()})
        except TimeoutError:
            log.warning("agent run hit its deadline")
            queue.put_nowait({"type": "error", "message": "The model was unusually slow this time, so we stopped. "
                              "Please try again.", "trace": trace.summary()})
        except Exception:
            log.exception("agent run failed")
            queue.put_nowait({"type": "error", "message": "Something went wrong on our side. Please try again.",
                              "trace": trace.summary()})
        finally:
            queue.put_nowait(None)

    async def lines():
        task = asyncio.create_task(run())
        try:
            while True:
                try:
                    item = await asyncio.wait_for(queue.get(), HEARTBEAT)
                except TimeoutError:
                    yield PING
                    continue
                if item is None:
                    break
                yield json.dumps(item, ensure_ascii=False) + "\n"
        finally:
            if not task.done():  # the page went away: stop spending tokens
                task.cancel()

    return StreamingResponse(lines(), media_type="application/x-ndjson",
                             headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"})


async def read_photo(image: UploadFile) -> tuple[bytes, int, int]:
    data = await image.read()
    if len(data) > MAX_UPLOAD:
        raise HTTPException(413, "That photo is over 15 MB. Try a smaller one.")
    try:
        return prepare_image(data)
    except BadImage as e:
        raise HTTPException(400, str(e)) from e


def clean_color(color: str) -> str:
    color = color.strip().lower()
    if color not in COLORS:
        raise HTTPException(400, f"Pick a route color: {', '.join(sorted(COLORS))}.")
    return color


# --- Pages ---


@app.get("/", include_in_schema=False)
async def index() -> FileResponse:
    return FileResponse(STATIC / "index.html")


@app.get("/healthz")
async def healthz() -> dict:
    return {"ok": True}


@app.get("/api/samples")
async def samples() -> list[dict]:
    return json.loads((STATIC / "samples" / "samples.json").read_text(encoding="utf-8"))


# --- Indoor ---


@app.post("/api/indoor/holds")
async def find_holds(image: UploadFile = File(...), color: str = Form(...), taped: bool = Form(False)):
    jpeg, width, height = await read_photo(image)
    color = clean_color(color)

    async def job(trace: Trace) -> dict:
        found = await indoor.spot_holds(jpeg, color, taped, trace)
        return {**found, "width": width, "height": height}

    return stream(job)


class BetaRequest(BaseModel):
    holds: list[Hold] = Field(min_length=2, max_length=MAX_HOLDS)
    approved: bool = Field(description="True only after the climber reviewed and approved the holds")
    color: str
    wall_angle: WallAngle = "vertical"
    climber: Climber = Field(default_factory=lambda: Climber(height_cm=170, grade="", notes=""))
    feedback: str = Field("", max_length=500)
    previous: Beta | None = None


@app.post("/api/indoor/beta")
async def beta(image: UploadFile = File(...), request: str = Form(...)):
    try:
        req = BetaRequest.model_validate_json(request)
    except ValidationError as e:
        raise HTTPException(422, f"Bad request: {e.errors()[0]['msg']}") from e
    # Human in the loop: beta is only ever written for holds the climber has checked and approved.
    if not req.approved:
        raise HTTPException(409, "Review the holds and press Approve before asking for beta.")
    if len({h.id for h in req.holds}) != len(req.holds):
        raise HTTPException(422, "Two holds share an id.")
    if req.feedback and not req.previous:
        raise HTTPException(422, "Feedback needs the beta it is about.")
    jpeg, _, _ = await read_photo(image)
    color = clean_color(req.color)

    async def job(trace: Trace) -> dict:
        return await indoor.write_beta(jpeg, req.holds, req.climber, color, req.wall_angle, trace,
                                       feedback=req.feedback, previous=req.previous)

    return stream(job)


# --- Outdoor ---


class RouteRequest(BaseModel):
    query: str = Field(min_length=2, max_length=300)
    uuid: str | None = Field(None, max_length=64, description="An OpenBeta climb id the climber picked")


@app.post("/api/outdoor/route")
async def route(req: RouteRequest):
    async def job(trace: Trace) -> dict:
        return await outdoor.route_card(req.query, trace, uuid=req.uuid)

    return stream(job)


class AskRequest(BaseModel):
    question: str = Field(min_length=2, max_length=500)
    card: dict
    sources: list[dict] = Field(max_length=200)
    history: list[dict] = Field(default_factory=list, max_length=20)


@app.post("/api/outdoor/ask")
async def ask(req: AskRequest):
    async def job(trace: Trace) -> dict:
        return await outdoor.follow_up(req.question, req.card, req.sources, req.history, trace)

    return stream(job)


if __name__ == "__main__":
    uvicorn.run(app, host="127.0.0.1", port=8080)
