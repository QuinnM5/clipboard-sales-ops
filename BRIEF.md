# Clipboard Sales Ops — Bellhaven exercise

Bellhaven Senior Living = fictional senior care operator. Communities listed on their website.
CRM sandbox via API: ~120 accounts, some stale / duplicated / mislabeled.

- Website: https://analyst-assessment-production.up.railway.app
- CRM API base: https://analyst-assessment-production.up.railway.app/api/v1
- API docs: https://analyst-assessment-production.up.railway.app/api/docs
- CRM browser is read only; all changes go through the API.
- Token is personal, maps to an isolated CRM copy. Stored in .env (BH_TOKEN), not in this file.

## Baseline snapshot (2026-12-17, read only, nothing changed yet)
- raw/accounts.json (121), raw/contacts.json (67), raw/openapi.json
- raw/website_communities.json: 35 community pages (directory lists 34; Findlay only linked from homepage, which says "35 communities")
- Website: Bellhaven acquired Harborview Care Group (2025) and some Cedar Trail communities (2026)
- API: GET/POST/PATCH accounts and contacts; account fields include parent_id, status, chow_current_account, duplicate_of_account, note
- pull.py re-pulls the CRM: `set -a; source .env; set +a; python3 pull.py`
