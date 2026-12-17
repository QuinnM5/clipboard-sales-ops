"""Dress rehearsal: the real review app against an in-memory copy of the CRM.

    .venv/bin/python tests/simulate.py           # app on http://localhost:5051 (yellow SIMULATION banner)
    .venv/bin/python tests/simulate.py verify    # verify.py against the simulated CRM

The real CRM cannot be written: BH_TOKEN is removed from this process before anything loads,
and every read/write path is pointed at FakeCRM. The website crawl is real (public, read-only).
State lives in sim/ (git-ignored) so the real decision log is untouched.
"""
import json
import os
import pickle
import sys

os.environ.pop("BH_TOKEN", None)
os.environ["BH_SIM"] = "1"
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
os.chdir(ROOT)
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "tests"))

import config  # noqa: E402

config.OUT_DIR = "sim/out"
config.DECISIONS_LOG = "sim/state/decisions.jsonl"
config.MATCH_OVERRIDES = "sim/state/match_overrides.json"
SNAP = "sim/crm.pickle"
os.makedirs("sim/out", exist_ok=True)

from conftest import FakeCRM  # noqa: E402
import apply  # noqa: E402
import crm_read  # noqa: E402
import crm_write  # noqa: E402
import pull  # noqa: E402

fake = FakeCRM(json.load(open("raw/accounts.json")))
if os.path.exists(SNAP):
    fake.accounts = pickle.load(open(SNAP, "rb"))
contacts = json.load(open("raw/contacts.json"))


def save():
    pickle.dump(fake.accounts, open(SNAP, "wb"))


def transport(method, path, body):
    r = fake.transport(method, path, body)
    save()
    return r


def fake_get(path, params=None, session=None, retries=3):
    if path.startswith("/accounts/"):
        return fake.read(path.rsplit("/", 1)[1])
    if path == "/accounts":
        rows = fake.list((params or {}).get("q", "")) if (params or {}).get("q") else list(fake.accounts.values())
        return {"data": rows, "total": len(rows), "page": 1, "page_size": len(rows)}
    if path == "/contacts":
        return {"data": contacts, "total": len(contacts), "page": 1, "page_size": len(contacts)}
    raise ValueError(path)


crm_write.TRANSPORT = transport
apply.READ = fake.read
apply.LIST = fake.list
crm_read.get = fake_get
crm_read.get_all = lambda kind, session=None: fake_get("/" + kind)["data"]
crm_read._session = lambda: None


def sim_pull():
    json.dump(list(fake.accounts.values()), open(os.path.join(config.OUT_DIR, "crm_accounts.json"), "w"), indent=1)
    json.dump(contacts, open(os.path.join(config.OUT_DIR, "crm_contacts.json"), "w"), indent=1)
    print(f"pull (SIMULATED CRM): {len(fake.accounts)} accounts")


pull.main = sim_pull
config.crm_browser_url = lambda aid: f"/sim/crm/{aid}"


def run_app():
    import propose
    import scrape
    from flask import render_template_string

    import app as review_app

    if not os.path.exists(os.path.join(config.OUT_DIR, "proposals.json")):
        sim_pull()
        scrape.main()
        propose.run()

    @review_app.app.route("/sim/crm/<aid>")
    def sim_crm(aid):
        a = fake.accounts.get(aid)
        kids = sorted((x for x in fake.accounts.values() if x["parent_id"] == aid), key=lambda x: x["name"])
        return render_template_string(SIM_CRM, a=a, aid=aid, kids=kids)

    review_app.app.run(host="127.0.0.1", port=5051, debug=False)


SIM_CRM = """{% extends "base.html" %}{% block body %}
<p class="small"><a href="javascript:history.back()">← back</a></p>
<h1>Simulated CRM record</h1><p class="sub">Stands in for the Meridian CRM browser during the rehearsal.</p>
{% if not a %}<div class="panel">No account {{ aid }}</div>{% else %}
<div class="panel"><dl class="kv">{% for k in ['account_id','name','parent_name','status','care_type','billing_street','billing_city','billing_state','billing_zip','lifetime_revenue','outstanding_ar','chow_current_account','duplicate_of_account','note','created_by_candidate'] %}
<dt>{{ k }}</dt><dd>{% if k in ['chow_current_account','duplicate_of_account'] and a[k] %}<a href="/sim/crm/{{ a[k] }}">{{ a[k] }}</a>{% else %}{{ a.get(k) if a.get(k) not in [None,''] else '—' }}{% endif %}</dd>{% endfor %}</dl></div>
{% if kids %}<h2>Child accounts ({{ kids|length }})</h2><table><tr><th>Name</th><th>City</th><th>Status</th></tr>
{% for k in kids %}<tr><td><a href="/sim/crm/{{ k.account_id }}">{{ k.name }}</a></td><td>{{ k.billing_city }}</td><td>{{ k.status }}</td></tr>{% endfor %}</table>{% endif %}{% endif %}
{% endblock %}"""

if __name__ == "__main__":
    if sys.argv[1:] == ["verify"]:
        import verify
        verify.main()
    else:
        run_app()
