# Write-up: Bellhaven CRM reconciliation

*Draft. The "End state" section is filled in after the review session.*

## What I built

A daily, read-only pipeline plus a local review app. Nothing reaches the CRM unless a person approves a card that shows the exact API calls it will make.

```
scrape.py ─► match.py ─► propose.py ─► review app (localhost:5050) ─► apply.py ─► CRM API
 website      website↔CRM   cards with      approve / reject           the only write path,
 (35 locs)    + classify    evidence        per card                   gated on that approval
```

| Piece | What it does |
|---|---|
| `scrape.py` | Crawls the site (not just the 3-page directory: Bellhaven Meadows of Findlay is linked only from the homepage). Extracts name, street, city, state, zip, care offerings. Fails loudly on markup it can't parse or a >20% drop in locations. |
| `match.py` | Links each location to CRM accounts. **High:** same street+zip, or same street+city+state (survives a zip typo). **Medium:** same name in the same city (survives a PO Box). **Low:** name-only lookalike, never linked automatically, shown as a card for a person to decide. Phone is not a match key. |
| `propose.py` | Classifies every location into the brief's four buckets and builds one card per account-level decision. Applies the SOP. Checks safety rules (below) before queuing anything. |
| `app.py` | Overview, classification table, review queue, card detail (current vs proposed, evidence, SOP check spelled out, exact API calls), activity log, and a "Run pipeline now" button. |
| `apply.py` + `crm_write.py` | The only code that writes. `crm_write` refuses any call without a current human approval for exactly those calls. Re-reads every account before writing and blocks the write if anything changed, including billing figures. |
| `verify.py` | After review, re-pulls the CRM and checks every approved write landed and that change-of-ownership old accounts are untouched apart from the pointer. |
| `run_daily.sh`, `deploy/crontab.txt`, `.github/workflows/daily.yml` | The daily schedule. Local cron is the main schedule; the Actions file is the documented alternative (not enabled). |

## Classification (from the live run)

| Brief's bucket | Count |
|---|---|
| Confident match, nothing to change | 12 |
| Match that needs a fix | 19 |
| On the website, no CRM account yet | 4 |
| Under the Bellhaven parent, not on the website | 3 |

## How I handled the SOP

`needs_chow(account)` is true only when lifetime revenue > 0 **and** outstanding AR > 0. It runs on every parent move, in both directions, and again at approval time on a fresh read (AR can change in between). Blank or unreadable figures are never treated as 0: the card is blocked for a person.

| Facility | Revenue / AR | Outcome |
|---|---|---|
| Bellhaven of Marietta (Cedar Trail) | $51,250 / $3,800 | Old account untouched; new Bellhaven account created; old account's `chow_current_account` → new |
| Bellhaven of Tiffin (Cedar Trail) | $84,000 / $12,400 | Same |
| Bellhaven of Sandusky (Bellhaven, not on website) | $130,000 / $5,200 | Old account untouched; `chow_current_account` → the existing Millstone Care of Sandusky (see decision 1) |
| Bellhaven Crossings of Lima (Harborview) | $47,000 / $0 | Moved directly (no AR) |
| Bellhaven Meadows of Findlay (no parent) | $22,000 / $0 | Moved directly |
| Cedar Trail of Zanesville, Kettering Nursing & Rehab | $0 / $0 | Moved directly, renamed |

## Decisions and why

Each decision is mapped to the brief's wording in ARCHITECTURE.md §11.

1. **Sandusky links to an existing account instead of creating one.** The SOP says to create a new account under the correct parent. Here one already exists and is confirmed: Millstone Care of Sandusky has the same street, city, state, zip and care type, is Millstone's only account, and has no billing history. Creating another would leave two Millstone accounts for one facility. The rule in code: link only to an existing account that matches with high confidence under a different owner; otherwise create one as the SOP says. **This is the one place I departed from the literal wording.**
2. **Missing from the website → Needs Review, not Inactive** (Alliance, Coldwater). The brief never says that missing from the website means closed, and no other operator's account is at either address.
3. **Duplicates:** the losing copy gets `duplicate_of_account` and Inactive. The brief gives no rule for which copy survives, so I ranked them: Active → under Bellhaven → has billing history → has the website's administrator as a contact → has no parent → lowest ID. A losing copy with billing history is never inactivated: with AR it's linked as a change of ownership; with revenue only it goes to Needs Review.
4. **Names:** all nine that differ from the website are proposed as fixes. Five are outdated names (Riverbend Manor Care Center → Bellhaven of Chagrin Falls, Sunny Acres → Bellhaven Willow Creek, etc.). Four are spelling variants ("Center"/"Centre", "Rehab and"/"Rehabilitation &", "of"/"at", a leading "The"). Those four matched confidently by address, and are labelled `name_variant` so a reviewer sees they differ in kind. The brief names "an outdated name" as a fix but doesn't define it; I treated the website as the operator's current name.
5. **Phone numbers are not used for matching and never written.** They aren't in the brief's field list, and no location needs them to match.
6. **Care type** is changed only when the CRM value isn't one of the website's offerings (no such case today). New accounts get the CRM's own care-type values, not the website's labels.
7. **Contacts are out of scope** (the brief doesn't mention them). They're used only as evidence for which duplicate to keep.
8. **Lookalikes** (Union Square Senior Living under Juniper Point; the Colorado Amberly Manor) are shown as cards with the evidence side by side, never linked automatically. The matching create card waits until a person has ruled the lookalike out.

### Checked and left alone
- Maplewood Senior Care Center (Stonebridge): same city as Bellhaven of Maplewood, different street.
- Amberly Estates, Amberly Gardens, Amberly Care Center: none in Hudson, OH.
- Four Willowbrook accounts: no relation to Bellhaven Willow Creek.
- The 9 Inactive accounts: none at a website address.

## Safety and re-runs

- **Nothing is written without an approved card.** One write module; a code scan in the tests fails if any other module could send POST/PATCH. The write client checks the decision log for a current human approval of exactly the calls on the card. No bulk approve. Page loads and the daily job are read-only.
- **Re-runs don't re-propose decided items.** Card IDs are a hash of what the card means (type, target and values written), not the date, note text or current CRM values. Applied and rejected cards are never proposed again; failed or stale ones come back for a new decision.
- **Checks in every daily run:** every location and Bellhaven account is classified once; no account is in two cards; no parent change on an account with revenue and AR; nothing beyond the pointer on a change-of-ownership old account; nothing outside scope; a ceiling on card count.
- **Tests:** 71 offline tests against an in-memory CRM with the real API's validation, including a golden test of the full queue, the SOP truth table, a crash halfway through a change of ownership, stale billing figures, double clicks and re-runs.

## How I used AI, and how I checked it

I worked with Claude Code as a build partner: I set the decisions, it proposed designs and wrote code, and I reviewed every decision against the brief. To avoid an AI confirming its own assumptions, three independent reviewer agents were run without seeing the prior reasoning:
1. On the plan: it independently re-derived the SOP outcomes from raw data (they matched), found the Union Square lookalike the plan had missed, and found 14 design holes, including one serious one: a duplicate rule that could have inactivated a billing account. All were fixed.
2. On the decisions against the brief: it flagged the care-type mapping for new accounts and the risk around Sandusky. One of its claims was wrong (it cited Sandusky's contact's email domain as evidence, but every contact in the CRM uses that domain), so I didn't rely on it.
3. On the code: it found 8 real defects, all fixed with a regression test each. The most serious: two website locations at one address would have caused the second create to be skipped as "already created", and every later run to fail. Others: `verify.py` silently skipping cards after a re-run; an approval not tied to the exact version of the card the reviewer had open; a placeholder value that wasn't checked; a cron line that couldn't run because its log folder didn't exist; network timeouts left unlogged; and two tests that didn't test what their names said. Tightening one of those tests then exposed a ninth bug: the proposer ignored the configured output folder.

I also overrode the AI where my judgment differed: missing from the website became Needs Review rather than Inactive; phone was dropped from matching once we found no location needed it; and the name decision was settled by weighing the cost of each kind of mistake.

## End state

Review completed 2026-12-17. 31 cards decided: 29 approved, 2 rejected (the Union Square Senior Living and Colorado Amberly Manor lookalikes). The first 3 (Marietta approve, Union Square reject, Lima approve) were decided by Quinn on camera; the remaining 28 were applied by Claude at Quinn's direction, following the checklist agreed beforehand, and are logged with reviewer "Claude (for Quinn)" in `state/decisions.jsonl`.

`verify.py` against the live CRM: **OK**, all 31 approved write steps present.

- Every one of the 35 website communities has an Active account under Bellhaven, named exactly as on the website.
- 36 Active Bellhaven accounts: the 35 plus Bellhaven of Sandusky, kept as-is under the SOP (its `chow_current_account` points to Millstone Care of Sandusky).
- Change-of-ownership old accounts (Marietta, Tiffin, Sandusky) differ from the baseline only in `chow_current_account`.
- 7 duplicates, all Inactive, all pointing at Active accounts. Alliance and Coldwater are Needs Review.
- 6 accounts created: Amberly Manor, Bellhaven at Union Square, Bellhaven of Batavia, Bellhaven of Carlisle, and the new Bellhaven of Marietta and Bellhaven of Tiffin.
- No phone numbers changed; no account outside the Bellhaven scope was touched.
- A re-run after review: 0 new cards, 0 open, 31 decided, none re-proposed.

## Next steps

- Move contacts off accounts marked as duplicates (Owosso's losing copy still has Tricia Lindqvist).
- Sync facility administrators from the website to contacts.
- Move the decision log to a shared store if the schedule moves to GitHub Actions.

## Time

*(Quinn to fill in honestly.)*
