# Clipboard Sales Ops: Bellhaven CRM reconciliation

Reconciles a CRM sandbox (~120 accounts, some stale, duplicated or mislabeled) against the website of **Bellhaven Senior Living, a fictional operator built for this exercise**. All data in this repo comes from that fictional sandbox. The personal API token is never committed.

**Rule above all others:** nothing is written to the CRM unless a person approves a card in the review app that shows exactly what will be sent.

- Plan and decisions: [ARCHITECTURE.md](ARCHITECTURE.md)
- Write-up: [WRITEUP.md](WRITEUP.md) (three parts, half page; detail in [docs/DETAILS.md](docs/DETAILS.md))
- Test plan: [TESTING.md](TESTING.md)

## Run it

```bash
cp .env.example .env                 # add your BH_TOKEN
uv venv -p 3.12 .venv && uv pip install -p .venv/bin/python -r requirements.txt

./run_daily.sh                       # read-only: pull CRM → crawl website → match → propose
BH_REVIEWER="Your Name" .venv/bin/python app.py    # review app at http://localhost:5050
.venv/bin/python verify.py           # after review: confirm approved writes landed
.venv/bin/python -m pytest -q tests  # offline tests (in-memory fake CRM)
```

Port 5050 because macOS's AirPlay Receiver uses 5000.

## Layout

| File | Role |
|---|---|
| `config.py` | Every rule in one place: name equivalences, street abbreviations, care-type map, thresholds |
| `scrape.py` | Crawls the website and extracts each location |
| `pull.py`, `crm_read.py` | Read-only CRM pull into `out/` |
| `match.py` | Links locations to accounts (address first; name-only lookalikes never linked automatically) |
| `propose.py` | Classifies, applies the SOP, builds cards, checks safety rules |
| `app.py`, `templates/` | Review app |
| `apply.py`, `crm_write.py` | The only write path, gated on a human approval |
| `state/decisions.jsonl` | Append-only decision log (makes re-runs safe) |
| `verify.py` | Post-review check against the live CRM |
| `run_daily.sh`, `deploy/crontab.txt`, `.github/workflows/` | Daily schedule and CI |
| `raw/` | Frozen baseline snapshot (never overwritten) |
| `out/` | Latest run: locations, CRM pull, classification, cards |
