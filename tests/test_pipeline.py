"""Golden regression, SOP and safety rules, re-run safety, and end-to-end approval against FakeCRM."""
import ast
import copy
import json
import os
import re
import threading

import pytest

import apply
import config
import crm_write
import propose
import state
from conftest import ROOT

BH = config.BELLHAVEN_PARENT_ID
MARIETTA, TIFFIN, SANDUSKY, MILLSTONE = "001A34WFSUYHCRBLFT", "001U6RW32TY0WSXZZB", "001SXSF4ELF0Z2LGDM", "0017JP8Z1UQ763BVK3"
LIMA, KETTERING_KEEP = "001LGFPBJY4N9MB6KL", "0016KTS1UAWBRXS09J"


def build(locations, accounts, contacts, today="2026-12-17"):
    return propose.build(locations, accounts, contacts, state.load_overrides(), today=today)


def queue(env, locations, contacts, today="2026-12-17"):
    _, props = build(locations, env.snapshot(), contacts, today)
    return props, propose.queue_status(props)


def card(props, ptype, target=None, account=None):
    for p in props:
        if p["type"] == ptype and (target is None or p["target"] == target) and (account is None or p["account_id"] == account):
            return p
    raise AssertionError(f"no {ptype} card for {target or account}")


# ---------------------------------------------------------------- golden regression
def test_golden_queue_matches_verified_baseline(locations, raw_accounts, raw_contacts):
    gold = json.load(open(os.path.join(ROOT, "tests/golden/expected_queue.json")))
    cls, props = propose.build(locations, raw_accounts, raw_contacts, {}, today="2026-12-17")
    got = sorted([{"id": p["id"], "type": p["type"], "target": p["target"],
                   "calls": [[s["method"], s["path"], {k: v for k, v in s["body"].items() if k != "note"}] for s in p["steps"]],
                   "depends_on": p["depends_on"]} for p in props], key=lambda c: (c["type"], c["target"]))
    assert got == gold["cards"]
    got_cls = {(r["slug"] or r["kept_account"]): {"class": r["class"], "confidence": r["match_confidence"],
                                                  "fixes": r["fixes"], "kept": r["kept_account"]} for r in cls}
    assert got_cls == gold["classification"]


def test_brief_buckets(locations, raw_accounts, raw_contacts):
    cls, _ = propose.build(locations, raw_accounts, raw_contacts, {})
    count = lambda c: sum(1 for r in cls if r["class"] == c)
    assert (count("MATCH_OK"), count("MATCH_NEEDS_FIX"), count("NO_CRM_ACCOUNT"), count("NOT_ON_WEBSITE")) == (12, 19, 4, 3)


def test_ids_stable_across_days(locations, raw_accounts, raw_contacts):
    _, d1 = propose.build(locations, raw_accounts, raw_contacts, {}, today="2026-12-17")
    _, d2 = propose.build(locations, raw_accounts, raw_contacts, {}, today="2026-12-18")
    assert [p["id"] for p in d1] == [p["id"] for p in d2]


# ---------------------------------------------------------------- SOP outcomes on the real data
def test_sop_outcomes(locations, raw_accounts, raw_contacts):
    _, props = propose.build(locations, raw_accounts, raw_contacts, {})
    for old in (MARIETTA, TIFFIN):
        p = card(props, "CHOW_NEW", account=old)
        assert p["steps"][0]["method"] == "POST" and p["steps"][0]["body"]["parent_id"] == BH
        assert p["steps"][1]["body"] == {"chow_current_account": "{{step1.account_id}}"}
    assert card(props, "CHOW_LINK", account=SANDUSKY)["steps"][0]["body"] == {"chow_current_account": MILLSTONE}
    assert card(props, "REPARENT", account=LIMA)["steps"][0]["body"]["parent_id"] == BH     # $47k revenue, $0 AR


# ---------------------------------------------------------------- safety rules
def test_duplicate_guard_billing_loser_becomes_chow_link(locations, raw_accounts, raw_contacts):
    accts = copy.deepcopy(raw_accounts)
    loser = next(a for a in accts if a["account_id"] == "0011AB44D05WLA9HTX")   # Cedar Trail of Monroe
    loser.update(lifetime_revenue=9000, outstanding_ar=400)
    _, props = propose.build(locations, accts, raw_contacts, {})
    assert card(props, "CHOW_LINK", account=loser["account_id"])
    assert not [p for p in props if p["type"] == "DUPLICATE" and p["account_id"] == loser["account_id"]]


def test_duplicate_guard_revenue_only_loser_goes_to_needs_review(locations, raw_accounts, raw_contacts):
    accts = copy.deepcopy(raw_accounts)
    next(a for a in accts if a["account_id"] == "0011AB44D05WLA9HTX").update(lifetime_revenue=9000, outstanding_ar=0)
    _, props = propose.build(locations, accts, raw_contacts, {})
    p = card(props, "FLAG_REVIEW", account="0011AB44D05WLA9HTX")
    assert p["steps"][0]["body"]["status"] == "Needs Review"


def test_blank_financials_block_instead_of_defaulting_to_zero(locations, raw_accounts, raw_contacts):
    accts = copy.deepcopy(raw_accounts)
    next(a for a in accts if a["account_id"] == LIMA)["outstanding_ar"] = None
    _, props = propose.build(locations, accts, raw_contacts, {})
    assert card(props, "BLOCKED", account=LIMA)["steps"] == []
    assert not [p for p in props if p["type"] == "REPARENT" and p["account_id"] == LIMA]


def test_invariant_refuses_parent_change_on_billing_account(raw_accounts):
    p = {"id": "x", "type": "REPARENT", "steps": [{"method": "PATCH", "account_id": MARIETTA, "body": {"parent_id": BH}}]}
    m = {"account_to_location": {MARIETTA: "x"}, "not_on_site": []}
    with pytest.raises(propose.InvariantError, match="SOP"):
        propose.check_invariants([p], [], [], raw_accounts, m)


def test_invariant_refuses_extra_fields_on_chow_old_account(raw_accounts):
    p = {"id": "x", "type": "CHOW_LINK", "steps": [{"method": "PATCH", "account_id": SANDUSKY,
                                                     "body": {"chow_current_account": MILLSTONE, "status": "Inactive"}}]}
    m = {"account_to_location": {}, "not_on_site": [{"account_id": SANDUSKY, "buyers": [MILLSTONE]}]}
    with pytest.raises(propose.InvariantError, match="more than chow_current_account"):
        propose.check_invariants([p], [], [], raw_accounts, m)


def test_zip_typo_still_matches(locations, raw_accounts, raw_contacts):
    _, props = propose.build(locations, raw_accounts, raw_contacts, {})
    p = card(props, "UPDATE", account="001CF3LDWVRGL09P4F")          # Portsmouth: CRM zip 45626
    assert p["steps"][0]["body"]["billing_zip"] == "45662"
    assert not [x for x in props if x["type"] == "CREATE" and x["target"] == "bellhaven-of-portsmouth"]


def test_phone_is_never_written(locations, raw_accounts, raw_contacts):
    _, props = propose.build(locations, raw_accounts, raw_contacts, {})
    assert not [p for p in props for s in p["steps"] if "phone" in s["body"]]


# ---------------------------------------------------------------- §0: nothing written without an approved card
def _py_files():
    for f in sorted(os.listdir(ROOT)):
        if f.endswith(".py"):
            yield f, ast.parse(open(os.path.join(ROOT, f)).read())


def test_single_write_path():
    """AST scan: no module but crm_write.py makes any .post/.patch/.put/.delete/.request call
    (Flask route decorators like @app.post are not calls that send anything)."""
    offenders = []
    for f, tree in _py_files():
        decorators = {id(d) for n in ast.walk(tree) if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)) for d in n.decorator_list}
        for n in ast.walk(tree):
            if (isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute)
                    and n.func.attr in ("post", "patch", "put", "delete", "request") and id(n) not in decorators):
                if f != "crm_write.py":
                    offenders.append(f"{f}:{n.lineno} .{n.func.attr}(")
    assert offenders == []
    importers, callers = [], []
    for f, tree in _py_files():
        for n in ast.walk(tree):
            if isinstance(n, ast.Import) and any(a.name == "crm_write" for a in n.names):
                importers.append(f)
            if isinstance(n, ast.ImportFrom) and n.module in ("crm_write", "apply"):
                importers.append(f + " (from-import)")
            if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute) and n.func.attr == "approve" and f != "apply.py":
                callers.append(f)
    assert importers == ["apply.py"]
    assert sorted(set(callers)) == ["app.py"]


def test_write_client_refuses_without_approval(env, locations, raw_contacts):
    props, _ = queue(env, locations, raw_contacts)
    p = card(props, "REPARENT", account=LIMA)
    with pytest.raises(crm_write.NotApproved):
        crm_write.send(p, 0, p["steps"][0]["body"])
    assert env.writes == []


def test_approval_covers_only_what_was_shown(env, locations, raw_contacts):
    props, _ = queue(env, locations, raw_contacts)
    p = card(props, "REPARENT", account=LIMA)
    state.append({"proposal_id": p["id"], "outcome": "approved", "reviewer": "t", "calls_hash": p["calls_hash"]})
    tampered = copy.deepcopy(p)
    tampered["steps"][0]["body"]["status"] = "Inactive"
    with pytest.raises(crm_write.NotApproved):
        crm_write.send(tampered, 0, tampered["steps"][0]["body"])
    with pytest.raises(crm_write.NotApproved):
        crm_write.send(p, 0, {**p["steps"][0]["body"], "status": "Inactive"})
    assert env.writes == []


def test_one_card_one_approval_and_dependencies(env, locations, raw_contacts):
    props, q = queue(env, locations, raw_contacts)
    keep = card(props, "REPARENT", account=KETTERING_KEEP)
    dups = [p for p in q if p["type"] == "DUPLICATE" and p["depends_on"]]
    assert len(dups) == 2 and all(not p["approvable"] and p["waiting_on"] == [keep["id"]] for p in dups)
    assert apply.approve(keep, "t")["outcome"] == "applied"
    assert len(env.writes) == 1                                       # only the approved card wrote
    props, q = queue(env, locations, raw_contacts)
    assert all(p["approvable"] for p in q if p["type"] == "DUPLICATE" and p["depends_on"])


def test_daily_job_and_page_loads_never_write(env, locations, raw_contacts, monkeypatch, tmp_path):
    """Runs the real daily job (pull -> scrape -> propose, via POST /run) and loads every page."""
    import app as review_app
    import pull
    import scrape as scrape_mod
    from conftest import site_fetch
    out = tmp_path / "out"
    out.mkdir()
    monkeypatch.setattr(config, "OUT_DIR", str(out))
    monkeypatch.setattr(pull, "main", lambda: [json.dump(env.snapshot(), open(out / "crm_accounts.json", "w")),
                                               json.dump(raw_contacts, open(out / "crm_contacts.json", "w"))])
    monkeypatch.setattr(scrape_mod, "http_fetch", site_fetch)
    monkeypatch.setattr(scrape_mod.scrape, "__defaults__", (site_fetch,))
    c = review_app.app.test_client()
    r = c.post("/run")
    assert r.status_code == 302 and "FAILED" not in r.headers["Location"]
    props = json.load(open(out / "proposals.json"))
    assert len(props) == 31
    for url in ["/", "/classification", "/queue", "/activity"] + [f"/card/{p['id']}" for p in props]:
        assert c.get(url).status_code == 200
    assert env.writes == []
    approve_rules = [r.rule for r in review_app.app.url_map.iter_rules() if "approve" in r.rule]
    assert approve_rules == ["/card/<pid>/approve"]                   # no bulk approve
    assert all("GET" not in r.methods for r in review_app.app.url_map.iter_rules() if "approve" in r.rule or "reject" in r.rule)


def test_double_click_sends_once(env, locations, raw_contacts):
    props, q = queue(env, locations, raw_contacts)
    p = card(q, "CREATE", target="bellhaven-of-batavia")
    lock = apply._lock(p["id"])
    lock.acquire()
    try:
        with pytest.raises(apply.Busy):
            apply.approve(p, "t")
    finally:
        lock.release()
    assert apply.approve(p, "t")["outcome"] == "applied"
    assert apply.approve(p, "t")["note"] == "already decided"
    assert len([w for w in env.writes if w[0] == "POST"]) == 1


# ---------------------------------------------------------------- end-to-end: each type writes exactly what's shown
def test_approve_all_then_rerun_proposes_nothing(env, locations, raw_contacts):
    before = {a["account_id"]: a for a in env.snapshot()}
    for _ in range(3):                                   # dependencies unlock on later passes
        props, q = queue(env, locations, raw_contacts)
        for p in q:
            if p["type"] == "POSSIBLE_MATCH":
                apply.reject(p, "t", "different facility")
            elif p["approvable"]:
                assert apply.approve(p, "t")["outcome"] == "applied", p["title"]
    props, q = queue(env, locations, raw_contacts)
    assert q == [] and [p for p in props if not p["settled"]] == []
    after = env.accounts
    # change-of-ownership old accounts: unchanged except chow_current_account
    for old in (MARIETTA, TIFFIN, SANDUSKY):
        diff = {k for k in before[old] if before[old][k] != after[old][k]}
        assert diff == {"chow_current_account"}, (old, diff)
    assert after[SANDUSKY]["chow_current_account"] == MILLSTONE
    new_marietta = after[after[MARIETTA]["chow_current_account"]]
    assert new_marietta["parent_id"] == BH and new_marietta["name"] == "Bellhaven of Marietta"
    assert after[LIMA]["parent_id"] == BH
    assert after["001QU150PM4Z15UA71"]["duplicate_of_account"] == "001EGU7BMJ942ZTRE6"
    assert after["001QU150PM4Z15UA71"]["status"] == "Inactive"
    assert after["00116ETS45BL7DTQP7"]["status"] == "Needs Review"
    bh_active = [a for a in after.values() if a["parent_id"] == BH and a["status"] == "Active"]
    assert len(bh_active) == 36          # 35 website communities + Sandusky (kept as-is per SOP)


def test_reject_then_rerun_and_unrelated_edit_does_not_resurface(env, locations, raw_contacts):
    props, q = queue(env, locations, raw_contacts)
    p = card(q, "UPDATE", account="00191H7JR16471SZ34")              # Sycamore Ridge rename
    apply.reject(p, "t", "keep CRM name")
    env.accounts["00191H7JR16471SZ34"]["phone"] = "(000) 000-0000"   # unrelated edit
    props, q = queue(env, locations, raw_contacts)
    assert p["id"] not in [x["id"] for x in q]


def test_website_change_brings_a_decided_item_back(env, locations, raw_contacts):
    props, q = queue(env, locations, raw_contacts)
    p = card(q, "UPDATE", account="00191H7JR16471SZ34")
    apply.reject(p, "t")
    locs = copy.deepcopy(locations)
    next(l for l in locs if l["slug"] == "bellhaven-at-sycamore-ridge")["name"] = "Bellhaven Sycamore Ridge Village"
    _, props2 = build(locs, env.snapshot(), raw_contacts)
    q2 = propose.queue_status(props2)
    new = card(q2, "UPDATE", account="00191H7JR16471SZ34")
    assert new["id"] != p["id"]


def test_stale_when_ar_changes_before_approval(env, locations, raw_contacts):
    props, q = queue(env, locations, raw_contacts)
    p = card(q, "REPARENT", account=LIMA)
    env.accounts[LIMA]["outstanding_ar"] = 500                       # now the SOP forbids moving it
    r = apply.approve(p, "t")
    assert r["outcome"] == "stale" and env.writes == []
    props, q = queue(env, locations, raw_contacts)                    # next run: CHOW_NEW instead
    assert card(q, "CHOW_NEW", account=LIMA)


def test_crash_mid_chow_retry_creates_only_one_account(env, locations, raw_contacts):
    props, q = queue(env, locations, raw_contacts)
    p = card(q, "CHOW_NEW", account=MARIETTA)
    env.fail_next[("PATCH", f"/accounts/{MARIETTA}")] = 500
    r = apply.approve(p, "t")
    assert r["outcome"] == "partial"
    assert env.accounts[MARIETTA]["chow_current_account"] == ""
    # failure voids the approval: nothing more can be sent without a new click
    with pytest.raises(crm_write.NotApproved):
        crm_write.send(p, 1, {"chow_current_account": "x"})
    # Path A: reviewer clicks Approve again on the same card → resumes, reuses the created account.
    p["approvable"] = True
    assert apply.approve(p, "t")["outcome"] == "applied"
    assert len([w for w in env.writes if w[0] == "POST"]) == 1
    assert env.accounts[MARIETTA]["chow_current_account"].startswith("001NEW")


def test_crash_mid_chow_next_run_links_instead_of_duplicating(env, locations, raw_contacts):
    props, q = queue(env, locations, raw_contacts)
    p = card(q, "CHOW_NEW", account=MARIETTA)
    env.fail_next[("PATCH", f"/accounts/{MARIETTA}")] = 500
    assert apply.approve(p, "t")["outcome"] == "partial"
    new_id = next(a["account_id"] for a in env.accounts.values() if a.get("created_by_candidate"))
    # Path B: the daily run sees the new Bellhaven account + the old billing account at one address.
    # Duplicate guard: the old account (revenue + AR) gets CHOW_LINK, never DUPLICATE/Inactive, and no second create.
    props, q = queue(env, locations, raw_contacts)
    link = card(q, "CHOW_LINK", account=MARIETTA)
    assert link["steps"][0]["body"] == {"chow_current_account": new_id}
    assert not [x for x in q if x["account_id"] == MARIETTA and x["type"] == "DUPLICATE"]
    assert not [x for x in q if x["type"] in ("CREATE", "CHOW_NEW") and x.get("location_slug") == "bellhaven-of-marietta"]
    assert apply.approve(link, "t")["outcome"] == "applied"
    assert len([w for w in env.writes if w[0] == "POST"]) == 1
    assert env.accounts[MARIETTA]["chow_current_account"] == new_id


def test_failed_approval_comes_back(env, locations, raw_contacts):
    props, q = queue(env, locations, raw_contacts)
    p = card(q, "FLAG_REVIEW", account="0016PVXH4B25HWR7QE")
    env.fail_next[("PATCH", "/accounts/0016PVXH4B25HWR7QE")] = 503
    assert apply.approve(p, "t")["outcome"] == "approved_failed"
    props, q = queue(env, locations, raw_contacts)
    assert card(q, "FLAG_REVIEW", account="0016PVXH4B25HWR7QE")["id"] == p["id"]


def test_possible_match_never_writes(env, locations, raw_contacts):
    props, q = queue(env, locations, raw_contacts)
    pm = card(q, "POSSIBLE_MATCH", target="bellhaven-at-union-square|001GNU41AVXZRLLJ9P")
    create = card(q, "CREATE", target="bellhaven-at-union-square")
    assert not create["approvable"] and create["waiting_on"] == [pm["id"]]
    apply.reject(pm, "t", "different street, administrator and operator")
    assert env.writes == []
    props, q = queue(env, locations, raw_contacts)
    assert not [p for p in q if p["type"] == "POSSIBLE_MATCH" and "union-square" in p["target"]]
    assert card(q, "CREATE", target="bellhaven-at-union-square")["approvable"]


def test_possible_match_approve_links_on_next_run(env, locations, raw_contacts):
    props, q = queue(env, locations, raw_contacts)
    pm = card(q, "POSSIBLE_MATCH", target="bellhaven-at-union-square|001GNU41AVXZRLLJ9P")
    assert apply.approve(pm, "t")["outcome"] == "applied" and env.writes == []
    props, q = queue(env, locations, raw_contacts)
    assert card(q, "REPARENT", account="001GNU41AVXZRLLJ9P")         # $0 history → direct move
    assert not [p for p in q if p["type"] == "CREATE" and p["target"] == "bellhaven-at-union-square"]


def test_decision_log_is_one_json_object_per_line(env, locations, raw_contacts):
    props, q = queue(env, locations, raw_contacts)
    apply.approve(card(q, "REPARENT", account=LIMA), "t")
    for line in open(config.DECISIONS_LOG):
        json.loads(line)
