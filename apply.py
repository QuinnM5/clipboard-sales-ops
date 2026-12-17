"""Apply one approved card. Called only from the review app's Approve handler (ARCHITECTURE §0).

Order: lock the card → re-read every account it touches and compare with what the card was
built from (stale check, includes billing figures) → record the human approval → send each
step through crm_write → record the outcome. A failed or stale attempt is never retried
automatically; the card comes back for a new human click.
"""
import threading

import crm_read
import crm_write
import normalize as N
import propose
import state

_locks = {}
_locks_guard = threading.Lock()


class Busy(RuntimeError):
    pass


def _lock(pid):
    with _locks_guard:
        return _locks.setdefault(pid, threading.Lock())


READ = crm_read.get_account   # tests replace this with FakeCRM
LIST = lambda q: crm_read.get("/accounts", {"q": q, "page_size": 50})["data"]


def find_created(body):
    """Backstop against double creation: an account we created earlier, same parent and address."""
    for a in LIST(body["name"]):
        if (a.get("created_by_candidate") and a.get("parent_id") == body["parent_id"]
                and N.name_basic(a.get("name")) == N.name_basic(body["name"])
                and N.street(a.get("billing_street")) == N.street(body["billing_street"])
                and N.zip5(a.get("billing_zip")) == body["billing_zip"]):
            return a["account_id"]
    return None


def stale_reasons(proposal):
    reasons = []
    for aid, before in proposal.get("before", {}).items():
        now = READ(aid)
        for f, v in before.items():
            if now.get(f) != v:
                reasons.append(f"{aid}.{f} changed: {v!r} → {now.get(f)!r}")
        if any("parent_id" in s["body"] for s in proposal["steps"] if s.get("account_id") == aid):
            try:
                if propose.needs_chow(now):
                    reasons.append(f"{aid} now has revenue and outstanding AR; the SOP forbids moving it")
            except propose.UnsafeFinancials:
                reasons.append(f"{aid} billing figures are unreadable")
    return reasons


def approve(proposal, reviewer, log_path=None):
    """Returns a dict for the UI: outcome, responses, error."""
    if not reviewer:
        raise crm_write.NotApproved("a reviewer name is required")
    lock = _lock(proposal["id"])
    if not lock.acquire(blocking=False):
        raise Busy(f"card {proposal['id']} is already being applied")
    try:
        latest = state.latest(log_path).get(proposal["id"])
        if latest and latest["outcome"] in state.SETTLED:
            return {"outcome": latest["outcome"], "note": "already decided"}
        if not proposal.get("approvable"):
            return {"outcome": "refused", "error": "card is not approvable (waiting, blocked or settled)"}

        if proposal["type"] == "POSSIBLE_MATCH":
            state.append({"proposal_id": proposal["id"], "outcome": "approved", "reviewer": reviewer,
                          "calls_hash": proposal["calls_hash"], "card": card_record(proposal)}, log_path)
            state.save_override(proposal["location_slug"], link=proposal["account_id"])
            state.append({"proposal_id": proposal["id"], "outcome": "applied", "reviewer": reviewer,
                          "responses": [], "detail": "match override saved; no CRM write"}, log_path)
            return {"outcome": "applied", "responses": [], "detail": "Recorded as the same facility. The next pipeline run proposes the fix."}

        stale = stale_reasons(proposal)
        if stale:
            state.append({"proposal_id": proposal["id"], "outcome": "stale", "reviewer": reviewer,
                          "detail": "; ".join(stale), "card": card_record(proposal)}, log_path)
            return {"outcome": "stale", "error": "The CRM changed since this card was built: " + "; ".join(stale)}

        state.append({"proposal_id": proposal["id"], "outcome": "approved", "reviewer": reviewer,
                      "calls_hash": proposal["calls_hash"], "card": card_record(proposal)}, log_path)

        try:
            return _run_steps(proposal, reviewer, log_path)
        except Exception as e:                          # anything unexpected is logged; the card comes back
            _fail(proposal, reviewer, [], f"{type(e).__name__}: {e}", log_path)
            return {"outcome": "approved_failed", "error": f"{type(e).__name__}: {e}"}
    finally:
        lock.release()


def _new_id(data):
    if isinstance(data, dict):
        inner = data.get("data") if isinstance(data.get("data"), dict) else data
        return inner.get("account_id") or inner.get("id")
    return None


def _run_steps(proposal, reviewer, log_path):
    created = state.created_ids(proposal["id"], log_path)
    done = _done_steps(proposal["id"], log_path)
    responses = []
    for i, step in enumerate(proposal["steps"]):
        if i in done:
            responses.append({"step": i + 1, "skipped": "already done in an earlier attempt"})
            continue
        body = {k: (created.get(v[2:-2]) if isinstance(v, str) and v.startswith("{{") else v)
                for k, v in step["body"].items()}
        if any(v is None for v in body.values()):
            _fail(proposal, reviewer, responses, f"step {i + 1}: missing value from an earlier step", log_path)
            return {"outcome": "approved_failed", "responses": responses, "error": "missing value from an earlier step"}
        if step["method"] == "POST":
            existing = created.get(f"step{i + 1}.account_id") or find_created(body)
            if existing:
                created[f"step{i + 1}.account_id"] = existing
                state.append({"proposal_id": proposal["id"], "outcome": "progress", "reviewer": reviewer,
                              "done_step": i, "created": {f"step{i + 1}.account_id": existing},
                              "detail": "reused account created by an earlier attempt"}, log_path)
                responses.append({"step": i + 1, "skipped": f"account already created: {existing}"})
                continue
        try:
            status, data = crm_write.send(proposal, i, body, log_path)
        except Exception as e:                      # any failure is logged, never left dangling
            _fail(proposal, reviewer, responses, f"step {i + 1}: {e}", log_path)
            return {"outcome": "partial" if responses else "approved_failed", "responses": responses, "error": str(e)}
        rec = {"step": i + 1, "method": step["method"], "path": step["path"], "status": status, "response": data}
        responses.append(rec)
        progress = {"proposal_id": proposal["id"], "outcome": "progress", "reviewer": reviewer, "done_step": i}
        if step["method"] == "POST":
            new_id = _new_id(data)
            if not new_id:
                _fail(proposal, reviewer, responses, "create succeeded but no account_id in response", log_path)
                return {"outcome": "partial", "responses": responses, "error": "no account_id returned"}
            created[f"step{i + 1}.account_id"] = new_id
            progress["created"] = {f"step{i + 1}.account_id": new_id}
        state.append(progress, log_path)
    state.append({"proposal_id": proposal["id"], "outcome": "applied", "reviewer": reviewer,
                  "responses": responses, "created": created}, log_path)
    return {"outcome": "applied", "responses": responses, "created": created}


def reject(proposal, reviewer, reason="", log_path=None):
    if not reviewer:
        raise crm_write.NotApproved("a reviewer name is required")
    lock = _lock(proposal["id"])
    if not lock.acquire(blocking=False):
        raise Busy(f"card {proposal['id']} is being applied right now")
    try:
        latest = state.latest(log_path).get(proposal["id"])
        if latest and latest["outcome"] in state.SETTLED:
            return {"outcome": latest["outcome"], "note": "already decided"}
        if proposal["type"] == "POSSIBLE_MATCH":
            state.save_override(proposal["location_slug"], rule_out=proposal["account_id"])
        state.append({"proposal_id": proposal["id"], "outcome": "rejected", "reviewer": reviewer, "reason": reason,
                      "card": card_record(proposal)}, log_path)
        return {"outcome": "rejected"}
    finally:
        lock.release()


def card_record(p):
    """What the reviewer decided on, kept in the log so verify and the UI work after re-runs."""
    return {k: p.get(k) for k in ("id", "type", "title", "summary", "account_id", "location_slug", "steps", "calls_hash")}


def _done_steps(pid, log_path):
    done = set()
    for r in state.records(log_path):
        if r["proposal_id"] != pid:
            continue
        if r["outcome"] == "progress" and "done_step" in r:
            done.add(r["done_step"])
    return done


def _fail(proposal, reviewer, responses, error, log_path):
    outcome = "partial" if any("status" in r for r in responses) else "approved_failed"
    state.append({"proposal_id": proposal["id"], "outcome": outcome, "reviewer": reviewer,
                  "responses": responses, "error": error}, log_path)
