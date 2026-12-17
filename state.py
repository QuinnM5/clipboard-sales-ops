"""Append-only decision log and reviewer match overrides (ARCHITECTURE §6).

Outcomes: approved (written by the Approve handler just before writing), applied, rejected,
approved_failed, partial, stale. Only `applied` and `rejected` settle a proposal.
"""
import json
import os
import threading
from datetime import datetime, timezone

import config

SETTLED = {"applied", "rejected"}
_lock = threading.Lock()


def _now():
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def write_json(path, obj):
    """Write to a temp file then rename, so a page load mid-run never reads a half-written file."""
    tmp = f"{path}.tmp"
    with open(tmp, "w") as f:
        json.dump(obj, f, indent=1)
    os.replace(tmp, path)


def records(path=None):
    path = path or config.DECISIONS_LOG
    if not os.path.exists(path):
        return []
    out = []
    for line in open(path):
        line = line.strip()
        if line:
            out.append(json.loads(line))
    return out


def append(record, path=None):
    path = path or config.DECISIONS_LOG
    os.makedirs(os.path.dirname(path), exist_ok=True)
    record = {"ts": _now(), **record}
    with _lock, open(path, "a") as f:
        f.write(json.dumps(record, sort_keys=True) + "\n")
        f.flush()
        os.fsync(f.fileno())
    return record


def latest(path=None):
    """proposal_id -> its most recent record."""
    out = {}
    for r in records(path):
        out[r["proposal_id"]] = r
    return out


def decided_card(proposal_id, path=None):
    """The card as the reviewer saw it when deciding (stored in the approved/rejected record)."""
    card = None
    for r in records(path):
        if r["proposal_id"] == proposal_id and r.get("card"):
            card = r["card"]
    return card


def settled_ids(path=None):
    return {pid for pid, r in latest(path).items() if r["outcome"] in SETTLED}


def created_ids(proposal_id, path=None):
    """Account IDs created by earlier attempts of a proposal (so a retry never POSTs twice)."""
    ids = {}
    for r in records(path):
        if r["proposal_id"] == proposal_id and r.get("created"):
            ids.update(r["created"])
    return ids


def load_overrides(path=None):
    path = path or config.MATCH_OVERRIDES
    return json.load(open(path)) if os.path.exists(path) else {}


def save_override(slug, *, link=None, rule_out=None, path=None):
    path = path or config.MATCH_OVERRIDES
    with _lock:
        ov = load_overrides(path)
        entry = ov.setdefault(slug, {})
        if link:
            entry["link"] = link
        if rule_out:
            entry["not"] = sorted(set(entry.get("not", [])) | {rule_out})
        os.makedirs(os.path.dirname(path), exist_ok=True)
        json.dump(ov, open(path, "w"), indent=1, sort_keys=True)
