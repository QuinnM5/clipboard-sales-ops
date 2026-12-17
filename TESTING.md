# Test plan: keeping the pipeline sound in production

Two kinds of protection:

- **CI tests** (`pytest`, run on every push via `.github/workflows/tests.yml`) catch bugs before they ship.
- **Checks inside the daily job** catch bad data on the day it arrives. The job refuses to put proposals in the queue when a check fails.

No test touches the real CRM. Everything that writes runs against `FakeCRM`, an in-memory stand-in that applies the real API's rules (status must be Active / Inactive / Needs Review, the mutable-field allowlist, `name` required on create, 404 on an unknown ID) and records every call.

## 0. Tests for "nothing is written without an approved card" (ARCHITECTURE §0)

| Test | Checks |
|---|---|
| **Single write path** | static scan: `requests.post`/`.patch` (or any HTTP write) appears only in `crm_write.py`; `crm_write` is imported only by `apply.py`; `apply.apply` is called only from the app's Approve route |
| **Write client refuses without approval** | call `crm_write` directly with no `approved` record → raises `NotApproved`, `FakeCRM` sees zero calls |
| **Approval covers only what was shown** | approve a card, then tamper with its planned calls (different body or an extra field) → refused, zero calls |
| **One card, one approval** | approving card A in a facility group makes no calls for card B; B shows "waiting on A" |
| **No automatic retry** | approval fails → the daily job runs → zero write calls; the card is back in the queue |
| **Daily job and page loads are read-only** | full `run_daily.sh` plus GET on every app route → zero POST/PATCH |
| **No bulk approve** | the app has no route that approves more than one proposal per request |
| **Card shows every call** | for each proposal type, the rendered card contains every method, endpoint and JSON body (including note text) that `apply` sends |
| **Lookalike cards never write** | approve and reject a `POSSIBLE_MATCH` → zero CRM calls; only `state/match_overrides.json` changes |

## 1. Unit tests (pure functions, no network)

| Area | Cases |
|---|---|
| Address normalization | Boulevard/Blvd, Northwest/NW, Pk/Pike, "West Main Street" = "W Main St", punctuation, extra spaces, 9-digit zip → 5, a PO Box is **not** equal to a street address |
| Name normalization | case, `&` = `and`, punctuation and hyphens, a leading "The"; "Rehab and Nursing" ≠ "Rehabilitation & Nursing" (real rename) |
| Care-type map | every website label maps to a CRM value; an unknown label raises instead of passing through unmapped |
| `needs_chow` truth table | (rev>0, AR>0) → True; (rev>0, AR=0), (rev=0, AR>0), (0, 0) → False; edge cases: `None` or blank treated as 0, a negative AR (credit balance) → False, values sent as strings `"0"` / `"9500"` coerced correctly |
| Duplicate ranking | one test per rule, where only that rule separates two accounts; the full ordering on the Owosso, Monroe and Kettering fixtures |
| Proposal ID | same inputs → same ID; changing the account's *current* values doesn't change the ID; changing the values it would *write* does; key order and whitespace don't matter |
| Match evidence | address match alone = confident; a phone-only match needs the city or name to agree as well; name-only never matches (Amberly Manor OH vs CO, Carlisle PA vs New Carlisle OH) |

## 2. Scraper tests (saved HTML in `tests/fixtures/site/`)

- The saved site parses to exactly the 35 expected locations, **including Findlay** (linked only from the homepage).
- A location with several care offerings returns a list (Findlay, Erie).
- Following pagination: pages 1–3, no duplicates if a page links to itself.
- Broken markup: a missing Address block or an empty name raises `ScrapeError`; it never yields a half-filled row.
- Location count drops more than 20% vs the last run → the daily job stops before matching.
- Detail page returns 404 or 500 → retried, then that location is reported as failed rather than silently dropped. A failed location is **never** read as "gone from the website".

## 3. Golden regression test

`tests/golden/expected_queue.json` is the expected classification and proposal list for the frozen baseline in `raw/`, as in ARCHITECTURE.md §10. The test runs match + propose on `raw/` and compares the results exactly. Any change in output has to be deliberate: you update the golden file in the same commit and the diff shows up in review. This is the main protection against a "small" rule change quietly changing outcomes.

## 4. End-to-end tests against `FakeCRM`

| Test | Checks |
|---|---|
| **No write without approval** | the daily job (pull → scrape → match → propose) against `FakeCRM` makes **zero** POST/PATCH calls; every app page load (queue, card, evidence) makes zero writes |
| **Each proposal type writes exactly what's specified** | approve one of each type; compare the account field by field before and after |
| **Change of ownership leaves the old account untouched** | after `CHOW_NEW` / `CHOW_LINK`, the old account equals its snapshot in every field except `chow_current_account`: parent, name, note and status are all unchanged |
| **The change-of-ownership check is never bypassed** | an account with revenue and AR that needs a parent move can only produce a CHOW proposal; check that no proposal anywhere writes `parent_id` on such an account |
| **Re-run after approving** | run → approve all → run → **0** new proposals |
| **Re-run after rejecting** | run → reject all → run → **0** new proposals; still 0 after an unrelated field on those accounts changes |
| **Re-run after a change of ownership** | after `CHOW_NEW`, a second run proposes nothing for that facility: the old account isn't re-proposed for a move, and the new/old pair isn't flagged as duplicates |
| **Website change brings a decided item back** | reject a rename; change the website name in a fixture; the next run proposes the new name (new ID) |
| **Stale check** | create proposal → edit the account in `FakeCRM` → approve → status `STALE`, no write |
| **Crash in the middle of a change of ownership** | make the second PATCH fail → retry → still exactly **one** new account (the saved ID is reused) |
| **Partial failure** | duplicate proposal with a contact move: the contact move fails → status `PARTIAL`, retry finishes only the remaining step |
| **API failures** | 429/5xx → retry with backoff, up to 3 times; other 4xx → no retry, error shown on the card; 401 → the run stops with "token expired or invalid" |
| **Paging** | `FakeCRM` with 121 accounts at 50 per page → all 121 pulled; `total` in the response is checked against the rows received |
| **Duplicate guard** | two accounts at one address, the loser has revenue and AR → `CHOW_LINK`, never `DUPLICATE`; loser with revenue only → Needs Review, never Inactive |
| **Change-of-ownership link failed, next run** | `CHOW_NEW` creates the account, then the link fails → next run proposes the link again, and **never** marks the old billing account as a duplicate |
| **Money owed changes before approval** | propose `REPARENT` (AR = 0) → set AR to 500 in `FakeCRM` → approve → blocked `stale`, no `parent_id` write |
| **Blank financials** | `lifetime_revenue` = null → proposal blocked (`UnsafeFinancials`), never treated as 0 |
| **Failed approval comes back** | approve → API 500 on every retry → outcome `approved_failed` → next run proposes it again with the same ID |
| **Stable IDs across days** | run on day 1 and day 2 with identical data → identical IDs (no date in the hash) |
| **Kept account needs a change of ownership** | kept account's `CHOW_NEW` creates a new account → duplicates point at the **new** account |
| **Rejected move holds its group back** | reject the kept account's `REPARENT` → its `DUPLICATE` proposals are held, not applied |
| **Possible match** | approve → override saved, next run treats the two as matched; reject → override `none`, never asked again; neither writes to the CRM |
| **Flagged account comes back on the website** | Alliance flagged Needs Review → appears in a website fixture → matched to its existing account; no `CREATE` |
| **Zip typo** | website zip differs, street + city + state agree → strong match, no `CREATE` |
| **Double-click** | two concurrent approves on one `CREATE` → exactly one POST |
| **Baseline protected** | `pull.py` never writes into `raw/` |
| **Decision log survives crashes** | a run killed mid-write leaves `decisions.jsonl` readable (one JSON object per line, flushed after each write) |

## 5. Checks in every daily run (production)

The job stops with a non-zero exit code and **queues nothing** if any of these fail:

1. Every website location and every Bellhaven-parent account in this run's pull is classified exactly once (counts computed per run, never hardcoded).
2. At most one proposal per account per run, so two proposals can't make conflicting edits to the same record.
3. No proposal writes `parent_id` on an account where `needs_chow` is true.
4. No proposal writes any field other than `chow_current_account` on an old change-of-ownership account.
5. No proposal touches an account that is neither under Bellhaven nor at a Bellhaven website address (lookalikes only produce `POSSIBLE_MATCH`, which never writes).
7. No `DUPLICATE` proposal targets an account with `lifetime_revenue > 0`.
6. Proposal count is under a ceiling (default 40 in `config.py`). A sudden flood usually means a parser or matching regression, not a real-world change.

## 6. Checking after review (`verify.py`, against the live CRM)

- Every approved write shows up in a fresh pull. A missing write is reported with the proposal ID.
- Old change-of-ownership accounts match `raw/accounts.json` in every field except `chow_current_account`.
- Accounts marked duplicate point to accounts that exist and are Active.
- No Active account under Bellhaven is left without a matching website location unless it's in Needs Review.

## 7. Running it

```bash
pytest -q                     # unit, scraper, golden, end-to-end (no network)
python verify.py              # after review, against the live sandbox
```

CI: `.github/workflows/tests.yml` runs `pytest` on every push and pull request. The daily workflow runs the same production checks, and a failed check fails the workflow run, which emails the repo owner.
