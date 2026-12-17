# Architecture: Bellhaven CRM reconciliation

The design document, written and validated before the build. Decisions are in §11, the governing rule in §0, and the outcome of the review in [docs/DETAILS.md](docs/DETAILS.md).

Status: **plan v3, all decisions locked**. §0 (nothing written without an approved card; when in doubt, propose Needs Review) governs everything.

## 1. Goal and the source-of-truth rule

Make the CRM's Bellhaven hierarchy match the operator's website, and leave a reviewable trail of how every change was decided.

| Question | Source of truth |
|---|---|
| Does a location exist and belong to Bellhaven? Name, street, city, state, zip, care offerings | **Website** |
| Account identity, billing history (`lifetime_revenue`, `outstanding_ar`), contacts | **CRM** |

Phone numbers are **not used for matching and never written** (D6). They're shown on cards for reference only.

## 0. The rule above all others: nothing is written without an approved card

**No change of any kind reaches the CRM unless a human has approved a card showing that exact change.** This covers every POST and PATCH: field fixes, parent moves, notes, status changes, duplicates, both steps of a change of ownership, new accounts, retries and resumes. There are no exceptions: no auto-approve, no bulk "approve all", no write from the daily job, setup scripts or tests against the live sandbox.

How the code enforces it (enforcement, not convention):
1. **One write path.** Only `crm_write.py` can send POST/PATCH. It's imported only by `apply.py`, and `apply.apply()` is called only from the app's Approve handler (a POST route). A CI test scans the code and fails if POST/PATCH appears anywhere else.
2. **Approval check inside the write client.** `crm_write` refuses any call unless `state/decisions.jsonl` holds an `approved` record for that proposal ID, written by the Approve handler seconds earlier with the reviewer's name. The calls must also be exactly the ones listed on the card the reviewer saw (compared by hash).
3. **The card shows every call.** Method, endpoint and the exact JSON body for each step, including the literal note text. What the reviewer sees is what gets sent.
4. **One card, one approval.** Approving a card never applies another card. Dependent cards (e.g. duplicates waiting on their kept account's move) show "waiting on <card>" and need their own approval once unblocked.
5. **Retries are human too.** A failed, partial or stale approval comes back as a card on the next run. Resuming it needs a new click. The daily job never retries a write.
6. **Lookalike cards** (`POSSIBLE_MATCH`) write nothing to the CRM. Approving one only records a local match override, and any resulting change arrives as a new card on the next run.
7. **Setup has no CRM writes either.** Field names come from the API's own validation messages (mutable-field list, required `name`, status values). The first approved card confirms them live; there is no test write.
8. **When in doubt, propose Needs Review.** If the evidence doesn't settle a question, the card proposes status Needs Review with a note explaining what's uncertain, and a person decides. The pipeline never concludes Inactive, a parent change or a new account from ambiguous evidence. Covers: under Bellhaven but missing from the website with no buyer found; a duplicate copy that has billing history; name-only lookalikes (POSSIBLE_MATCH card); blank or unreadable billing figures (blocked card).

## 2. Pipeline

```
scrape.py ─► match.py ─► propose.py ─► app.py (review) ─► apply.py ─► state/decisions.jsonl
 website     website ↔ CRM  proposals vs     approve /        API writes     ▲
 locations   + 4-way class  current CRM      reject           (on approve)   │
     └──────────── daily job runs scrape → match → propose only ──────────────┘
```

| Stage | Output (git-tracked under `out/`) |
|---|---|
| `scrape.py` | `out/locations.json`: one row per website location |
| `pull.py` | `out/crm_accounts.json`, `out/crm_contacts.json` (a fresh pull every run; **never writes to `raw/`**, the frozen baseline) |
| `match.py` | `out/classification.csv`: one row per location **and** per Bellhaven-parent account (gap 1) |
| `propose.py` | `out/proposals.json`: undecided proposals only |
| `app.py` | Review UI; approve calls `apply.py` |
| `verify.py` | Re-pulls the CRM after review and checks that every approved write landed |

`run_daily.sh` = pull → scrape → match → propose. **It never writes to the CRM.**

## 3. Scraper

- Crawls the site instead of reading only the directory: starts at `/` and `/communities`, follows `?page=N` and every `/communities/<slug>` link found anywhere. **Bellhaven Meadows of Findlay is linked only from the homepage**, and the directory says "34 listed" while the homepage says 35.
- Parses each detail page: name, street, city, state, zip, care offerings (list), plus administrator and phone as evidence.
- Fails loudly if a detail page doesn't parse, or if the location count drops more than 20% from the last run (protects against a site redesign wiping out the data).

## 4. Matching and classification (gap 1)

**Normalization (`config.py`)**: lowercase, strip punctuation, map street suffixes and directions (Boulevard→blvd, Northwest→nw, Pk→pike, West→w…), 5-digit zip. Care types: Memory Support→Memory Care, Short-Term Rehabilitation & Nursing→Skilled Nursing, Assisted Living→Assisted Living.

**Candidate evidence, strongest first**
1. Normalized street + zip equal, **or** normalized street + city + state equal → strong (the second key stops a zip typo from causing a duplicate account)
2. Same name (after config.NAME_EQUIVALENTS) + same city + state → medium (rescues Ashtabula's PO Box). **Phone is not a match key (D6)**; it's shown on cards as reference only
3. Name similarity → weak; **never enough to match on its own**. Name-only lookalikes (Amberly Manor in Colorado Springs CO, "New Carlisle" vs Carlisle PA) are shown as *ruled-out* evidence.

**Accounts already resolved (gap 4)**: an account with `duplicate_of_account` set, or with `chow_current_account` set, or with status Needs Review and our `[auto-reconcile]` note tag. They **stay in the candidate pool for matching**, so a flagged account that comes back on the website matches its existing record instead of triggering a duplicate CREATE. They just aren't proposed again. Accounts paired by `chow_current_account` are never proposed as duplicates of each other.

**Lookalikes**: a name-only candidate in the same city or zip as a website location (Union Square Senior Living `001GNU41AVXZRLLJ9P` vs Bellhaven at Union Square; Amberly Manor CO vs Hudson OH) produces a `POSSIBLE_MATCH` card (§5).

**Match overrides**: `state/match_overrides.json` maps location slug → account ID, or slug → `"none"`. A reviewer's POSSIBLE_MATCH decision writes here, and the matcher applies overrides before scoring.

**Classification (`out/classification.csv`)**, matching the brief's categories:

Two separate columns: **`match_confidence`** (how sure the link is) and **`class`** (whether anything needs to change).

`match_confidence`: `high` (street+zip or street+city+state), `medium` (same name + same city + state), `low` (name-only lookalike → `POSSIBLE_MATCH` card, never linked automatically).

| Class | Meaning |
|---|---|
| `MATCH_OK` | The brief's "confident match": linked, and **nothing** to write |
| `MATCH_NEEDS_FIX` | Linked, and at least one fix is proposed. Sub-types (one or more): `parent`, `chow`, `name_outdated`, `name_variant`, `address`, `care_type`, `duplicate`. Rule: if the pipeline would write anything, it's here, and it goes through human approval |
| `NO_CRM_ACCOUNT` | On the website, no CRM account at its address or with its name in its city |
| `NOT_ON_WEBSITE` | Under the Bellhaven parent, no website location matches. Sub-reasons: `SOLD` (another operator's account at the same address) or `UNKNOWN` |

**Completeness check (gap 8)**: every website location and every Bellhaven-parent account in *this run's* pull must appear exactly once, or the run fails. Counts are computed each run, never hardcoded (they change as approvals land).

**Differences are checked on normalized values (gap 6)**: "Logan Boulevard" vs "Logan Blvd" is not a proposal; a PO Box vs a street address is.

## 5. Proposals and exactly what each one writes

| Type | Trigger | API writes on approval |
|---|---|---|
| `UPDATE` | Matched account under the correct parent with substantive differences in name / street / city / state / zip / care type | `PATCH` changed fields + note |
| `REPARENT` | Needs a parent move **and** the change-of-ownership check says no | `PATCH parent_id` (+ any `UPDATE` fields) + note |
| `CHOW_NEW` | Needs a parent move **and** the change-of-ownership check says yes, no account under the correct parent yet | 1. `POST` new account under the correct parent with website values + note. 2. `PATCH` old account: **only** `chow_current_account = <new id>` (gap 2) |
| `CHOW_LINK` | Same as above, but the correct-parent account already exists at the same address (gap 3) | `PATCH` old account: **only** `chow_current_account = <existing id>` |
| `DUPLICATE` | 2+ unresolved accounts at one location | `PATCH` losing copy: `duplicate_of_account = <kept id>`, `status = Inactive`, note |
| `CREATE` | `NO_CRM_ACCOUNT` | `POST` account under Bellhaven with website values + note |
| `FLAG_REVIEW` | `NOT_ON_WEBSITE / UNKNOWN` | `PATCH status = Needs Review` + note |
| `POSSIBLE_MATCH` | Name-only lookalike | **No CRM write.** Approve = "same facility" (writes a match override; the next run proposes the real change). Reject = "different facility" (override `none`; never asked again) |

**One proposal per account-level decision.** Field fixes ride inside `REPARENT`. (No contact writes at all, per D8.) That way a reviewer can't approve half of one decision. Each run is checked to make sure no account appears in two proposals.

**Facility groups**: all proposals for one website location form a group, applied kept-account first. If the kept account needs a change of ownership, the duplicates point at the **new** account. If the kept account's move is rejected, its duplicate proposals are held back until the next run.

**Duplicate guard**: a losing copy where `needs_chow` is true becomes `CHOW_LINK` to the kept account, **never** `DUPLICATE`. A losing copy with `lifetime_revenue > 0` (but no AR) is marked Needs Review with a note rather than Inactive. That way an account with billing history is never inactivated by an automatic rule.

**The change-of-ownership check (`needs_chow`)**: runs before **any** parent move, in either direction (into Bellhaven, or out of Bellhaven to a buyer).

```python
def needs_chow(acct) -> bool:
    rev, ar = acct.get("lifetime_revenue"), acct.get("outstanding_ar")
    if not isinstance(rev, (int, float)) or not isinstance(ar, (int, float)):
        raise UnsafeFinancials(acct["account_id"])  # blank/unreadable never counts as 0; proposal is blocked
    return rev > 0 and ar > 0
```

It runs twice: when proposing, and **again at approval** on a fresh read (money owed can go from $0 to positive in between).

True → old account left **exactly as is** except `chow_current_account`: no note, no field fixes, no status change. The website values and the explanation note go on the new or linked account. False → move the account directly. Every move proposal shows the revenue, AR and which way the check went.

**Which duplicate to keep (gap 7)**, first rule that separates them wins:
0. Active before Inactive
1. Already under the correct parent
2. Has billing history (`lifetime_revenue > 0`)
3. Has a contact whose name equals the website's administrator
4. Has no parent (no other operator claims it)
5. Lowest `account_id` (deterministic)

(Phone is not a ranking signal, per D6.)

If the kept account itself needs a parent move, `needs_chow` runs on it.

**Notes** are appended, never overwritten: `[auto-reconcile YYYY-MM-DD] <reason> (proposal <id>)`.

## 6. Re-run safety (gaps 4, 5)

1. **Proposals come from comparing against the current CRM**, so applied changes produce no proposal next time.
2. **Stable proposal ID** = hash of what the proposal *means*: type, target account ID or location slug, and the target values of the fields it changes. **Excluded:** the note text, dates, the not-yet-created account ID for `CHOW_NEW`/`CREATE`, and current CRM values. So an unrelated edit doesn't bring back a rejected item, and the ID doesn't change from day to day. If the *website* changes what we'd write, the ID changes and the item comes back for review, which is intended.
3. **Decision log** `state/decisions.jsonl` (append-only, flushed after each line): `{proposal_id, outcome, reviewer, reason, ts, api_responses}`. **Only `applied` and `rejected` settle a proposal.** `approved_failed`, `partial` and `stale` don't, so those come back next run (a `partial` resumes from its last finished step).
4. **Check before writing**: on approval, `apply.py` re-reads every account it will touch and compares it with the proposal's recorded "before". The comparison covers the fields being written **plus `parent_id`, `lifetime_revenue`, `outstanding_ar` and `status`**, and `needs_chow` is re-run. Any difference blocks the write and marks the proposal `stale`. The account is also re-read just before each step of a multi-step write, so notes are appended to the latest value.
5. **Approve works only once**: Approve is a POST-only handler with a per-proposal lock; a second click while one is running is refused. Page loads never write.
6. **Two-step change of ownership**: after the `POST`, the new account's ID is saved to the log *before* the second `PATCH`. A retry (only ever after a new human click, §0.5) reuses it. As a backstop, before any `POST` we search by address under the target parent for an account we created (`created_by_candidate`).

## 7. Review app (the visual for the demo video and the live walkthrough)

Flask on `http://localhost:5050`, server-rendered pages, no front-end build. Every part of the system has something to show on screen:

| Page | Shows | Why it matters in the demo |
|---|---|---|
| **Overview** `/` | Last run time; the brief's four buckets as counts (12 confident / 19 need a fix / 4 no CRM account / 3 not on website); queue counts (pending / approved / rejected / blocked); **Run pipeline now** button | One-screen summary; the button shows a re-run live |
| **Classification** `/classification` | All 35 website locations plus the Bellhaven accounts missing from the site: class, match confidence, fix sub-types, linked account (link to the CRM browser), lookalikes ruled out | Shows matching and classification, the brief's second requirement |
| **Review queue** `/queue` | One card per proposal, grouped by type, with filters | The heart of the demo |
| **Card** `/card/<id>` | Plain-English summary; **current vs proposed** side by side with changed fields highlighted; evidence (website record + link to its page, match keys, billing figures and the change-of-ownership check spelled out, contacts, duplicate ranking, lookalikes ruled out); **the exact API calls** (method, endpoint, JSON body incl. note text); Approve / Reject (with reason) | Proposals, evidence, approve, reject |
| **Activity** `/activity` | Every decision: who, when, outcome, API responses, link to the changed account in the CRM browser | Shows the change landing, then click through to the CRM browser |

Behaviour:
- **Approve** → runs the writes (§0), shows the API responses on the card, and links straight to the account in the CRM browser so the change can be shown landing. **Reject** → asks for an optional reason and logs it. Nothing writes outside the Approve handler.
- **Run pipeline now** runs the same read-only daily job (pull → scrape → match → propose) and reports "N new proposals, M already decided". Running it a second time on camera shows **0 new proposals**, which demonstrates re-run safety.
- Cards waiting on another card show "waiting on …" with a link; their Approve button is disabled.
- **Token safety on camera:** the app never shows the token. CRM browser links open in a new tab; crop or zoom past the address bar when recording.

### Demo script (~2 minutes)
1. **Overview** (10s): the four buckets, the queue.
2. **Classification** (15s): scroll the 35 locations; point out Riverbend Manor matched by address despite its outdated name.
3. **Card: Marietta change of ownership** (30s): $51,250 revenue + $3,800 owed → old account kept, new account created, the exact two API calls. **Approve.**
4. **Card: Union Square lookalike** (20s): different street, administrator and operator. **Reject** with a reason.
5. **Card: Lima parent move** (15s): $47,000 revenue but $0 owed → direct move. **Approve.**
6. **CRM browser** (20s): the new Bellhaven of Marietta, the old account's change-of-ownership pointer, Lima now under Bellhaven (the parent's child list goes from 29 to 30).
7. **Run pipeline now** (10s): 0 new proposals; decided items don't come back.

## 8. Schedule

**D10 (locked): a local cron job is the main schedule.** The decision log lives next to the review app, so there is exactly one copy.

- `deploy/crontab.txt`: `0 6 * * * cd ~/Projects/Clipboard\ Sales\ Ops && ./run_daily.sh >> logs/daily.log 2>&1`
- `.github/workflows/daily.yml`: the production-style alternative, documented but **not enabled**. `cron: "0 11 * * *"` (06:00 ET), `BH_TOKEN` from repo secrets. Moving to it means moving the decision log to one shared place (a small database, or a committed file the app pulls before every review session). The file explains this.
- Neither one writes to the CRM. Writes happen only through approval in the app.
- `.github/workflows/tests.yml` runs `pytest` on every push (see TESTING.md).

## 9. Verification (checking the AI's work)

- `tests/`: normalization, all four `needs_chow` cases, duplicate ranking, a two-run test (run twice → 0 new proposals; reject → still gone after a re-run), and a change-of-ownership re-run test (after `CHOW_NEW` is applied, nothing more is proposed for that facility).
- **Independent cross-check**: a separate agent sorts the 35 locations and 29 Bellhaven accounts from the raw data only, without seeing this code. Disagreements with `classification.csv` are resolved by hand and recorded in `WRITEUP.md`.
- `verify.py` after review: every approved write appears in a fresh pull; the old change-of-ownership accounts are unchanged apart from `chow_current_account` (compared with `raw/accounts.json`).

## 10. Expected queue (from the validation pass; the pipeline must reproduce it)

| Facility | Expected outcome |
|---|---|
| Marietta `001A34WFSUYHCRBLFT` (Cedar Trail, $51,250 / $3,800 owed) | `CHOW_NEW` |
| Tiffin `001U6RW32TY0WSXZZB` (Cedar Trail, $84,000 / $12,400) | `CHOW_NEW` |
| Sandusky `001SXSF4ELF0Z2LGDM` (Bellhaven, $130,000 / $5,200; not on website) | `CHOW_LINK` → Millstone Care of Sandusky `0017JP8Z1UQ763BVK3` |
| Lima `001LGFPBJY4N9MB6KL` (Harborview, $47,000 / $0) | `REPARENT` |
| Findlay `001UKEFGADQ8YCZ4YM` (no parent, $22,000 / $0) | `REPARENT` |
| Zanesville `001H1JMVZWP46D5VUF` (Cedar Trail, $0) | `REPARENT` + rename |
| Kettering: keep `0016KTS1UAWBRXS09J` (no parent); `001WR41PYNWXCAE2X4`, `001B7XZAA3AFALS9GP` | `REPARENT` + rename; 2× `DUPLICATE` |
| Monroe: keep `001U1750VLVJAGG1S5`; `0011AB44D05WLA9HTX`, `00159PL81N38KM4FHM` | 2× `DUPLICATE` |
| Erie: keep `001CVBBCSDM7YHN220`; `001BLYF02K97SZLZHH` | `DUPLICATE` |
| Port Clinton: keep `001UELXDAKFRKB8932`; `001JD2MWRA74LTSN24` | `DUPLICATE` |
| Owosso: keep `001EGU7BMJ942ZTRE6` (its contact Gloria Lambert is the website's administrator); `001QU150PM4Z15UA71` | `DUPLICATE` (no contact move, D8) |
| Riverbend Manor → Chagrin Falls; Sunny Acres → Willow Creek; Chesterton Senior Commons → Chesterton; Sycamore Ridge, Ashland, Grove City, Dayton names | `UPDATE` (name) |
| Ashtabula (PO Box), Portsmouth (zip 45626→45662) | `UPDATE` (address) |
| Union Square, Batavia, Carlisle PA, Amberly Manor (Hudson OH; the Colorado `0015D74ZLRY810RGY5` is ruled out) | `CREATE` |
| Alliance `00116ETS45BL7DTQP7`, Coldwater `0016PVXH4B25HWR7QE` | `FLAG_REVIEW` (Needs Review) |
| 9 Inactive accounts | no action (none match a website location) |

## 11. Decisions (all locked by Quinn, each mapped to the brief)

Verdicts: ✅ required by the brief · 🟡 interpretation the brief allows · ⚪ brief is silent (our call) · 🔴 departs from the literal wording.

| # | Decision | Brief basis | Verdict |
|---|---|---|---|
| D1 | `CHOW_LINK` to an existing account **only when it's confirmed**: a high-confidence match (street+zip or street+city+state) under a different owner. Otherwise `CHOW_NEW` as the SOP says. Sandusky `001SXSF4ELF0Z2LGDM` → Millstone Care of Sandusky `0017JP8Z1UQ763BVK3` (same address and care type; Millstone's only account; $0 history) | SOP: preserve old account, point it at the current one | 🟡 (departs from the word "create" only when the new account already exists and is confirmed) |
| D2 | Under Bellhaven but missing from the website, no buyer found → card proposing **Needs Review** + note | Status/note are the tools; the brief never says missing means closed | 🟡 + §0.8 |
| D3 | Old operators' $0 copies at a Bellhaven address → `DUPLICATE` (pointer + Inactive) | Duplicate rule; SOP check returns $0 | ✅ (survivor: our ranking, brief gives none) |
| D4 | Kettering: keep `0016KTS1UAWBRXS09J`, direct move + rename; other two `DUPLICATE` | SOP direct-move branch + duplicate rule | ✅ (survivor: our ranking) |
| D5 | All 9 names that differ are proposed as fixes (`name_outdated` ×5, `name_variant` ×4) and written when approved | "a match that needs a fix (… an outdated name)" + review app + "corrected CRM" | 🟡 |
| D6 | Phone: **not used for matching, never written** (incl. new accounts); shown on cards as reference only. No location depends on it (Portsmouth matches on street+city+state, Ashtabula on name+city+state) | Not in the scraper field list | ⚪ |
| D7 | Care type fixed only when the CRM value isn't one of the website offerings (0 today); new accounts get the mapped CRM value | "care offerings" scraped; fixes are an open list | 🟡 |
| D8 | No contact writes; contacts used as evidence only | Contacts not mentioned | ⚪ |
| D9 | Demo reject: Union Square lookalike card (writes nothing) | "approve one, reject one" + end state graded | ✅ |
| D10 | Local cron is the main schedule; GH Actions file documented, not enabled | "cron entry or a GitHub Actions workflow file is fine" | ✅ |
| D11 | No LLM inside the pipeline | "nothing in it requires LLM calls" | ✅ |
| D12 | Union Square: `CREATE`; `001GNU41AVXZRLLJ9P` (Juniper Point) is a lookalike card | "right CRM account"; "no CRM account yet" | ✅ |
| D13 | Ashtabula PO Box → website street, old value in note; Portsmouth zip 45626 → 45662 | Address/zip scraped; fixes are an open list | 🟡 |
| D14 | Fictional sandbox data stays in the public repo, labelled; token never committed | Brief: "fictional"; token is personal | ⚪ |

## 12. Layout

```
config.py            normalization maps, care-type map, thresholds, duplicate ranking
scrape.py pull.py match.py propose.py apply.py verify.py app.py
run_daily.sh  deploy/crontab.txt  .github/workflows/daily.yml
templates/review.html
out/  state/decisions.jsonl  logs/  raw/ (frozen baseline)  tests/
ARCHITECTURE.md  WRITEUP.md  README.md
```

## CRM browser ("Meridian CRM", read only)

- URL pattern: `https://analyst-assessment-production.up.railway.app/crm/<BH_TOKEN>/accounts/<account_id>`. The token is part of the path, so the review app builds these links at runtime from `.env`, and they're **never written to `out/`, logs or the repo**.
- Shows the same fields as the API (no history, activity or contacts). A parent account's page lists its **child accounts** (Bellhaven shows 29 today), which makes a good place in the demo to show a parent move landing.

## 13. Changes from the second validation pass (independent reviewer + own pass)

| # | Hole | Fix | Where |
|---|---|---|---|
| R1 | A losing duplicate with billing history could be inactivated (e.g. the old Marietta account, if the change-of-ownership link failed) | Duplicate guard: `needs_chow` loser → `CHOW_LINK`; loser with revenue → Needs Review | §5 |
| R2 | Note date and new account ID in the hash → IDs change daily, rejected items return | Hash only what the proposal means | §6.2 |
| R3 | Money owed can change between proposal and approval | Re-run `needs_chow` at approval; blank financials block the write | §5, §6.4 |
| R4 | A failed or stale approval was silenced forever | Only `applied` and `rejected` settle a proposal | §6.3 |
| R5 | Flagged accounts excluded from matching → duplicate CREATE if they return | Excluded from proposing, not from matching | §4 |
| R6 | Proposals unaware of each other (kept account needing a change of ownership; rejected move) | Facility groups, kept account applied first | §5 |
| R7 | Zip typo → duplicate CREATE | street+city+state counts as a strong match too | §4 |
| R8 | Double-click → two POSTs | POST-only approve plus a lock | §6.5 |
| R9 | Hardcoded counts fail after approvals | Counts computed per run | §4 |
| R10 | `pull.py` overwrote the frozen baseline | Pulls go to `out/` | §2 |
| R11 | No way to override a match | `POSSIBLE_MATCH` + `match_overrides.json` | §4, §5 |
| R12 | Half of a decision could be approved | One proposal per account-level decision | §5 |
| R13 | Phone-only match too loose | Needs the city or name to agree | §4 |
| R14 | Request body for writes undocumented | **No test write** (it would break §0). Field names come from the API's validation messages (required `name`, status enum, mutable-field list); the first approved card confirms them, and `verify.py` checks every write landed | §0 |
