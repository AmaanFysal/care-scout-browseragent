# CareScout

[![DOI](https://zenodo.org/badge/DOI/10.5281/zenodo.24784894.svg)](https://doi.org/10.5281/zenodo.24784894)

A goal-driven browser agent. Given a goal in plain English, it uses the CQC
"Find care services" website to search, filter and open profiles until it has
found the care homes asked for. It returns structured JSON. Answers are graded
against the CQC Syndication API, which the agent itself never uses.

```
Find 5 care homes within 10 miles of Watford rated Good or Outstanding by CQC.
```

![Replay of a live run on the Watford goal: the agent searches, opens profiles, records 5 homes and skips 2](docs/carescout-watford.gif)

A replay of a live run, built from the run's per-step screenshots: 16 steps in 44 seconds.

**Paper:** [CareScout: A Goal-Driven Browser Agent for Finding Rated Care Homes on the CQC Register](https://doi.org/10.5281/zenodo.24784894)
(Zenodo preprint, DOI 10.5281/zenodo.24784894). Source in [docs/paper](docs/paper).

## Setup

```bash
uv sync
uv run playwright install chromium
cp .env.example .env   # add ANTHROPIC_API_KEY, and CQC_API_KEY for grading
```

A CQC API key is free from the [CQC developer portal](https://api-portal.service.cqc.org.uk)
(subscribe to the Syndication product).

## Usage

```bash
uv run carescout run "Find 3 care homes rated Outstanding within 15 miles of Reading" --headed
uv run carescout eval                       # all goals in evals/goals.json
uv run carescout eval --goal watford-5-good # one goal
uv run carescout regrade runs/<run-dir> watford-5-good
uv run streamlit run app/streamlit_app.py   # Run, Replay and Eval tabs
uv run pytest
```

Each run is saved to `runs/<timestamp>-<goal>/`:
- `steps.jsonl`: one record per step
- `step_NNN.jpg`: one screenshot per step
- `result.json`: the final result

Eval results go to `evals/results/<timestamp>/` (`results.json`, `summary.md`).

## How it works

**Loop** ([agent.py](src/carescout/agent.py)): observe, think, act, check, one action
per model turn, written directly on the Claude Messages API:
- Model: `claude-opus-5-5` with adaptive thinking. A summary of the reasoning is kept for replay.
- Prompt caching is on.
- The API's context editing clears old observations once the conversation passes 60k tokens.

**Observation** ([browser.py](src/carescout/browser.py)): the URL, notices, a scratchpad
of homes recorded and skipped, and the page text. Every visible interactive element
gets a numbered ref, and the model acts on refs rather than CSS selectors.
Screenshots are saved every step. They are sent to the model only with `--screenshots`.

**Actions** ([tools.py](src/carescout/tools.py)): `navigate`, `click`, `type`, `select`,
`scroll`, `back`, `extract`, `skip`, `done`. All are strict, schema-validated tools.
`extract` is checked by Pydantic ([models.py](src/carescout/models.py)) before a home is
recorded. The final result is built from these records, not from free text.

**Guardrails:**

| Situation | Behaviour |
|---|---|
| Cookie banner | Dismissed on observe, by rejecting or by saving preferences with optional cookies off. Never by accepting. |
| Element not found | Error returned with a fresh observation. |
| Loop | The same action on the same page: a warning at 3 repeats, the run ends at 5 ([guardrails.py](src/carescout/guardrails.py)). |
| Leaving cqc.org.uk | Blocked, and the browser goes back. |
| 403 page | Two in a row end the run as "blocked by site". |
| Step limit (default 60) | Returns the homes found so far, marked incomplete. |

**Grading** ([evals/](src/carescout/evals)): each returned home is looked up by its
location ID in the CQC API and checked on two levels:
- **Criteria:** registered, a care home, a rating that meets the goal, within the radius, plus home type and specialism when the goal asks.
- **Fields:** name, rating, report date and distance, compared with the API.

Distance is measured from the town centre (postcodes.io), with a 0.5 mile tolerance.
A task succeeds when it has enough valid homes and none invalid. Failures are grouped by reason.

## Eval results

The full goal set (12 goals), run on 2 and 3 December 2026 with `claude-opus-5-5` at medium
effort and no screenshots sent to the model. One run per goal, graded against the live CQC API.

| Goal | Success | Valid / required | Field accuracy | Steps | Time | Cost |
|---|---|---|---|---|---|---|
| watford-5-good | yes | 5/5 | 100% | 16 | 43s | $0.41 |
| reading-3-outstanding | yes | 3/3 | 100% | 15 | 48s | $0.40 |
| leeds-10-good | yes | 10/10 | 100% | 27 | 86s | $1.00 |
| bristol-5-nursing | yes | 5/5 | 85% | 22 | 72s | $0.73 |
| norwich-3-dementia | yes | 3/3 | 100% | 16 | 52s | $0.55 |
| exeter-5-residential | yes | 5/5 | 100% | 17 | 53s | $0.56 |
| york-3-good | yes | 3/3 | 100% | 12 | 39s | $0.31 |
| brighton-5-outstanding-25 | yes | 5/5 | 100% | 16 | 48s | $0.42 |
| leicester-10-good | yes | 10/10 | 100% | 22 | 59s | $1.82 |
| luton-3-ri | yes | 3/3 | 100% | 19 | 47s | $0.93 |
| cambridge-5-8mi | yes | 5/5 | 80% | 16 | 50s | $0.44 |
| bath-5-nursing-dementia | yes | 5/5 | 100% | 23 | 80s | $0.80 |

- **Tasks:** 12 of 12 succeeded. All 62 homes returned meet their goal's criteria.
- **Fields:** 231 of 238 field checks pass (97%). Name, rating and report date are 100%
  correct. The 7 misses are all distances in Bristol and Cambridge (see Known gaps).
- **Per goal:** 18.4 steps and 56 seconds on average, about 514k input tokens (almost all
  from the prompt cache) and 2.7k output tokens.
- **Cost:** $8.36 for the set, $0.70 per goal on average ($0.31 to $1.82), at list prices.

Costs are computed from each run's token usage. Outside the goal set, a Wandsworth run
(5 homes within 10 miles, Good or Outstanding) also scored 5/5 with 100% field accuracy.

## Notes on the CQC API

Checked against live responses:
- **Auth:** the current API (`api.service.cqc.org.uk`) uses the
  `Ocp-Apim-Subscription-Key` header. It rejects the old `partnerCode` query parameter
  with a 400.
- **Two places for ratings:** homes assessed under CQC's newer single assessment
  framework have `currentRatings: null`, and their rating is in
  `assessment[].ratings.asgRatings[]`. The grader takes the newest of the two
  ([cqc_api.py](src/carescout/evals/cqc_api.py)).
- **Report date, not inspection date:** profile pages show "Report published", not an
  inspection date, so the output field is `report_published`. It is graded against the
  latest of `lastReport.publicationDate` and the assessment's published date. A later
  report can leave the rating unchanged, so `currentRatings.overall.reportDate` can be
  older than what the page shows.
- **Home type:** `gacServiceTypes[].description` holds "Care home service with/without
  nursing", and `name` holds "Nursing homes" or "Residential homes".
- **One home, two listings:** a home can appear under two location IDs after a change of
  provider, with both registered and rated.
- **Rating capitalisation:** `currentRatings` writes "Requires improvement" but
  `asgRatings` writes "Requires Improvement". The grader normalises both to the site's form.

## Known gaps

- **robots.txt:** CQC's robots.txt disallows `/search/`, which is where search results live.
  The agent runs one user-directed session at a time, with a 1.5s pause between actions.
- **Distance centre:** the CQC centre point for distances isn't published, so the grader uses
  the postcodes.io town centre with a 0.5 mile tolerance. In the four towns checked (Leeds,
  Leicester, Bristol, Cambridge), the agent's distances fit one centre point to within 0.05
  miles, so the agent reads them consistently. That point is 0.07 to 0.84 miles from the
  postcodes.io centre: 0.59 in Bristol and 0.84 in Cambridge, which causes all 7 distance
  misses.
