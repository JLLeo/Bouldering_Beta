"""Web search through Gemini's Grounding with Google Search, with numbered sources.

Grounding is a built-in Gemini tool, and it doesn't mix with function tools in one request through LiteLLM,
so the Researcher's web_search tool calls the google-genai SDK directly. Every web page a search grounds
on gets a source id in the run's SourceRegistry, and the answer comes back with [S3]-style tags where the
grounding metadata says a sentence is supported. Models can only cite ids the registry handed out; code
drops any other id before the page sees it.
"""

import asyncio
import time
from dataclasses import asdict, dataclass
from functools import lru_cache
from urllib.parse import urlparse

import httpx
from google import genai
from google.genai import types

import config
from tracing import Trace

SEARCH_PROMPT = """Use Google Search to answer one question about a climbing route. Run at most three searches.
Answer only what the question asks, with specific facts (numbers, names, landmarks), in at most {words} words.
Say plainly what you could not find. Do not guess.

Question: {question}"""
# Without limits, one broad question ran 45 searches (14 USD per 1,000) and took over a minute.
MAX_WORDS = 400  # enough for a pitch-by-pitch list of a big wall
# Searches usually take 10-17 s, but now and then one stalls for minutes. Give up on an attempt after
# SEARCH_TIMEOUT seconds and try once more.
SEARCH_TIMEOUT = 30
SEARCH_ATTEMPTS = 2
THINKING = types.ThinkingConfig(thinking_level=types.ThinkingLevel.LOW)


@dataclass
class Source:
    id: int
    title: str
    url: str
    domain: str


class SourceRegistry:
    """Every source one request has seen, numbered from 1 in the order they appear."""

    def __init__(self, seed: list[dict] | None = None) -> None:
        self._by_url: dict[str, Source] = {}
        for s in seed or []:
            self._by_url[s["url"]] = Source(int(s["id"]), s["title"], s["url"], s.get("domain") or domain(s["url"]))

    def add(self, title: str, url: str) -> int:
        if url not in self._by_url:
            next_id = max((s.id for s in self._by_url.values()), default=0) + 1
            self._by_url[url] = Source(next_id, title or domain(url), url, domain(url))
        return self._by_url[url].id

    def ids(self) -> set[int]:
        return {s.id for s in self._by_url.values()}

    def list(self) -> list[dict]:
        return [asdict(s) for s in sorted(self._by_url.values(), key=lambda s: s.id)]


def domain(url: str) -> str:
    return urlparse(url).netloc.removeprefix("www.")


@lru_cache(maxsize=1)
def client() -> genai.Client:
    return genai.Client(vertexai=True, project=config.project_id(), location=config.VERTEX_LOCATION)


async def resolve(urls: list[str]) -> list[str]:
    """Grounding returns redirect links; follow one hop to show readers the real page."""

    async def one(c: httpx.AsyncClient, url: str) -> str:
        try:
            r = await c.get(url, follow_redirects=False, timeout=5)
            return r.headers.get("location") or url
        except httpx.HTTPError:
            return url

    async with httpx.AsyncClient() as c:
        return list(await asyncio.gather(*(one(c, u) for u in urls)))


def insert_markers(text: str, supports: list[tuple[int, list[int]]]) -> str:
    """Insert [S#] tags after each supported segment. Grounding indexes segments by UTF-8 byte offset."""
    data = text.encode("utf-8")
    for end, ids in sorted(supports, key=lambda s: s[0], reverse=True):
        if ids and 0 <= end <= len(data):
            tag = "".join(f"[S{i}]" for i in sorted(set(ids)))
            data = data[:end] + tag.encode() + data[end:]
    return data.decode("utf-8", errors="ignore")


async def grounded_search(question: str, registry: SourceRegistry, trace: Trace) -> str:
    started = time.monotonic()
    response = None
    for attempt in range(1, SEARCH_ATTEMPTS + 1):
        try:
            response = await asyncio.wait_for(
                client().aio.models.generate_content(
                    model=config.SEARCH_MODEL_NAME,
                    contents=SEARCH_PROMPT.format(question=question, words=MAX_WORDS),
                    config=types.GenerateContentConfig(
                        tools=[types.Tool(google_search=types.GoogleSearch())], thinking_config=THINKING
                    ),
                ),
                SEARCH_TIMEOUT,
            )
            break
        except TimeoutError:
            trace.add({"kind": "search", "query": question, "sources": [], "error": f"attempt {attempt} timed out"})
    if response is None:
        return "The search timed out. Answer from what you have."
    text = response.text or ""
    meta = response.candidates[0].grounding_metadata if response.candidates else None
    chunks = [c for c in (meta.grounding_chunks or [])] if meta else []
    urls = await resolve([c.web.uri if c.web and c.web.uri else "" for c in chunks])
    chunk_ids = [registry.add((c.web.title if c.web else "") or "", url) if url else 0 for c, url in zip(chunks, urls)]
    supports = []
    for s in (meta.grounding_supports or []) if meta else []:
        ids = [chunk_ids[i] for i in (s.grounding_chunk_indices or []) if i < len(chunk_ids) and chunk_ids[i]]
        if s.segment and s.segment.end_index is not None:
            supports.append((s.segment.end_index, ids))

    usage = response.usage_metadata
    trace.llm(
        "Web Search",
        config.SEARCH_MODEL_NAME,
        (usage.prompt_token_count or 0) + (usage.tool_use_prompt_token_count or 0) if usage else 0,
        (usage.candidates_token_count or 0) + (usage.thoughts_token_count or 0) if usage else 0,
        time.monotonic() - started,
        searches=len(meta.web_search_queries or []) if meta else 0,
    )
    trace.add({"kind": "search", "query": question, "sources": sorted(set(i for i in chunk_ids if i))})

    if not text:
        return "The search found nothing."
    cited = sorted(set(i for i in chunk_ids if i))
    listing = "\n".join(f"[S{s['id']}] {s['title']} ({s['domain']})" for s in registry.list() if s["id"] in cited)
    return f"{insert_markers(text, supports)}\n\nSources:\n{listing}" if listing else insert_markers(text, supports)
