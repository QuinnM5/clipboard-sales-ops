# Bellhaven CRM reconciliation

[![tests](https://github.com/QuinnM5/clipboard-sales-ops/actions/workflows/tests.yml/badge.svg)](https://github.com/QuinnM5/clipboard-sales-ops/actions/workflows/tests.yml)

Analyst exercise: reconcile a CRM sandbox (121 accounts, some stale, duplicated or mislabeled) against the website of Bellhaven Senior Living, a fictional senior care operator built for the exercise. All data here comes from that fictional sandbox; the personal API token is never committed.

The pipeline crawls the website, matches each community to CRM accounts, and turns every proposed fix into a review card. **Nothing is written to the CRM unless a reviewer approves a card showing the exact API calls.** It runs daily, and decided cards are never proposed again.

## Where to start

| If you want | Read |
|---|---|
| The half-page write-up (matching, AI use, next steps) | [WRITEUP.md](WRITEUP.md) |
| What happened to the CRM, and why each decision was made | [docs/DETAILS.md](docs/DETAILS.md) |
| The design, the rules, and each decision mapped to the brief | [ARCHITECTURE.md](ARCHITECTURE.md) (§0 governing rule, §5 the SOP, §11 decisions) |
| The test plan | [TESTING.md](TESTING.md) |
| The assignment as given | [BRIEF.md](BRIEF.md) |
| Every review decision, with reviewer and API responses | [state/decisions.jsonl](state/decisions.jsonl) |

## Result

Review completed 2026-12-17: 31 cards, 29 approved and 2 rejected. `verify.py` re-read the live CRM and found every approved write.

| Website vs CRM | Before review ([raw/](raw/)) | After review ([out/](out/)) |
|---|---|---|
| Confident match, nothing to change | 12 | 35 |
| Match that needs a fix | 19 | 0 |
| On the website, no CRM account | 4 | 0 |
| Under Bellhaven, not on the website | 3 | 3 (settled: 1 linked to its buyer, 2 Needs Review) |

How the billing SOP played out:

| Facility | Revenue / AR | Outcome |
|---|---|---|
| Bellhaven of Marietta, Bellhaven of Tiffin (Cedar Trail) | $51,250 / $3,800 and $84,000 / $12,400 | Old accounts untouched; new Bellhaven accounts created; `chow_current_account` on the old ones points to the new |
| Bellhaven of Sandusky (Bellhaven, not on the website) | $130,000 / $5,200 | Old account untouched; `chow_current_account` points to the existing Millstone Care of Sandusky at the same address |
| Bellhaven Crossings of Lima (Harborview), Bellhaven Meadows of Findlay (no parent) | $47,000 / $0 and $22,000 / $0 | No AR, so moved to Bellhaven directly |

The first three decisions (approve Marietta, reject the Union Square lookalike, approve Lima) were made on camera in the demo video. The other 28 were applied by Claude at my direction from a checklist I approved beforehand; the log records them with reviewer "Claude (for Quinn)".

## Run it

```bash
cp .env.example .env                 # add your BH_TOKEN
uv venv -p 3.12 .venv && uv pip install -p .venv/bin/python -r requirements.txt

./run_daily.sh                       # read-only: pull CRM → crawl website → match → propose
BH_REVIEWER="Your Name" .venv/bin/python app.py    # review app at http://localhost:5050
.venv/bin/python verify.py           # after review: confirm approved writes landed
.venv/bin/python -m pytest -q tests  # 71 offline tests against an in-memory fake CRM
.venv/bin/python tests/simulate.py   # rehearsal: the real app on a simulated CRM, port 5051
```

The app uses port 5050 because macOS's AirPlay Receiver takes 5000. The schedule is a local cron entry ([deploy/crontab.txt](deploy/crontab.txt)); [.github/workflows/daily.yml](.github/workflows/daily.yml) is the documented GitHub Actions alternative, not enabled.

## How the code is laid out

| File | Role |
|---|---|
| [config.py](config.py) | Every rule in one place: street abbreviations, name equivalences, care-type map, thresholds |
| [scrape.py](scrape.py) | Crawls the site, including pages linked only from the homepage, and fails loudly on markup it can't parse |
| [pull.py](pull.py), [crm_read.py](crm_read.py) | Read-only CRM pull into `out/` |
| [match.py](match.py) | Links locations to accounts: street+zip or street+city+state, then exact name in the same city. Name-only lookalikes are never linked automatically |
| [propose.py](propose.py) | Classifies, applies the SOP, builds cards, and refuses to queue anything that breaks a safety rule |
| [app.py](app.py), [templates/](templates/) | Review app: overview, classification, queue, card detail, activity log |
| [apply.py](apply.py), [crm_write.py](crm_write.py) | The only write path. `crm_write` refuses any call without a current human approval of exactly those calls |
| [state.py](state.py), [state/](state/) | Append-only decision log and reviewer match overrides; this is what makes re-runs safe |
| [verify.py](verify.py) | Post-review check against the live CRM |
| [tests/](tests/) | Unit, scraper, golden-queue and end-to-end tests, plus the rehearsal harness |
| [raw/](raw/) | Frozen "before" snapshot of the CRM and website (never overwritten) |
| [out/](out/) | Latest run (after the review) |
