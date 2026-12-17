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
- `./run_daily.sh` re-pulls the CRM into out/ (raw/ stays the frozen baseline)

## Assignment (verbatim)

A scraper that pulls every Bellhaven location from the website (name, address, city, state, zip, care offerings).
Matching logic that links each location to the right CRM account and classifies it. Some possibilities you should handle include a confident match, a match that needs a fix (for example a wrong parent account or an outdated name), a location that has no CRM account yet, and CRM accounts under the Bellhaven parent that no longer appear on the website.
A small review app (running locally is fine) where a reviewer sees each proposed change with its supporting evidence and can approve or reject it. Approved changes write back to the CRM through the API. Nothing writes without approval.
Built to run daily. Include the schedule configuration you would use (a cron entry or a GitHub Actions workflow file is fine, it does not need to be live). Re-runs must be safe. Running the pipeline a second time must not re-propose items that were already decided.
Useful CRM conventions. Accounts have a parent_id linking facilities to their parent company account. Some of your findings won't be simple field updates. For example, you may conclude an account is a duplicate or shouldn't be under Bellhaven anymore. Your tools for expressing those outcomes are the status field (valid values are Active, Inactive, and Needs Review) and the free text note field. There is no merge or delete in this API. If you conclude an account is a duplicate of another, set duplicate_of_account on the losing copy to the surviving account's id and mark it Inactive. Explain your choices in the writeup.

Important. Your finished submission is a corrected CRM, not just a tool. Before the deadline, actually run your pipeline, review the proposals in your app, and approve the ones you believe are right so the changes land in your CRM copy. We evaluate the end state of your data alongside the system that produced it. A review queue full of unapproved proposals scores the same as doing nothing.

Record a short demo while you review (~2 min): show a few proposals with evidence, approve one, reject one, show the approved change landing in the CRM browser.

One SOP you must follow. Some facilities have billing history with us, and every account carries lifetime_revenue and outstanding_ar fields. When an account needs to move to a different parent, check them first. If the account has revenue history AND outstanding AR greater than zero, our billing team needs the old account preserved, so you must NOT change its parent. Instead, leave the existing account exactly as it is, create a new account for the facility under the correct parent, and set chow_current_account on the OLD account to the new account's id (CHOW stands for change of ownership). If the account has no revenue history, or no outstanding AR, re-parent the existing account directly. Handling this correctly matters as much as the matching itself.

Other: use any AI tools (they want to see how well you direct and check them). No LLM needed inside the pipeline. ~2 focused hours; report actual time honestly. Nothing hosted; live 45-min walkthrough from your machine including a small live change to the system.

## Submission form: write-up field (verbatim)

"Writeup · your matching approach, how you used AI tools, what you'd build next". Half a page is plenty (stay under it).
