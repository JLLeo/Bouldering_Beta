"""OpenBeta lookups and climb-name matching.

OpenBeta (https://openbeta.io) is an open climbing database with a public GraphQL API. It has no search by
climb name, so we search areas by name, gather the climbs up to three levels below each match, and rank
them by how close their names are to what the climber typed. Its route descriptions are mostly empty, so
it gives us the skeleton (which climb, where, what kind, who first climbed it) and the web gives the rest.
"""

import re
import unicodedata
from dataclasses import asdict, dataclass, field
from difflib import SequenceMatcher

import httpx

API = "https://api.openbeta.io/"
CLIMB_PAGE = "https://openbeta.io/climbs/{uuid}"
TIMEOUT = 10  # per attempt; outdoor.py gives the whole lookup 25 s
MIN_SCORE = 0.62  # below this, a name is not the climb the user meant
MAX_CANDIDATES = 5

CLIMB_FIELDS = """
  uuid name fa length
  grades { yds vscale french font uiaa ewbank wi }
  type { trad sport bouldering alpine aid mixed ice snow tr deepwatersolo }
  pathTokens
  metadata { lat lng }
"""
AREA_QUERY = (
    """
query($m: String!) {
  areas(filter: { area_name: { match: $m } }, limit: 6) {
    uuid area_name pathTokens metadata { lat lng }
    climbs { %(c)s }
    children {
      pathTokens metadata { lat lng }
      climbs { %(c)s }
      children { pathTokens metadata { lat lng } climbs { %(c)s } }
    }
  }
}"""
    % {"c": CLIMB_FIELDS}
)
CLIMB_QUERY = "query($u: ID) { climb(uuid: $u) { %s parent { metadata { lat lng } } } }" % CLIMB_FIELDS


@dataclass
class Candidate:
    uuid: str
    name: str
    path: list[str]
    grade: str
    types: list[str]
    fa: str
    length_m: int | None
    lat: float | None
    lng: float | None
    score: float = 0.0
    url: str = field(init=False)

    def __post_init__(self) -> None:
        self.url = CLIMB_PAGE.format(uuid=self.uuid)

    @property
    def where(self) -> str:
        """The area path without the country, e.g. 'California > Yosemite NP > … > El Capitan'."""
        return " > ".join(self.path[1:-1]) if len(self.path) > 2 else " > ".join(self.path)

    def to_dict(self) -> dict:
        return {**asdict(self), "where": self.where}


def normalize(name: str) -> str:
    name = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode().lower()
    name = re.sub(r"[^a-z0-9 ]+", " ", name)
    name = re.sub(r"^(the|a|an) ", "", name.strip())
    return re.sub(r"\s+", " ", name).strip()


def name_score(query: str, name: str) -> float:
    q, n = normalize(query), normalize(name)
    if not q or not n:
        return 0.0
    if q == n:
        return 1.0
    score = SequenceMatcher(None, q, n).ratio()
    if q in n or n in q:  # "nose" vs "the nose", "midnight lightning" vs "midnight lightning sds"
        score = max(score, 0.85 * min(len(q), len(n)) / max(len(q), len(n)) + 0.15)
    return round(score, 3)


def area_bonus(path: list[str], area_hint: str) -> float:
    """Up to 0.15 for every word of the area hint that appears in the climb's area path."""
    words = [w for w in normalize(area_hint).split() if len(w) > 2]
    if not words:
        return 0.0
    haystack = normalize(" ".join(path))
    return 0.15 * sum(w in haystack for w in words) / len(words)


def grade_text(grades: dict | None) -> str:
    if not grades:
        return ""
    for key in ("yds", "vscale", "font", "french", "uiaa", "ewbank", "wi"):
        if grades.get(key):
            return str(grades[key])
    return ""


def climb_types(t: dict | None) -> list[str]:
    return [k for k, v in (t or {}).items() if v]


def _candidate(climb: dict, fallback: dict | None, area_path: list[str] | None = None) -> Candidate:
    meta = climb.get("metadata") or {}
    lat, lng = meta.get("lat"), meta.get("lng")
    if lat is None and fallback:
        lat, lng = fallback.get("lat"), fallback.get("lng")
    length = climb.get("length")
    # A climb's own pathTokens, when present, stop at its area; the climb name always goes last.
    path = list(climb.get("pathTokens") or area_path or [])
    if not path or path[-1] != climb["name"]:
        path.append(climb["name"])
    return Candidate(
        uuid=climb["uuid"],
        name=climb["name"],
        path=path,
        grade=grade_text(climb.get("grades")),
        types=climb_types(climb.get("type")),
        fa=(climb.get("fa") or "").strip(),
        length_m=length if isinstance(length, int) and length > 0 else None,
        lat=lat,
        lng=lng,
    )


def flatten(areas: list[dict]) -> list[Candidate]:
    """Every climb in the matched areas and the two levels of sub-areas below them, deduplicated."""
    found: dict[str, Candidate] = {}

    def walk(area: dict, depth: int, parent_meta: dict | None) -> None:
        meta = area.get("metadata") or parent_meta
        for climb in area.get("climbs") or []:
            c = _candidate(climb, meta, area.get("pathTokens"))
            # OpenBeta has some duplicate entries: same name in the same area under two ids.
            found.setdefault(f"{normalize(c.name)}|{c.where}", c)
        if depth < 2:
            for child in area.get("children") or []:
                walk(child, depth + 1, meta)

    for area in areas:
        walk(area, 0, None)
    return list(found.values())


def rank(candidates: list[Candidate], climb_name: str, area_hint: str) -> list[Candidate]:
    unique: dict[str, Candidate] = {}
    for c in candidates:  # the same climb can come back from two area searches
        unique.setdefault(f"{normalize(c.name)}|{c.where}", c)
    for c in unique.values():
        c.score = round(name_score(climb_name, c.name) + area_bonus(c.path, area_hint), 3)
    good = [c for c in unique.values() if name_score(climb_name, c.name) >= MIN_SCORE]
    return sorted(good, key=lambda c: c.score, reverse=True)[:MAX_CANDIDATES]


async def _post(client: httpx.AsyncClient, query: str, variables: dict) -> dict:
    try:
        r = await client.post(API, json={"query": query, "variables": variables}, timeout=TIMEOUT)
        r.raise_for_status()
    except (httpx.TransportError, httpx.HTTPStatusError) as e:
        # The API now and then answers 502 or times out; a second try usually works.
        if isinstance(e, httpx.HTTPStatusError) and e.response.status_code < 500:
            raise
        r = await client.post(API, json={"query": query, "variables": variables}, timeout=TIMEOUT)
        r.raise_for_status()
    body = r.json()
    if body.get("errors"):
        raise RuntimeError(body["errors"][0].get("message", "OpenBeta error"))
    return body["data"]


def area_queries(climb_name: str, area_hint: str) -> list[str]:
    """Area names to try, most specific first: 'El Capitan, Yosemite' -> ['El Capitan', 'Yosemite']."""
    parts = [p.strip() for p in re.split(r"[,/;]| in | at | on ", area_hint) if len(p.strip()) > 2]
    parts.append(climb_name)  # some boulders and crags share their name with their area
    seen: list[str] = []
    for p in parts:
        if p.lower() not in (s.lower() for s in seen):
            seen.append(p)
    return seen[:4]


async def find_climb(climb_name: str, area_hint: str) -> list[Candidate]:
    """Best matches for a climb name, using the area hint to narrow the search. Empty if none is close."""
    async with httpx.AsyncClient() as client:
        pool: list[Candidate] = []
        for area in area_queries(climb_name, area_hint):
            data = await _post(client, AREA_QUERY, {"m": area})
            pool.extend(flatten(data.get("areas") or []))
            ranked = rank(pool, climb_name, area_hint)
            if ranked and normalize(ranked[0].name) == normalize(climb_name):
                return ranked
        return rank(pool, climb_name, area_hint)


async def get_climb(uuid: str) -> Candidate | None:
    async with httpx.AsyncClient() as client:
        data = await _post(client, CLIMB_QUERY, {"u": uuid})
    climb = data.get("climb")
    if not climb:
        return None
    return _candidate(climb, (climb.get("parent") or {}).get("metadata"))
