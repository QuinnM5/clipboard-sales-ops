# Clipboard Sales Ops: Bellhaven CRM exercise

Analyst exercise: reconcile a CRM sandbox (~120 accounts, some stale, duplicated or mislabeled) against the website of Bellhaven Senior Living, a fictional senior care operator.

- Website: https://analyst-assessment-production.up.railway.app
- API docs: https://analyst-assessment-production.up.railway.app/api/docs

## Setup

```bash
cp .env.example .env   # add your personal token
set -a; source .env; set +a
python3 pull.py        # snapshots accounts and contacts into raw/
```

The token is personal and is never committed (`.env` is git-ignored).

## Layout

- `BRIEF.md`: exercise brief and working notes
- `pull.py`: pulls every account and contact from the CRM API
- `raw/`: snapshots (CRM JSON, API spec, website pages, parsed `website_communities.json`)
