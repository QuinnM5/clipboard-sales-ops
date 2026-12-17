"""After review: check every approved write actually landed in the live CRM. Read-only.

Checks (TESTING §6):
1. every `applied` card's writes are present in a fresh pull
2. change-of-ownership old accounts equal the frozen baseline (raw/) except chow_current_account
3. every duplicate points at an account that exists and is Active
4. every Active account under Bellhaven is on the website, or is an SOP-preserved old account
"""
import json
import os
import sys

import config
import crm_read
import state


def main():
    live = {a["account_id"]: a for a in crm_read.get_all("accounts")}
    baseline = {a["account_id"]: a for a in json.load(open("raw/accounts.json"))}
    problems, checked = [], 0

    for pid, rec in state.latest().items():
        if rec["outcome"] != "applied":
            continue
        p = state.decided_card(pid)          # the calls the reviewer approved, from the log (survives re-runs)
        if not p:
            problems.append(f"card {pid}: applied but its approved calls are not in the decision log")
            continue
        created = rec.get("created", {})
        for s in p["steps"]:
            aid = created.get("step1.account_id") if s["account_id"].startswith("{{") else s["account_id"]
            a = live.get(aid)
            if not a:
                problems.append(f"card {pid}: account {aid} not found")
                continue
            for k, v in s["body"].items():
                v = created.get(v[2:-2], v) if isinstance(v, str) and v.startswith("{{") else v
                if a.get(k) != v:
                    problems.append(f"card {pid}: {aid}.{k} is {a.get(k)!r}, expected {v!r}")
            checked += 1
        if p["type"] in ("CHOW_NEW", "CHOW_LINK"):
            old = p["account_id"]
            diff = {k for k in baseline.get(old, {}) if k not in ("updated_at", "chow_current_account")
                    and baseline[old][k] != live[old].get(k)}
            if diff:
                problems.append(f"SOP: old account {old} changed beyond chow_current_account: {sorted(diff)}")

    for a in live.values():
        d = a.get("duplicate_of_account")
        if d and (d not in live or live[d]["status"] != "Active"):
            problems.append(f"{a['account_id']} is a duplicate of {d}, which is missing or not Active")

    locs = json.load(open(os.path.join(config.OUT_DIR, "locations.json")))
    cls = json.load(open(os.path.join(config.OUT_DIR, "classification.json")))
    linked = {r["kept_account"] for r in cls if r["kind"] == "location" and r["kept_account"]}
    bh_active = [a for a in live.values() if a["parent_id"] == config.BELLHAVEN_PARENT_ID and a["status"] == "Active"]
    unexplained = [a["name"] for a in bh_active if a["account_id"] not in linked and not a.get("chow_current_account")]

    print(f"verify: {checked} approved write steps checked; {len(bh_active)} Active Bellhaven accounts "
          f"for {len(locs)} website locations")
    if unexplained:
        print("  Active under Bellhaven but not linked to a website location:", unexplained)
    for p in problems:
        print("  PROBLEM:", p)
    if problems:
        sys.exit(1)
    print("verify: OK")


if __name__ == "__main__":
    main()
