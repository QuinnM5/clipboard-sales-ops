"""Regression tests for the defects found by the independent code review."""
import copy
import json

import pytest

import apply
import config
import crm_write
import propose
import state
from test_pipeline import BH, LIMA, MARIETTA, card, queue


def test_two_locations_at_one_address_each_get_their_own_account(env, locations, raw_contacts):
    locs = copy.deepcopy(locations)
    batavia = next(l for l in locs if l["slug"] == "bellhaven-of-batavia")
    locs.append({**batavia, "slug": "bellhaven-of-batavia-memory-care", "name": "Bellhaven of Batavia Memory Care",
                 "care_offerings": ["Memory Support"]})
    for _ in range(2):
        _, props = propose.build(locs, env.snapshot(), raw_contacts, state.load_overrides())
        for p in propose.queue_status(props):
            if p["type"] == "CREATE" and "batavia" in p["target"] and p["approvable"]:
                assert apply.approve(p, "t")["outcome"] == "applied"
    created = [a for a in env.accounts.values() if a.get("created_by_candidate") and "Batavia" in a["name"]]
    assert sorted(a["name"] for a in created) == ["Bellhaven of Batavia", "Bellhaven of Batavia Memory Care"]
    # and the next run doesn't crash: each account links to the location with its own name
    cls, props = propose.build(locs, env.snapshot(), raw_contacts, state.load_overrides())
    rows = {r["slug"]: r for r in cls if r["kind"] == "location"}
    assert rows["bellhaven-of-batavia"]["class"] == rows["bellhaven-of-batavia-memory-care"]["class"] == "MATCH_OK"


def test_shared_account_with_ambiguous_names_is_blocked_not_crashing(locations, raw_accounts, raw_contacts):
    locs = copy.deepcopy(locations)
    goshen = next(l for l in locs if l["slug"] == "bellhaven-of-goshen")
    locs.append({**goshen, "slug": "goshen-campus-east", "name": "Goshen Campus East"})
    goshen["name"] = "Goshen Campus West"
    cls, props = propose.build(locs, raw_accounts, raw_contacts, {})
    blocked = [p for p in props if p["type"] == "BLOCKED" and "goshen" in p["target"]]
    assert len(blocked) == 2 and all(p["steps"] == [] for p in blocked)


def test_sold_link_ignores_inactive_and_flags_several_buyers(locations, raw_accounts, raw_contacts):
    accts = copy.deepcopy(raw_accounts)
    alliance = next(a for a in accts if a["account_id"] == "00116ETS45BL7DTQP7")
    alliance.update(lifetime_revenue=5000, outstanding_ar=100)
    other = {**alliance, "account_id": "001OLDINACTIVE0001", "name": "Old Alliance", "status": "Inactive",
             "parent_id": "001YRHHXQ5HJ0TCL2U", "parent_name": "Millstone", "lifetime_revenue": 0, "outstanding_ar": 0}
    live = {**other, "account_id": "001LIVEBUYER000001", "name": "Millstone Alliance", "status": "Active"}
    _, props = propose.build(locations, accts + [other, live], raw_contacts, {})
    p = card(props, "CHOW_LINK", account="00116ETS45BL7DTQP7")
    assert p["steps"][0]["body"]["chow_current_account"] == "001LIVEBUYER000001"
    second = {**live, "account_id": "001LIVEBUYER000002", "name": "Another Alliance"}
    _, props = propose.build(locations, accts + [other, live, second], raw_contacts, {})
    assert card(props, "FLAG_REVIEW", account="00116ETS45BL7DTQP7")["steps"][0]["body"]["status"] == "Needs Review"


def test_approval_refused_when_card_changed_since_it_was_opened(env, locations, raw_contacts, monkeypatch, tmp_path):
    import app as review_app
    props, q = queue(env, locations, raw_contacts)
    out = tmp_path / "out"
    out.mkdir()
    json.dump(props, open(out / "proposals.json", "w"))
    monkeypatch.setattr(config, "OUT_DIR", str(out))
    p = card(q, "REPARENT", account=LIMA)
    c = review_app.app.test_client()
    r = c.post(f"/card/{p['id']}/approve", data={"reviewer": "t", "calls_hash": "stale-version"})
    assert "changed+since" in r.headers["Location"] and env.writes == []
    r = c.post(f"/card/{p['id']}/approve", data={"reviewer": "t", "calls_hash": p["calls_hash"]})
    assert len(env.writes) == 1


def test_placeholder_must_be_the_id_this_card_created(env, locations, raw_contacts):
    props, q = queue(env, locations, raw_contacts)
    p = card(q, "CHOW_NEW", account=MARIETTA)
    state.append({"proposal_id": p["id"], "outcome": "approved", "reviewer": "t", "calls_hash": p["calls_hash"]})
    with pytest.raises(crm_write.NotApproved):
        crm_write.send(p, 1, {"chow_current_account": LIMA})          # step 1 never ran
    assert env.writes == []


def test_network_error_is_logged_and_card_comes_back(env, locations, raw_contacts, monkeypatch):
    props, q = queue(env, locations, raw_contacts)
    p = card(q, "REPARENT", account=LIMA)
    def boom(*a):
        raise crm_write.WriteError(0, "network error: timed out")
    monkeypatch.setattr(crm_write, "TRANSPORT", boom)
    assert apply.approve(p, "t")["outcome"] == "approved_failed"
    assert state.latest()[p["id"]]["outcome"] == "approved_failed"
    props, q = queue(env, locations, raw_contacts)
    assert card(q, "REPARENT", account=LIMA)["id"] == p["id"]


def test_reject_waits_for_an_in_flight_approve(env, locations, raw_contacts):
    props, q = queue(env, locations, raw_contacts)
    p = card(q, "REPARENT", account=LIMA)
    lock = apply._lock(p["id"])
    lock.acquire()
    try:
        with pytest.raises(apply.Busy):
            apply.reject(p, "t")
    finally:
        lock.release()


def test_verify_uses_logged_calls_after_rerun(env, locations, raw_contacts):
    props, q = queue(env, locations, raw_contacts)
    p = card(q, "REPARENT", account=LIMA)
    apply.approve(p, "t")
    props, q = queue(env, locations, raw_contacts)                    # the card is no longer rebuilt...
    assert p["id"] not in {x["id"] for x in props}
    logged = state.decided_card(p["id"])                              # ...but the approved calls are in the log
    assert logged["steps"] == p["steps"] and logged["calls_hash"] == p["calls_hash"]


def test_overview_counts_decisions_after_rerun(env, locations, raw_contacts, monkeypatch, tmp_path):
    """Found in the rehearsal: approved/rejected counts dropped to 0 once decided cards stopped being rebuilt."""
    import app as review_app
    props, q = queue(env, locations, raw_contacts)
    apply.approve(card(q, "REPARENT", account=LIMA), "t")
    apply.reject(card(q, "UPDATE", account="00191H7JR16471SZ34"), "t")
    props, q = queue(env, locations, raw_contacts)                 # re-run: Lima's card is no longer rebuilt
    out = tmp_path / "out"
    out.mkdir()
    json.dump(props, open(out / "proposals.json", "w"))
    json.dump([], open(out / "classification.json", "w"))
    monkeypatch.setattr(config, "OUT_DIR", str(out))
    html = review_app.app.test_client().get("/").data.decode()
    import re
    nums = re.findall(r'class="n"[^>]*>(\d+)<', html)
    assert nums[-2:] == ["1", "1"]                                 # approved and written, rejected


def test_banner_shows_this_clicks_outcome_not_an_older_record(env, locations, raw_contacts, monkeypatch, tmp_path):
    import app as review_app
    props, q = queue(env, locations, raw_contacts)
    out = tmp_path / "out"
    out.mkdir()
    json.dump(props, open(out / "proposals.json", "w"))
    monkeypatch.setattr(config, "OUT_DIR", str(out))
    p = card(q, "REPARENT", account=LIMA)
    env.accounts[LIMA]["note"] = "edited by someone"               # first click goes stale (logged)
    c = review_app.app.test_client()
    c.post(f"/card/{p['id']}/approve", data={"reviewer": "t", "calls_hash": p["calls_hash"]})
    r = c.post(f"/card/{p['id']}/approve", data={"reviewer": "t", "calls_hash": "old"}, follow_redirects=True)
    html = r.data.decode()
    assert "changed since you opened it" in html and "✗ stale" not in html


def test_unexpected_post_response_is_logged_and_retry_does_not_duplicate(env, locations, raw_contacts, monkeypatch):
    props, q = queue(env, locations, raw_contacts)
    p = card(q, "CREATE", target="bellhaven-of-batavia")
    real = env.transport
    def odd(method, path, body):
        status, data = real(method, path, body)
        return (status, {"data": [data]}) if method == "POST" else (status, data)   # unexpected shape
    monkeypatch.setattr(crm_write, "TRANSPORT", odd)
    r = apply.approve(p, "t")
    assert r["outcome"] in ("partial", "approved_failed")
    assert state.latest()[p["id"]]["outcome"] in ("partial", "approved_failed")  # logged, not left at 'approved'
    monkeypatch.setattr(crm_write, "TRANSPORT", real)
    p["approvable"] = True
    assert apply.approve(p, "t")["outcome"] == "applied"
    assert len([a for a in env.accounts.values() if a["name"] == "Bellhaven of Batavia"]) == 1


def test_wrapped_post_response_id_is_read():
    assert apply._new_id({"data": {"account_id": "A1"}}) == "A1"
    assert apply._new_id({"id": "B2"}) == "B2"
    assert apply._new_id({"data": [1]}) is None


def test_possible_match_approval_banner_says_nothing_was_written(env, locations, raw_contacts, monkeypatch, tmp_path):
    import app as review_app
    props, q = queue(env, locations, raw_contacts)
    out = tmp_path / "out"
    out.mkdir()
    json.dump(props, open(out / "proposals.json", "w"))
    monkeypatch.setattr(config, "OUT_DIR", str(out))
    pm = card(q, "POSSIBLE_MATCH", target="amberly-manor|0015D74ZLRY810RGY5")
    html = review_app.app.test_client().post(f"/card/{pm['id']}/approve",
                                             data={"reviewer": "t", "calls_hash": pm["calls_hash"]}, follow_redirects=True).data.decode()
    assert "Nothing was written" in html and "written to the CRM." not in html
