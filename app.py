"""Local review app: http://localhost:5050  (ARCHITECTURE §7)

Page loads never write. The only CRM writes happen in POST /card/<id>/approve, through apply.approve().
"""
import io
import json
import os
from contextlib import redirect_stdout
from datetime import datetime

from flask import Flask, abort, redirect, render_template, request, url_for

import apply
import config
import propose
import state

app = Flask(__name__)
REVIEWER_DEFAULT = os.environ.get("BH_REVIEWER", "")


def _load(name, default):
    path = os.path.join(config.OUT_DIR, name)
    return json.load(open(path)) if os.path.exists(path) else default


def data():
    proposals = _load("proposals.json", [])
    classification = _load("classification.json", [])
    queue = propose.queue_status(proposals) if proposals else []
    path = os.path.join(config.OUT_DIR, "proposals.json")
    last_run = datetime.fromtimestamp(os.path.getmtime(path)).strftime("%Y-%m-%d %H:%M") if os.path.exists(path) else None
    return proposals, classification, queue, last_run


def accounts_by_id():
    return {a["account_id"]: a for a in _load("crm_accounts.json", [])}


@app.context_processor
def helpers():
    return {"reviewer_default": REVIEWER_DEFAULT, "json": json, "simulation": bool(os.environ.get("BH_SIM"))}


@app.route("/")
def overview():
    proposals, classification, queue, last_run = data()
    buckets = {c: sum(1 for r in classification if r["class"] == c)
               for c in ["MATCH_OK", "MATCH_NEEDS_FIX", "NO_CRM_ACCOUNT", "NOT_ON_WEBSITE"]}
    decided = state.latest()                     # from the log, so decided cards count after re-runs too
    counts = {
        "open": len(queue),
        "ready": sum(1 for p in queue if p["approvable"]),
        "waiting": sum(1 for p in queue if p["waiting_on"] or p["blocked_by"]),
        "applied": sum(1 for r in decided.values() if r["outcome"] == "applied"),
        "rejected": sum(1 for r in decided.values() if r["outcome"] == "rejected"),
        "needs_retry": sum(1 for p in queue if p["decision"] in ("stale", "approved_failed", "partial")),
    }
    run_output = request.args.get("run")
    return render_template("overview.html", buckets=buckets, counts=counts, last_run=last_run, run_output=run_output)


@app.route("/classification")
def classification_page():
    proposals, classification, _, _ = data()
    by_id = {p["id"]: p for p in proposals}
    return render_template("classification.html", rows=classification, by_id=by_id, accts=accounts_by_id())


@app.route("/queue")
def queue_page():
    _, _, queue, _ = data()
    kind = request.args.get("type")
    order = ["CHOW_NEW", "CHOW_LINK", "REPARENT", "UPDATE", "DUPLICATE", "FLAG_REVIEW", "POSSIBLE_MATCH", "CREATE", "BLOCKED"]
    cards = sorted(queue, key=lambda p: (order.index(p["type"]) if p["type"] in order else 99, p["title"]))
    types = sorted({p["type"] for p in queue}, key=lambda t: order.index(t) if t in order else 99)
    if kind:
        cards = [p for p in cards if p["type"] == kind]
    return render_template("queue.html", cards=cards, types=types, kind=kind)


@app.route("/card/<pid>")
def card(pid):
    proposals, _, _, _ = data()
    p = next((x for x in proposals if x["id"] == pid), None)
    if not p:                                    # decided earlier and no longer rebuilt: show it from the log
        c = state.decided_card(pid)
        if not c:
            abort(404)
        latest = state.latest().get(pid, {})
        p = {**c, "subtypes": [], "confidence": None, "evidence": {}, "before": {}, "depends_on": [],
             "decision": latest.get("outcome"), "settled": latest.get("outcome") in state.SETTLED,
             "waiting_on": [], "blocked_by": [], "approvable": False}
    accts = accounts_by_id()
    history = [r for r in state.records() if r["proposal_id"] == pid]
    result = None
    if request.args.get("done"):
        want = request.args.get("outcome", "error")
        recs = [r for r in history if r["outcome"] not in ("progress", "approved")]
        if recs and recs[-1]["outcome"] == want:     # the logged record of this click
            result = recs[-1]
        else:                                         # refusals, busy, errors are not logged: show them as-is
            result = {"outcome": want, "error": request.args.get("error", "")}
    return render_template("card.html", p=p, accts=accts, history=history, result=result,
                           names={a: v["name"] for a, v in accts.items()})


@app.post("/card/<pid>/approve")
def approve(pid):
    proposals, _, _, _ = data()
    p = next((x for x in proposals if x["id"] == pid), None)
    if not p:
        abort(404)
    reviewer = request.form.get("reviewer", "").strip()
    if request.form.get("calls_hash") != p["calls_hash"]:
        return redirect(url_for("card", pid=pid, done=1, outcome="refused",
                                error="This card changed since you opened it (a pipeline run rebuilt it). Review it again before approving."))
    try:
        result = apply.approve(p, reviewer)
    except apply.Busy as e:
        result = {"outcome": "busy", "error": str(e)}
    except Exception as e:                       # show any failure on the card, never hide it
        result = {"outcome": "error", "error": f"{type(e).__name__}: {e}"}
    return redirect(url_for("card", pid=pid, done=1, outcome=result.get("outcome"), error=str(result.get("error", ""))[:300]))


@app.post("/card/<pid>/reject")
def reject(pid):
    proposals, _, _, _ = data()
    p = next((x for x in proposals if x["id"] == pid), None)
    if not p:
        abort(404)
    try:
        result = apply.reject(p, request.form.get("reviewer", "").strip(), request.form.get("reason", "").strip())
    except apply.Busy as e:
        result = {"outcome": "busy", "error": str(e)}
    except Exception as e:
        result = {"outcome": "error", "error": f"{type(e).__name__}: {e}"}
    return redirect(url_for("card", pid=pid, done=1, outcome=result.get("outcome"), error=str(result.get("error", ""))[:300]))


@app.post("/run")
def run_pipeline():
    """The same read-only daily job: pull -> scrape -> propose. Never writes to the CRM."""
    import pull
    import scrape
    buf = io.StringIO()
    try:
        with redirect_stdout(buf):
            pull.main()
            scrape.main()
            propose.run()
    except Exception as e:
        buf.write(f"\nFAILED: {type(e).__name__}: {e}")
    return redirect(url_for("overview", run=buf.getvalue()))


@app.route("/activity")
def activity():
    proposals, _, _, _ = data()
    by_id = {p["id"]: p for p in proposals}
    recs = [r for r in state.records() if r["outcome"] != "progress"]
    for r in recs:
        if r["proposal_id"] not in by_id and state.decided_card(r["proposal_id"]):
            by_id[r["proposal_id"]] = state.decided_card(r["proposal_id"])
    return render_template("activity.html", recs=list(reversed(recs)), by_id=by_id)


@app.route("/crm/<account_id>")
def crm_link(account_id):
    """Redirect to the CRM browser so the token never appears in this app's HTML."""
    return redirect(config.crm_browser_url(account_id))


@app.route("/site/<slug>")
def site_link(slug):
    return redirect(f"{config.BASE_URL}/communities/{slug}")


if __name__ == "__main__":
    app.run(host="127.0.0.1", port=int(os.environ.get("PORT", 5050)), debug=False)
