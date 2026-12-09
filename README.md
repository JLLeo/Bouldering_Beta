# Bouldering Beta

**Indoor beta from a photo. Outdoor routes from a name.**

Bouldering Beta is a climbing coach for people who train in the gym and are starting to climb outside.

- **Indoor.** Upload a photo of a gym wall and pick the route's color. The agent finds the route's holds and numbers them on the photo. You fix anything it got wrong and approve. It then writes beta, the sequence of moves, for your height. A critic checks the beta before you see it, and a stepper shows each move with every hand and foot marked on the wall. If a move doesn't work for you, say so and it rewrites the beta.
- **Outdoor.** Name a climb, from a boulder to a big wall like The Nose on El Capitan. The agent matches it in [OpenBeta](https://openbeta.io), researches it on the web, and builds a route card: where to park, the approach, how to find the start, the route pitch by pitch, gear, descent and hazards. It also shows a map and a topo. Every fact links to its source, and facts without one are marked unverified.

It runs on `gemini-3.5-flash` through Vertex AI, with the OpenAI Agents SDK and LiteLLM.

**Live app:** https://bouldering-beta-git-223203913181.us-east1.run.app (Columbia accounts only)

Author: Jinbo Li (`jl7239`).

## Try it: three tasks

Each task takes between 20 seconds and 3 minutes. The **How this was made** button (top right) shows every model call, tool call and critic verdict of the last run, with tokens and cost.

### 1. Indoor: from photo to beta

1. Open the app. It starts on the **Indoor** tab.
2. Under **Try a sample**, click **Yellow on the blue wall**.
3. Wait about 15 seconds. The photo shows the yellow route's holds, numbered from the bottom up. `S` marks the start hold, `T` the top hold and `F` the foot-only holds.
4. Drag any hold to move it. Click a hold, then use the panel on the right to change its role or type, or to delete it. Click empty wall to add a hold.
5. Click **Approve holds & write beta**.

**Expected:** after about 30–75 seconds you see a plan, the crux, and step 1 of about 8–14 steps. Badges on the photo show where each hand and foot is (`LH`, `RH`, `LF`, `RF`), and arrows show which limbs moved. Use **→**, the arrow keys or **▶** to step through. A green tag shows that the critic checked the beta. **How this was made** lists the Setter's drafts and the critic's verdicts.

### 2. Indoor: tell the coach what doesn't work

1. Finish task 1.
2. In **Not working for you?**, type `I'm 160 cm and can't reach from 5 to 8`, then click **Rewrite the beta**. This takes 30 seconds to 2 minutes, depending on how many drafts the critic sends back.

**Expected:** new beta that gets from hold 5 to hold 8 another way, for example through an intermediate hold or a higher foot. **How this was made** shows the new drafts and verdicts, including any draft the rule checks or the critic rejected and why.

### 3. Outdoor: plan The Nose

1. Click the **Outdoor** tab.
2. Click the example **The Nose on El Capitan**, or type it and click **Plan it**.
3. Wait 1–3 minutes: a 31-pitch big wall is the slowest case. The progress panel shows the Guide calling `find_climb` and `research`, and each web search the Researchers run.
4. When the card appears, type `How do I descend?` under **Ask a follow-up**.

**Expected:**
- A "Matched in OpenBeta" bar for The Nose (California › Yosemite › … › El Capitan).
- A big-wall card: grade, length, about 31 pitches, the approach from El Capitan Meadow, the pitches with features such as the Stovelegs, Boot Flake and King Swing, gear, the East Ledges descent and hazards.
- A "Sources disagree on grade" warning: OpenBeta lists 5.9, while the web gives 5.9 C2 (aid) or 5.14a (free).
- Numbered source chips on every fact.
- A terrain map with a pin, and a pitch topo.
- A cited answer to the follow-up question.

## How it works

```mermaid
flowchart LR
  subgraph Indoor
    P[Photo + color] --> S[Hold Spotter<br/>structured HoldSpotting]
    S --> H{Climber reviews holds<br/>drag · add · delete · roles}
    H -- Approve --> G[Setter<br/>structured Beta]
    G --> R[Rule checks<br/>critic_checks.py]
    R -- problems --> G
    R -- pass --> C[Critic<br/>structured CriticVerdict]
    C -- rejected --> G
    C -- approved --> B[Stepper on the photo]
    B -- feedback --> G
  end
  subgraph Outdoor
    Q[Climb name] --> GU[Guide<br/>structured RouteCard]
    GU -- tool --> OB[find_climb<br/>OpenBeta GraphQL]
    GU -- agent as tool, in parallel --> RS[Researcher ×N]
    RS -- tool --> WS[web_search<br/>Gemini + Google Search grounding]
    GU --> K[Code keeps only real source ids] --> CARD[Card · map · topo · sources]
  end
```

| Agent | Model input | Output | Code |
|---|---|---|---|
| Hold Spotter | Photo, route color | `HoldSpotting`: each hold's point (0–1000, y first), type, role | [indoor.py](indoor.py) |
| Setter | Photo with numbered holds, hold list, climber, critic notes or feedback | `Beta`: a position for every limb at every step | [indoor.py](indoor.py) |
| Critic | Same photo, hold list, the draft | `CriticVerdict`: approve, or issues by step | [indoor.py](indoor.py) |
| Guide | The climber's request | Calls `find_climb` and `research`, then returns a `RouteCard` | [outdoor.py](outdoor.py) |
| Researcher | One question from the Guide | Notes with `[S#]` source tags | [outdoor.py](outdoor.py) |
| Writer | Only if the Guide runs out of time: the OpenBeta lookup and research notes so far | `RouteCard` | [outdoor.py](outdoor.py) |
| Web Search | One query | Grounded answer; its pages become numbered sources | [search.py](search.py) |

A few design points:

- **Numbered holds on the photo.** Code draws the holds on the photo, circled and numbered ([holds.py](holds.py) `render_numbered`), before the Setter and Critic see it. The models then refer to holds by number instead of matching coordinates in their heads. Hold numbers are given once, bottom to top, and never change.
- **The server keeps no state.** Every request carries what it needs, such as the photo, the approved holds and the previous beta, so any Cloud Run instance can serve it. Each request streams progress as NDJSON ([app.py](app.py)).
- **Budgets in code.** The Guide gets one round of research (4 calls), and a failed call counts too. The Researchers share 6 web searches per card. Each search stops after 30 seconds and retries once. Without these caps, one card for The Nose took 5 minutes, ran 101 searches and cost $2.
- **Deadlines in code.** Gemini calls sometimes stall, so every request has a deadline. If the beta loop runs short of time, it returns the best draft so far and says what the critic still flagged. If the Guide's run passes 140 seconds, a Writer agent builds the card from the research gathered so far. Tests with scripted fake models check both paths ([tests/test_deadlines.py](tests/test_deadlines.py)).
- **Sources can't be invented.** Every web page a search grounds on gets an id in a per-request registry ([search.py](search.py)). After the Guide answers, `keep_known_sources` ([outdoor.py](outdoor.py)) drops any id the registry never handed out, and the page shows facts without a source as unverified.

## Concepts used

| Concept | Group | Where |
|---|---|---|
| **Structured output** | Tools and Harnesses | Every model reply is a Pydantic model in [schemas.py](schemas.py): `HoldSpotting`, `Beta`, `CriticVerdict`, `RouteCard`, `FollowUp`. Used as `output_type` in [indoor.py](indoor.py) and [outdoor.py](outdoor.py). Hold positions come back as normalized points that the page draws. |
| **Human-in-the-loop approval** | Tools and Harnesses | The "Check the holds" step in [static/js/indoor.js](static/js/indoor.js) (`wireOverlay`, `wireEditor`, `approve`). The server refuses to write beta for holds that weren't approved: [app.py](app.py) `beta()` returns 409 unless `approved` is true. Tested in [tests/test_api.py](tests/test_api.py). |
| **Generator/Critic** | Multi-Agent | [indoor.py](indoor.py) `write_beta`: the Setter drafts, then [critic_checks.py](critic_checks.py) runs hard rules and the Critic agent judges the draft against the photo. Rejected drafts go back with reasons, up to 3 drafts in all. |
| **Agent-as-tool-call** | Multi-Agent | [outdoor.py](outdoor.py) `researcher_tool`: the Researcher agent is given to the Guide with `Agent.as_tool()`, next to the `find_climb` function tool. The Guide calls it several times in one turn, and the SDK runs those calls in parallel. |

## Data and credits

- **OpenBeta** ([api.openbeta.io](https://api.openbeta.io)): open climbing data. Used for climb matching, area paths, location, first ascent and grade. Its route descriptions are mostly empty, so route content comes from the web.
- **Grounding with Google Search** on Vertex AI: web research with source links.
- **Sample photos** from Wikimedia Commons, shown with credits in the app:
  - [Bouldering Project 06](https://commons.wikimedia.org/wiki/File:Bouldering_Project_(old_University_National_Bank)_06_-_ground_floor_climbing_walls.jpg) and [07](https://commons.wikimedia.org/wiki/File:Bouldering_Project_(old_University_National_Bank)_07_-_ground_floor_climbing_walls.jpg) by Joe Mabel, CC BY-SA 4.0.
  - [Bouldering hall Atoll Achensee](https://commons.wikimedia.org/wiki/File:Bouldering_hall_Atoll_Achensee.jpg) by ArticCynda, CC BY-SA 4.0.
- **Maps:** © OpenStreetMap contributors and OpenTopoMap (CC-BY-SA), drawn with Leaflet.

## Run it locally

You need [uv](https://docs.astral.sh/uv/) and Google Cloud credentials with Vertex AI enabled (`gcloud auth application-default login`).

```bash
uv sync
echo GOOGLE_CLOUD_PROJECT=your-project-id > .env
uv run python app.py            # http://127.0.0.1:8080
```

Optional environment variables:

| Variable | Default | What it sets |
|---|---|---|
| `MODEL` | `gemini-3.5-flash` | Every agent's model |
| `DETECT_MODEL` | same as `MODEL` | The Hold Spotter's model |
| `SEARCH_MODEL` | same as `MODEL` | The model that runs grounded searches |
| `VERTEX_LOCATION` | `global` | The Vertex AI location |

## Tests and eval

```bash
uv run pytest            # 29 offline tests: hold numbering, rule checks, OpenBeta matching, sources, API, deadlines
uv run ruff check .
```

[eval/run_eval.py](eval/run_eval.py) scores the indoor pipeline against gold labels. To make one, fix the holds on the "Check the holds" step, click **Export labels**, and save the file in `eval/gold/`. The script then reports:

- hold-detection precision and recall within 3% of the photo's longest side;
- whether the start and top holds were found;
- with `--beta`: whether the critic approved, how many drafts it took, and how many drafts were rejected;
- tokens, cost and time.

```bash
uv run python eval/run_eval.py --k 3 --beta
```

## Deployment

Cloud Run with continuous deployment from GitHub: every push to `main` builds with Google Cloud buildpacks (build context `/`). The [Procfile](Procfile) sets the entrypoint:

```text
uvicorn app:app --host 0.0.0.0 --port $PORT
```

On Cloud Run, the app finds the GCP project from the metadata server, so `GOOGLE_CLOUD_PROJECT` is optional there. The service account needs the Vertex AI User role. Set the request timeout to 600 seconds: an outdoor card for a big wall can take two minutes. The server keeps no state, so it can scale to any number of instances.
