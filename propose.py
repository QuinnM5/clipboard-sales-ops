"""Turn matches into review cards. Pure logic plus file output; never writes to the CRM.

Every card lists the exact API calls it would make (ARCHITECTURE §0). Cards already
applied or rejected are not re-queued (§6). Safety rules are checked before anything is queued (§5 of TESTING).
"""
import csv
import hashlib
import json
import os
import sys
from datetime import date

import config
import normalize as N
import state
from match import is_parent_account, match, resolved

STALE_FIELDS = [
    "name", "parent_id", "status", "note", "care_type", "billing_street", "billing_city",
    "billing_state", "billing_zip", "chow_current_account", "duplicate_of_account",
    "lifetime_revenue", "outstanding_ar",
]
NEW_ID = "{{step1.account_id}}"


class UnsafeFinancials(ValueError):
    pass


class InvariantError(RuntimeError):
    pass


def needs_chow(a):
    """SOP: revenue history AND outstanding AR > 0. Unreadable figures never count as 0."""
    try:
        rev, ar = N.money(a.get("lifetime_revenue")), N.money(a.get("outstanding_ar"))
    except ValueError:
        raise UnsafeFinancials(a["account_id"])
    return rev > 0 and ar > 0


def has_revenue(a):
    try:
        return N.money(a.get("lifetime_revenue")) > 0
    except ValueError:
        raise UnsafeFinancials(a["account_id"])


def chow_check_text(a):
    rev, ar = a.get("lifetime_revenue"), a.get("outstanding_ar")
    try:
        yes = needs_chow(a)
    except UnsafeFinancials:
        return {"revenue": rev, "ar": ar, "needs_chow": None, "why": "Billing figures unreadable: blocked for review."}
    why = (f"Revenue ${rev:,.0f} > 0 AND outstanding AR ${ar:,.0f} > 0 → keep the old account untouched, "
           f"point it at the current account (SOP)." if yes else
           f"Revenue ${rev:,.0f}, outstanding AR ${ar:,.0f}: not both > 0 → move the existing account directly (SOP).")
    return {"revenue": rev, "ar": ar, "needs_chow": yes, "why": why}


# ---------------------------------------------------------------- proposal building

def _pid(ptype, target, steps):
    semantic = [[s["method"], s["path"], {k: v for k, v in s["body"].items() if k not in ("note", "_reason")}]
                for s in steps]
    raw = json.dumps([ptype, target, semantic], sort_keys=True)
    return hashlib.sha1(raw.encode()).hexdigest()[:10]


def _finalize(p, accounts_by_id, today):
    """Compute the stable ID, then fill in note text (excluded from the ID)."""
    p["id"] = _pid(p["type"], p["target"], p["steps"])
    for s in p["steps"]:
        reason = s["body"].pop("_reason", None)
        if reason:
            line = f"[auto-reconcile {today}] {reason} (card {p['id']})"
            if s["method"] == "PATCH":
                old = accounts_by_id[s["account_id"]].get("note") or ""
                s["body"]["note"] = f"{old}\n{line}" if old else line
            else:
                s["body"]["note"] = line
    p["before"] = {
        s["account_id"]: {f: accounts_by_id[s["account_id"]].get(f) for f in STALE_FIELDS}
        for s in p["steps"] if s["method"] == "PATCH" and not s["account_id"].startswith("{{")
    }
    p["calls_hash"] = calls_hash(p["steps"])
    return p


def calls_hash(steps):
    raw = json.dumps([[s["method"], s["path"], s["body"]] for s in steps], sort_keys=True)
    return hashlib.sha256(raw.encode()).hexdigest()


def _patch(aid, body):
    return {"method": "PATCH", "path": f"/accounts/{aid}", "account_id": aid, "body": body}


def _new_account_body(loc, reason):
    return {
        "name": loc["name"], "parent_id": config.BELLHAVEN_PARENT_ID, "status": "Active",
        "billing_street": loc["street"], "billing_city": loc["city"], "billing_state": loc["state"],
        "billing_zip": loc["zip"], "care_type": N.care_type(loc["care_offerings"][0]), "_reason": reason,
    }


def _field_fixes(loc, a):
    """Fields to change on a matched account and the fix sub-types they represent."""
    body, subtypes, reasons = {}, [], []
    if " ".join(a["name"].split()) != " ".join(loc["name"].split()):
        body["name"] = loc["name"]
        variant = N.name_equiv(a["name"]) == N.name_equiv(loc["name"])
        subtypes.append("name_variant" if variant else "name_outdated")
        reasons.append(f"name '{a['name']}' → '{loc['name']}' ({'spelling variant' if variant else 'outdated'})")
    addr_changed = []
    if N.street(a["billing_street"]) != N.street(loc["street"]):
        body["billing_street"] = loc["street"]
        addr_changed.append(f"street '{a['billing_street']}' → '{loc['street']}'")
    if N.city(a["billing_city"]) != N.city(loc["city"]):
        body["billing_city"] = loc["city"]
        addr_changed.append(f"city '{a['billing_city']}' → '{loc['city']}'")
    if a["billing_state"] != loc["state"]:
        body["billing_state"] = loc["state"]
        addr_changed.append(f"state '{a['billing_state']}' → '{loc['state']}'")
    if N.zip5(a["billing_zip"]) != loc["zip"]:
        body["billing_zip"] = loc["zip"]
        addr_changed.append(f"zip '{a['billing_zip']}' → '{loc['zip']}'")
    if addr_changed:
        subtypes.append("address")
        reasons.append("; ".join(addr_changed) + " (previous values kept in this note)")
    offered = [N.care_type(c) for c in loc["care_offerings"]]
    if a.get("care_type") not in offered:
        body["care_type"] = offered[0]
        subtypes.append("care_type")
        reasons.append(f"care type '{a.get('care_type')}' not offered on website → '{offered[0]}'")
    return body, subtypes, reasons


def _rank_key(a, loc, contacts_by_acct):
    admin = N.name_basic(loc.get("administrator", ""))
    admin_match = any(N.name_basic(c["name"]) == admin and c.get("is_active") for c in contacts_by_acct.get(a["account_id"], []))
    return (
        0 if a["status"] == "Active" else 1,
        0 if a["parent_id"] == config.BELLHAVEN_PARENT_ID else 1,
        0 if has_revenue(a) else 1,
        0 if admin_match else 1,
        0 if not a["parent_id"] else 1,
        a["account_id"],
    )


RANK_RULES = ["Active", "under Bellhaven", "has billing history", "has the website's administrator as a contact",
              "no other operator claims it", "lowest account ID"]


def _explain_rank(ranked, loc, contacts_by_acct):
    if len(ranked) < 2:
        return None
    k0 = _rank_key(ranked[0], loc, contacts_by_acct)
    k1 = _rank_key(ranked[1], loc, contacts_by_acct)
    for i, (x, y) in enumerate(zip(k0, k1)):
        if x != y:
            return f"Kept {ranked[0]['account_id']}: rule {i + 1} ({RANK_RULES[i]})."
    return None


def _acct_view(a, contacts_by_acct, m_entry=None):
    v = {f: a.get(f) for f in ["account_id", "name", "parent_id", "parent_name", "status", "care_type", "phone",
                               "billing_street", "billing_city", "billing_state", "billing_zip",
                               "lifetime_revenue", "outstanding_ar", "chow_current_account",
                               "duplicate_of_account", "note"]}
    v["contacts"] = [{"name": c["name"], "title": c["title"], "active": c.get("is_active")}
                     for c in contacts_by_acct.get(a["account_id"], [])]
    if m_entry:
        v["match"] = {"confidence": m_entry["confidence"], "keys": m_entry["keys"]}
    return v


def build(locations, accounts, contacts, overrides=None, today=None):
    today = today or date.today().isoformat()
    by_id = {a["account_id"]: a for a in accounts}
    contacts_by_acct = {}
    for c in contacts:
        contacts_by_acct.setdefault(c["account_id"], []).append(c)
    m = match(locations, accounts, overrides)

    proposals, classification = [], []

    def add(p):
        proposals.append(_finalize(p, by_id, today))
        return p

    for slug, entry in sorted(m["locations"].items()):
        loc = entry["loc"]
        web = {k: loc[k] for k in ["name", "street", "city", "state", "zip", "care_offerings", "administrator", "phone", "url"]}
        lookalikes = [{"account": _acct_view(by_id[l["account_id"]], contacts_by_acct),
                       "ruled_out_by_reviewer": l["ruled_out_by_reviewer"]} for l in entry["lookalikes"]]
        row = {"kind": "location", "slug": slug, "name": loc["name"], "city": loc["city"], "state": loc["state"],
               "class": None, "match_confidence": None, "fixes": [], "kept_account": None,
               "other_accounts": [], "lookalikes": [l["account"]["account_id"] for l in lookalikes],
               "proposal_ids": [], "detail": ""}
        classification.append(row)
        linked = [(by_id[x["account_id"]], x) for x in entry["linked"]]
        if slug in m["conflicts"]:
            ids = m["conflicts"][slug]
            p = add({"type": "BLOCKED", "target": f"conflict|{slug}", "subtypes": ["blocked"], "location_slug": slug,
                     "account_id": ids[0], "confidence": None,
                     "title": f"Blocked: '{loc['name']}' shares a CRM account with another website location",
                     "summary": f"Account(s) {', '.join(ids)} match more than one website location and the names don't settle which. A person should decide; nothing is proposed.",
                     "steps": [], "depends_on": [], "evidence": {"website": web, "lookalikes_ruled_out": []}})
            row.update({"class": "MATCH_NEEDS_FIX", "fixes": ["blocked"], "proposal_ids": [p["id"]], "detail": "shared account"})
            continue

        # ---------------- no CRM account yet
        if not linked:
            row["class"] = "NO_CRM_ACCOUNT"
            deps = []
            for l in lookalikes:
                if l["ruled_out_by_reviewer"]:
                    continue
                la = l["account"]
                pm = add({
                    "type": "POSSIBLE_MATCH", "target": f"{slug}|{la['account_id']}", "subtypes": ["lookalike"],
                    "location_slug": slug, "account_id": la["account_id"], "confidence": "low",
                    "title": f"Is '{la['name']}' the same facility as '{loc['name']}'?",
                    "summary": (f"Name-only lookalike. Website: {loc['street']}, {loc['city']} {loc['zip']}. "
                                f"CRM: {la['billing_street']}, {la['billing_city']} {la['billing_state']} {la['billing_zip']} "
                                f"under {la['parent_name'] or 'no parent'}. Approve = same facility (next run proposes the real fix); "
                                f"Reject = different facility. Neither writes to the CRM."),
                    "steps": [], "depends_on": [],
                    "evidence": {"website": web, "lookalike": la},
                })
                deps.append({"id": pm["id"], "needs": "rejected"})
                row["proposal_ids"].append(pm["id"])
            p = add({
                "type": "CREATE", "target": slug, "subtypes": ["create"], "location_slug": slug, "account_id": None,
                "confidence": "high",
                "title": f"Create '{loc['name']}' under Bellhaven",
                "summary": f"On the website, no CRM account at {loc['street']}, {loc['city']} {loc['zip']} or with this name in {loc['city']}.",
                "steps": [{"method": "POST", "path": "/accounts", "account_id": NEW_ID,
                           "body": _new_account_body(loc, "Created: on Bellhaven website, no CRM account found")}],
                "depends_on": deps,
                "evidence": {"website": web, "lookalikes_ruled_out": [l["account"] for l in lookalikes]},
            })
            row["proposal_ids"].append(p["id"])
            row["fixes"] = ["create"]
            continue

        row["match_confidence"] = "high" if any(x["confidence"] == "high" for _, x in linked) else "medium"
        accts = [a for a, _ in linked]
        try:
            pool = [a for a in accts if not a.get("duplicate_of_account") and not a.get("chow_current_account")]
            if not pool:
                row["class"], row["detail"] = "MATCH_OK", "all linked accounts already settled"
                continue
            ranked = sorted(pool, key=lambda a: _rank_key(a, loc, contacts_by_acct))
            kept, losers = ranked[0], ranked[1:]
            row["kept_account"] = kept["account_id"]
            row["other_accounts"] = [a["account_id"] for a in accts if a is not kept]
            rank_note = _explain_rank(ranked, loc, contacts_by_acct)
            accounts_ev = [_acct_view(a, contacts_by_acct, x) for a, x in linked]
            base_ev = {"website": web, "accounts": accounts_ev, "kept": kept["account_id"], "ranking": rank_note,
                       "lookalikes_ruled_out": [l["account"] for l in lookalikes]}
            kept_card = None

            if not resolved(kept):
                fix_body, fix_sub, fix_reasons = _field_fixes(loc, kept)
                if kept["parent_id"] != config.BELLHAVEN_PARENT_ID:
                    chk = chow_check_text(kept)
                    if needs_chow(kept):
                        kept_card = add({
                            "type": "CHOW_NEW", "target": kept["account_id"], "subtypes": ["parent", "chow"],
                            "location_slug": slug, "account_id": kept["account_id"], "confidence": row["match_confidence"],
                            "title": f"Change of ownership: new Bellhaven account for '{loc['name']}'",
                            "summary": (f"'{kept['name']}' is under {kept['parent_name'] or 'no parent'} with billing history, "
                                        f"so it stays exactly as it is. A new account is created under Bellhaven, and the old "
                                        f"account's chow_current_account points to it."),
                            "steps": [
                                {"method": "POST", "path": "/accounts", "account_id": NEW_ID,
                                 "body": _new_account_body(loc, f"Change of ownership: replaces {kept['account_id']} "
                                                                f"({kept['parent_name']}), which keeps its billing history")},
                                _patch(kept["account_id"], {"chow_current_account": NEW_ID}),
                            ],
                            "depends_on": [], "evidence": {**base_ev, "chow_check": chk},
                        })
                    else:
                        body = {"parent_id": config.BELLHAVEN_PARENT_ID, **fix_body,
                                "_reason": f"Moved to Bellhaven from {kept['parent_name'] or 'no parent'} (on Bellhaven website; "
                                           f"{'; '.join(['SOP: ' + chk['why']] + fix_reasons)})"}
                        kept_card = add({
                            "type": "REPARENT", "target": kept["account_id"], "subtypes": ["parent"] + fix_sub,
                            "location_slug": slug, "account_id": kept["account_id"], "confidence": row["match_confidence"],
                            "title": f"Move '{kept['name']}' under Bellhaven" + (f" and rename to '{loc['name']}'" if "name" in fix_body else ""),
                            "summary": f"Currently under {kept['parent_name'] or 'no parent'}; the website lists it as a Bellhaven community. {chk['why']}",
                            "steps": [_patch(kept["account_id"], body)],
                            "depends_on": [], "evidence": {**base_ev, "chow_check": chk},
                        })
                elif fix_body:
                    kept_card = add({
                        "type": "UPDATE", "target": kept["account_id"], "subtypes": fix_sub,
                        "location_slug": slug, "account_id": kept["account_id"], "confidence": row["match_confidence"],
                        "title": f"Update '{kept['name']}' to match the website",
                        "summary": "; ".join(fix_reasons),
                        "steps": [_patch(kept["account_id"], {**fix_body, "_reason": "Updated to match Bellhaven website: " + "; ".join(fix_reasons)})],
                        "depends_on": [], "evidence": base_ev,
                    })
            if kept_card:
                row["proposal_ids"].append(kept_card["id"])
                row["fixes"] += kept_card["subtypes"]

            for loser in losers:
                if resolved(loser):
                    continue
                if kept_card and kept_card["type"] == "CHOW_NEW":
                    row["detail"] += f" {loser['account_id']} will be proposed after card {kept_card['id']} is applied."
                    continue
                deps = [{"id": kept_card["id"], "needs": "applied"}] if kept_card and kept_card["type"] == "REPARENT" else []
                lv = _acct_view(loser, contacts_by_acct)
                if needs_chow(loser):
                    p = add({
                        "type": "CHOW_LINK", "target": loser["account_id"], "subtypes": ["chow"],
                        "location_slug": slug, "account_id": loser["account_id"], "confidence": row["match_confidence"],
                        "title": f"Change of ownership: point '{loser['name']}' at the current account",
                        "summary": f"Second account at this facility with billing history: left untouched except chow_current_account → {kept['account_id']}.",
                        "steps": [_patch(loser["account_id"], {"chow_current_account": kept["account_id"]})],
                        "depends_on": deps, "evidence": {**base_ev, "chow_check": chow_check_text(loser)},
                    })
                elif has_revenue(loser):
                    p = add({
                        "type": "FLAG_REVIEW", "target": loser["account_id"], "subtypes": ["duplicate"],
                        "location_slug": slug, "account_id": loser["account_id"], "confidence": row["match_confidence"],
                        "title": f"Needs Review: '{loser['name']}' looks like a duplicate but has billing history",
                        "summary": f"Same facility as {kept['account_id']}, but it has revenue, so it is not inactivated automatically.",
                        "steps": [_patch(loser["account_id"], {"status": "Needs Review",
                                  "_reason": f"Possible duplicate of {kept['account_id']} ({kept['name']}); has billing history, so a person should decide"})],
                        "depends_on": deps, "evidence": base_ev,
                    })
                else:
                    p = add({
                        "type": "DUPLICATE", "target": loser["account_id"], "subtypes": ["duplicate"],
                        "location_slug": slug, "account_id": loser["account_id"], "confidence": row["match_confidence"],
                        "title": f"Mark '{loser['name']}' as a duplicate of '{kept['name']}'",
                        "summary": f"Same facility ({', '.join(next(x for a, x in linked if a is loser)['keys'])}). No billing history. {rank_note or ''}",
                        "steps": [_patch(loser["account_id"], {"duplicate_of_account": kept["account_id"], "status": "Inactive",
                                  "_reason": f"Duplicate of {kept['account_id']} ({kept['name']}); same facility on Bellhaven website"})],
                        "depends_on": deps, "evidence": base_ev,
                    })
                row["proposal_ids"].append(p["id"])
                if "duplicate" not in row["fixes"] and p["type"] in ("DUPLICATE", "FLAG_REVIEW"):
                    row["fixes"].append("duplicate")
                if p["type"] == "CHOW_LINK" and "chow" not in row["fixes"]:
                    row["fixes"].append("chow")
        except UnsafeFinancials as e:
            p = add(_blocked_card(slug, str(e), by_id, "Billing figures are blank or unreadable"))
            row["proposal_ids"].append(p["id"])
            row["fixes"].append("blocked")
        row["class"] = "MATCH_NEEDS_FIX" if row["proposal_ids"] or row["detail"].strip() else "MATCH_OK"

    # ---------------- Bellhaven accounts no website location links to
    for item in m["not_on_site"]:
        a = by_id[item["account_id"]]
        row = {"kind": "account", "slug": None, "name": a["name"], "city": a["billing_city"], "state": a["billing_state"],
               "class": "NOT_ON_WEBSITE", "match_confidence": None, "fixes": [], "kept_account": a["account_id"],
               "other_accounts": item["buyers"], "lookalikes": [], "proposal_ids": [],
               "detail": "SOLD" if item["buyers"] else "UNKNOWN"}
        classification.append(row)
        if resolved(a):
            row["detail"] += " (already settled)"
            continue
        av = _acct_view(a, contacts_by_acct)
        try:
            if len(item["buyers"]) > 1:
                names = ", ".join(f"{b} ({by_id[b]['name']})" for b in sorted(item["buyers"]))
                p = add({
                    "type": "FLAG_REVIEW", "target": a["account_id"], "subtypes": ["sold"],
                    "location_slug": None, "account_id": a["account_id"], "confidence": None,
                    "title": f"Needs Review: '{a['name']}' has several possible successor accounts",
                    "summary": f"Not on the Bellhaven website; more than one other operator's account is at its address: {names}.",
                    "steps": [_patch(a["account_id"], {"status": "Needs Review",
                              "_reason": f"Not on Bellhaven website; several possible successors at same address: {names}"})],
                    "depends_on": [], "evidence": {"account": av},
                })
            elif item["buyers"]:
                buyer = by_id[item["buyers"][0]]
                bv = _acct_view(buyer, contacts_by_acct)
                chk = chow_check_text(a)
                if needs_chow(a):
                    p = add({
                        "type": "CHOW_LINK", "target": a["account_id"], "subtypes": ["chow", "sold"],
                        "location_slug": None, "account_id": a["account_id"], "confidence": "high",
                        "title": f"Change of ownership: '{a['name']}' → existing '{buyer['name']}'",
                        "summary": (f"Not on the Bellhaven website. '{buyer['name']}' ({buyer['parent_name']}) is at the same address, "
                                    f"so the facility was sold. Billing history → old account untouched except chow_current_account "
                                    f"(D1: the new owner's account already exists, so none is created)."),
                        "steps": [_patch(a["account_id"], {"chow_current_account": buyer["account_id"]})],
                        "depends_on": [], "evidence": {"account": av, "buyer": bv, "chow_check": chk},
                    })
                else:
                    p = add({
                        "type": "FLAG_REVIEW", "target": a["account_id"], "subtypes": ["sold"],
                        "location_slug": None, "account_id": a["account_id"], "confidence": "high",
                        "title": f"Needs Review: '{a['name']}' appears sold to {buyer['parent_name']}",
                        "summary": f"Not on the Bellhaven website; '{buyer['name']}' is at the same address.",
                        "steps": [_patch(a["account_id"], {"status": "Needs Review",
                                  "_reason": f"Not on Bellhaven website; appears sold ({buyer['account_id']} {buyer['name']} at same address)"})],
                        "depends_on": [], "evidence": {"account": av, "buyer": bv, "chow_check": chk},
                    })
            else:
                p = add({
                    "type": "FLAG_REVIEW", "target": a["account_id"], "subtypes": ["not_on_website"],
                    "location_slug": None, "account_id": a["account_id"], "confidence": None,
                    "title": f"Needs Review: '{a['name']}' is not on the Bellhaven website",
                    "summary": "Under Bellhaven in the CRM, but no website location matches it and no other operator's account is at its address. Missing from the website is not proof of closure (D2), so a person should decide.",
                    "steps": [_patch(a["account_id"], {"status": "Needs Review",
                              "_reason": "Not on Bellhaven website; no successor account found"})],
                    "depends_on": [], "evidence": {"account": av},
                })
        except UnsafeFinancials as e:
            p = add(_blocked_card(None, str(e), by_id, "Billing figures are blank or unreadable"))
        row["proposal_ids"].append(p["id"])
        row["fixes"] = p["subtypes"]

    check_invariants(proposals, classification, locations, accounts, m)
    return classification, proposals


def _blocked_card(slug, aid, by_id, why):
    a = by_id[aid]
    return {"type": "BLOCKED", "target": f"blocked|{aid}", "subtypes": ["blocked"], "location_slug": slug,
            "account_id": aid, "confidence": None, "title": f"Blocked: '{a['name']}' needs a person to look at it",
            "summary": f"{why} (revenue={a.get('lifetime_revenue')!r}, AR={a.get('outstanding_ar')!r}). The SOP can't be applied safely, so nothing is proposed.",
            "steps": [], "depends_on": [], "evidence": {"account": {k: a.get(k) for k in STALE_FIELDS}}}


# ---------------------------------------------------------------- safety checks (TESTING §5)

def check_invariants(proposals, classification, locations, accounts, m):
    by_id = {a["account_id"]: a for a in accounts}
    errs = []
    slugs = [r["slug"] for r in classification if r["kind"] == "location"]
    if sorted(slugs) != sorted(l["slug"] for l in locations) or len(set(slugs)) != len(slugs):
        errs.append("not every website location is classified exactly once")
    bh = {a["account_id"] for a in accounts if a["parent_id"] == config.BELLHAVEN_PARENT_ID}
    covered = set(m["account_to_location"]) | {x["account_id"] for x in m["not_on_site"]}
    if bh - covered:
        errs.append(f"Bellhaven accounts not classified: {sorted(bh - covered)}")
    touched = {}
    in_scope = bh | set(m["account_to_location"]) | {b for x in m["not_on_site"] for b in x["buyers"]}
    for p in proposals:
        for s in p["steps"]:
            if s["method"] != "PATCH":
                continue
            aid = s["account_id"]
            if aid in touched and touched[aid] != p["id"]:
                errs.append(f"account {aid} is in two cards ({touched[aid]}, {p['id']})")
            touched[aid] = p["id"]
            a = by_id.get(aid)
            if a is None or aid not in in_scope:
                errs.append(f"card {p['id']} touches out-of-scope account {aid}")
                continue
            if "parent_id" in s["body"]:
                try:
                    if needs_chow(a):
                        errs.append(f"card {p['id']} changes parent of {aid}, which has revenue and AR (SOP)")
                except UnsafeFinancials:
                    errs.append(f"card {p['id']} changes parent of {aid} with unreadable billing figures")
            if p["type"] in ("CHOW_NEW", "CHOW_LINK") and set(s["body"]) != {"chow_current_account"}:
                errs.append(f"card {p['id']} writes more than chow_current_account on old account {aid}")
            if p["type"] == "DUPLICATE" and has_revenue(a):
                errs.append(f"card {p['id']} inactivates {aid}, which has billing history")
            for k in s["body"]:
                if k == "status" and s["body"][k] not in config.VALID_STATUSES:
                    errs.append(f"card {p['id']} uses invalid status {s['body'][k]!r}")
    ids = [p["id"] for p in proposals]
    if len(set(ids)) != len(ids):
        errs.append("two cards share an ID")
    if errs:
        raise InvariantError("; ".join(errs))


# ---------------------------------------------------------------- queue + output

def queue_status(proposals, decisions=None):
    """Attach decision state; settled cards leave the queue (re-run safety)."""
    decisions = decisions if decisions is not None else state.latest()
    by_id = {p["id"]: p for p in proposals}
    for p in proposals:
        d = decisions.get(p["id"])
        p["decision"] = d["outcome"] if d else None
        p["settled"] = bool(d and d["outcome"] in state.SETTLED)
        waiting, blocked = [], []
        for dep in p["depends_on"]:
            dd = decisions.get(dep["id"])
            got = dd["outcome"] if dd else None
            if got == dep["needs"]:
                continue
            if got in state.SETTLED:
                blocked.append(f"card {dep['id']} was {got} (needed {dep['needs']})")
            else:
                waiting.append(dep["id"])
        p["waiting_on"], p["blocked_by"] = waiting, blocked
        p["approvable"] = bool(p["steps"] or p["type"] == "POSSIBLE_MATCH") and not waiting and not blocked \
            and not p["settled"] and p["type"] != "BLOCKED"
    queue = [p for p in proposals if not p["settled"]]
    if len(queue) > config.PROPOSAL_CEILING:
        raise InvariantError(f"{len(queue)} open cards exceeds the ceiling of {config.PROPOSAL_CEILING}")
    return queue


def run(out_dir=None):
    out_dir = out_dir or config.OUT_DIR
    load = lambda f: json.load(open(os.path.join(out_dir, f)))
    classification, proposals = build(load("locations.json"), load("crm_accounts.json"),
                                      load("crm_contacts.json"), state.load_overrides())
    queue = queue_status(proposals)
    prev_path = os.path.join(out_dir, "proposals.json")
    previous = {p["id"] for p in json.load(open(prev_path))} if os.path.exists(prev_path) else set()
    state.write_json(prev_path, proposals)
    state.write_json(os.path.join(out_dir, "classification.json"), classification)
    with open(os.path.join(out_dir, "classification.csv"), "w", newline="") as f:
        cols = ["kind", "slug", "name", "city", "state", "class", "match_confidence", "fixes", "kept_account",
                "other_accounts", "lookalikes", "proposal_ids", "detail"]
        w = csv.DictWriter(f, fieldnames=cols)
        w.writeheader()
        for r in classification:
            w.writerow({k: "|".join(v) if isinstance(v, list) else v for k, v in r.items()})
    new = [p for p in queue if p["id"] not in previous]
    decided = sum(1 for r in state.latest().values() if r["outcome"] in state.SETTLED)
    summary = {c: sum(1 for r in classification if r["class"] == c)
               for c in ["MATCH_OK", "MATCH_NEEDS_FIX", "NO_CRM_ACCOUNT", "NOT_ON_WEBSITE"]}
    print(f"propose: {summary}")
    print(f"propose: {len(new)} new cards since the last run · {len(queue)} open · "
          f"{decided} decided cards (applied or rejected), none re-proposed")
    return summary, proposals, queue


if __name__ == "__main__":
    try:
        run()
    except (InvariantError, UnsafeFinancials) as e:
        sys.exit(f"propose FAILED safety check: {e}")
