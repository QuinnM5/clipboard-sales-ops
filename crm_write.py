"""The ONLY module allowed to send POST/PATCH to the CRM (ARCHITECTURE §0).

Every call is refused unless the decision log holds a human approval for that exact card,
and the calls being sent are exactly the ones shown on the card (compared by hash).
"""
import os

import requests

import config
import state
from propose import calls_hash


class NotApproved(PermissionError):
    pass


class WriteError(RuntimeError):
    def __init__(self, status, text):
        super().__init__(f"{status}: {text[:300]}")
        self.status = status


def _http(method, path, body):
    token = os.environ.get("BH_TOKEN")
    if not token:
        raise WriteError(0, "BH_TOKEN is not set")
    try:
        r = requests.request(method, config.API_URL + path, json=body, timeout=30,
                             headers={"Authorization": f"Bearer {token}"})
    except requests.RequestException as e:
        raise WriteError(0, f"network error: {e}")
    try:
        data = r.json()
    except ValueError:
        data = {"raw": r.text}
    return r.status_code, data


TRANSPORT = _http   # tests replace this with FakeCRM


def current_approval(proposal_id, log_path=None):
    """The approval this attempt runs under: the newest record for the card, skipping in-flight
    `progress` records, must be `approved`. Any failure (`partial`, `approved_failed`, `stale`)
    voids it, so a retry always needs a new human click."""
    for r in reversed([r for r in state.records(log_path) if r["proposal_id"] == proposal_id]):
        if r["outcome"] == "progress":
            continue
        return r if r["outcome"] == "approved" else None
    return None


def send(proposal, step_index, body, log_path=None):
    """Send one step of an approved card. `body` is the step body with placeholders filled in."""
    approval = current_approval(proposal["id"], log_path)
    if not approval:
        raise NotApproved(f"card {proposal['id']} has no current human approval")
    if not approval.get("reviewer"):
        raise NotApproved(f"card {proposal['id']} approval has no reviewer")
    if calls_hash(proposal["steps"]) != approval["calls_hash"] or proposal["calls_hash"] != approval["calls_hash"]:
        raise NotApproved(f"card {proposal['id']}: calls differ from what the reviewer approved")
    step = proposal["steps"][step_index]
    expected = {k: v for k, v in step["body"].items()}
    created = state.created_ids(proposal["id"], log_path)
    for k, v in expected.items():
        if isinstance(v, str) and v.startswith("{{"):
            filled = created.get(v[2:-2])      # must be the ID an earlier step of THIS card created
            if not filled:
                raise NotApproved(f"card {proposal['id']} step {step_index + 1}: {v} has not been created yet")
            expected[k] = filled
    if body != expected:
        raise NotApproved(f"card {proposal['id']} step {step_index + 1}: body differs from the approved card")
    path = step["path"]
    if "{{" in path:
        raise NotApproved("unresolved placeholder in path")
    status, data = TRANSPORT(step["method"], path, body)
    if status >= 400:
        raise WriteError(status, str(data))
    return status, data
