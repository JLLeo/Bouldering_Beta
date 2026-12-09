# Bouldering Beta

An agent for climbers who train in the gym and are starting to climb outside.

- **Indoor:** upload a photo of a gym wall and pick the route's color. The agent numbers the route's holds on the photo. You correct them and approve, and it writes step-by-step beta for your height. A critic checks the beta before you see it.
- **Outdoor:** name a climb. The agent finds it in OpenBeta, researches it on the web and returns the approach, the start, the pitches, gear, descent and hazards, with a source for each fact.

**Live app:** https://bouldering-beta-git-223203913181.us-east1.run.app (sign in with a Columbia account)

## Tasks to try

### 1. Photo to beta

1. On the **Indoor** tab, under **Try a sample**, click **Yellow on the blue wall**.
2. Wait about 20 seconds. The route's holds appear, numbered from the bottom: `S` start, `T` top, `F` foot only. You can drag a hold, or click one to change its role in the panel on the right.
3. Click **Approve holds & write beta**.

**You should see**, after 30–90 seconds: a plan, the crux and 8–15 steps. Badges on the photo mark each hand and foot (`LH`, `RH`, `LF`, `RF`) and arrows show what moved. Use **→** or **▶** to step through. **✓ Checked by the critic** means the critic approved the beta; if time ran out first, a note lists its concerns instead. **How this was made** (top right) shows each draft and verdict.

### 2. Rewrite from feedback

1. After task 1, under **Not working for you?**, type `I'm 160 cm and can't reach from 5 to 8` and click **Rewrite the beta**.

**You should see**, after 30 seconds to 2 minutes: new beta that gets from hold 5 to hold 8 another way, for example through an intermediate hold or a higher foot. **How this was made** shows the new drafts and why any were rejected.

### 3. Plan The Nose

1. Click the **Outdoor** tab, then the example **The Nose on El Capitan**.
2. Wait 1–3 minutes. The progress panel lists the OpenBeta lookup and the web searches.
3. Under **Ask a follow-up**, type `How do I descend?`.

**You should see:**
- a **Matched in OpenBeta** bar for The Nose on El Capitan;
- a card with the grade, length, approach from El Capitan Meadow, pitches with features such as the Stovelegs and the King Swing, gear, the East Ledges descent and hazards, each with numbered source chips;
- a **Sources disagree on grade** note: OpenBeta lists 5.9, the web gives 5.9 C2 (aid) or 5.14a (free);
- a map with a pin and a pitch topo;
- a cited answer to the follow-up.

## Concepts

| Concept | Group | File |
|---|---|---|
| Structured output | Tools and Harnesses | [schemas.py](schemas.py), used as `output_type` in [indoor.py](indoor.py) and [outdoor.py](outdoor.py) |
| Human-in-the-loop approval | Tools and Harnesses | [static/js/indoor.js](static/js/indoor.js) (edit and approve the holds); [app.py](app.py) `beta()` refuses unapproved holds with a 409 |
| Generator/Critic | Multi-Agent | [indoor.py](indoor.py) `write_beta`, with rule checks in [critic_checks.py](critic_checks.py) |
| Agent-as-tool-call | Multi-Agent | [outdoor.py](outdoor.py) `researcher_tool`: the Researcher agent is a tool of the Guide agent |
