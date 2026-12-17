"""Shared fixtures. No test touches the real CRM: FakeCRM stands in for every read and write."""
import copy
import json
import os
import random
import string
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
RAW = os.path.join(ROOT, "raw")

import apply  # noqa: E402
import config  # noqa: E402
import crm_read  # noqa: E402
import crm_write  # noqa: E402
import scrape  # noqa: E402

MUTABLE = ["name", "parent_id", "status", "note", "care_type", "phone", "billing_street", "billing_city",
           "billing_state", "billing_zip", "chow_current_account", "duplicate_of_account"]


class FakeCRM:
    """In-memory CRM with the real API's validation rules; records every call."""

    def __init__(self, accounts):
        self.accounts = {a["account_id"]: copy.deepcopy(a) for a in accounts}
        self.calls = []
        self.fail_next = {}     # (method, path_prefix) -> status code to return once

    @property
    def writes(self):
        return [c for c in self.calls if c[0] in ("POST", "PATCH")]

    def _maybe_fail(self, method, path):
        for (m, prefix), status in list(self.fail_next.items()):
            if m == method and path.startswith(prefix):
                del self.fail_next[(m, prefix)]
                return status
        return None

    def transport(self, method, path, body):
        self.calls.append((method, path, copy.deepcopy(body)))
        fail = self._maybe_fail(method, path)
        if fail:
            return fail, {"detail": "injected failure"}
        if method == "POST" and path == "/accounts":
            if not body.get("name"):
                return 422, {"detail": "name is required"}
            if body.get("status", "Active") not in config.VALID_STATUSES:
                return 422, {"detail": "bad status"}
            aid = "001NEW" + "".join(random.choices(string.ascii_uppercase + string.digits, k=12))
            acct = {f: "" for f in MUTABLE}
            acct.update({"account_id": aid, "lifetime_revenue": 0, "outstanding_ar": 0, "parent_name": "",
                         "created_by_candidate": True, "updated_at": "now", **body})
            acct["parent_name"] = self.accounts.get(acct.get("parent_id"), {}).get("name", "")
            self.accounts[aid] = acct
            return 201, acct
        if method == "PATCH" and path.startswith("/accounts/"):
            aid = path.rsplit("/", 1)[1]
            if aid not in self.accounts:
                return 404, {"detail": "not found"}
            bad = [k for k in body if k not in MUTABLE]
            if bad or not body:
                return 422, {"detail": f"No mutable fields provided. Mutable: {MUTABLE}"}
            if "status" in body and body["status"] not in config.VALID_STATUSES:
                return 422, {"detail": "status must be one of " + str(config.VALID_STATUSES)}
            self.accounts[aid].update(body)
            if "parent_id" in body:
                self.accounts[aid]["parent_name"] = self.accounts.get(body["parent_id"], {}).get("name", "")
            return 200, self.accounts[aid]
        return 405, {"detail": "unsupported"}

    def read(self, aid):
        self.calls.append(("GET", f"/accounts/{aid}", None))
        return copy.deepcopy(self.accounts[aid])

    def list(self, q):
        self.calls.append(("GET", "/accounts?q=" + q, None))
        return [copy.deepcopy(a) for a in self.accounts.values() if q.lower() in a["name"].lower()]

    def snapshot(self):
        return copy.deepcopy(list(self.accounts.values()))


def site_fetch(path):
    """Serve the saved website pages in raw/ (frozen 2026-12-17)."""
    m = {"/": "site_home.html", "/communities": "site_communities.html", "/about": "site_about.html",
         "/communities?page=1": "site_communities.html",
         "/communities?page=2": "site_communities_p2.html", "/communities?page=3": "site_communities_p3.html"}
    if path in m:
        return open(os.path.join(RAW, m[path])).read()
    if path.startswith("/communities/"):
        return open(os.path.join(RAW, "communities", path.rsplit("/", 1)[1] + ".html")).read()
    raise scrape.ScrapeError(f"no fixture for {path}")


@pytest.fixture(scope="session")
def locations():
    return scrape.scrape(site_fetch)


@pytest.fixture
def raw_accounts():
    return json.load(open(os.path.join(RAW, "accounts.json")))


@pytest.fixture
def raw_contacts():
    return json.load(open(os.path.join(RAW, "contacts.json")))


@pytest.fixture
def env(tmp_path, monkeypatch, raw_accounts):
    """FakeCRM wired into every read/write path, with state files in a temp dir."""
    fake = FakeCRM(raw_accounts)
    monkeypatch.setattr(crm_write, "TRANSPORT", fake.transport)
    monkeypatch.setattr(apply, "READ", fake.read)
    monkeypatch.setattr(apply, "LIST", fake.list)

    def no_network(*a, **k):
        raise AssertionError("test tried to reach the network")
    monkeypatch.setattr(crm_read, "get", no_network)
    monkeypatch.setattr(config, "DECISIONS_LOG", str(tmp_path / "decisions.jsonl"))
    monkeypatch.setattr(config, "MATCH_OVERRIDES", str(tmp_path / "overrides.json"))
    monkeypatch.setenv("BH_TOKEN", "test-token")
    return fake
