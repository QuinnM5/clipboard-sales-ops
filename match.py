"""Link website locations to CRM accounts. Pure logic: no network, no writes.

Match keys (ARCHITECTURE §4):
  high   = same street + zip, or same street + city + state
  medium = same name (after config.NAME_EQUIVALENTS) + same city + state
  low    = name-only lookalike -> POSSIBLE_MATCH card, never linked automatically
Phone is never a match key (D6).
"""
import config
import normalize as N


def is_parent_account(a):
    return not a["parent_id"] and "(parent account)" in a["name"].lower()


def resolved(a):
    """Already settled by an earlier decision; still matchable, never re-proposed (gap 4)."""
    return bool(
        a.get("duplicate_of_account")
        or a.get("chow_current_account")
        or (a.get("status") == "Needs Review" and config.NOTE_TAG in (a.get("note") or ""))
    )


def keys(loc, a):
    k = []
    same_street = N.street(a["billing_street"]) == N.street(loc["street"]) and N.street(loc["street"])
    same_city = N.city(a["billing_city"]) == N.city(loc["city"]) and a["billing_state"] == loc["state"]
    if same_street and N.zip5(a["billing_zip"]) == loc["zip"]:
        k.append("street+zip")
    if same_street and same_city:
        k.append("street+city+state")
    if same_city and N.name_equiv(a["name"]) == N.name_equiv(loc["name"]):
        k.append("name+city+state")
    return k


def confidence(k):
    if "street+zip" in k or "street+city+state" in k:
        return "high"
    if "name+city+state" in k:
        return "medium"
    return None


def lookalike(loc, a):
    t1, t2 = N.name_tokens(loc["name"]), N.name_tokens(a["name"])
    if not t1 or not t2:
        return False
    jac = len(t1 & t2) / len(t1 | t2)
    same_city = N.city(a["billing_city"]) == N.city(loc["city"]) and a["billing_state"] == loc["state"]
    return t1 == t2 or (jac >= 0.5 and same_city)


def match(locations, accounts, overrides=None):
    overrides = overrides or {}
    by_id = {a["account_id"]: a for a in accounts}
    facilities = [a for a in accounts if not is_parent_account(a)]
    result = {"locations": {}, "account_to_location": {}, "not_on_site": [], "errors": []}

    for loc in locations:
        ov = overrides.get(loc["slug"], {})
        linked = []
        for a in facilities:
            k = keys(loc, a)
            c = confidence(k)
            if c:
                linked.append({"account_id": a["account_id"], "confidence": c, "keys": k})
        if ov.get("link") and ov["link"] in by_id and ov["link"] not in [x["account_id"] for x in linked]:
            linked.append({"account_id": ov["link"], "confidence": "high", "keys": ["reviewer override"]})
        for x in linked:
            other = result["account_to_location"].get(x["account_id"])
            if other:
                result["errors"].append(f"account {x['account_id']} links to both {other} and {loc['slug']}")
            result["account_to_location"][x["account_id"]] = loc["slug"]
        result["locations"][loc["slug"]] = {"loc": loc, "linked": linked, "lookalikes": []}

    # Lookalikes: only accounts not linked anywhere; ruled-out ones come from reviewer overrides.
    for slug, m in result["locations"].items():
        ruled_out = set(overrides.get(slug, {}).get("not", []))
        for a in facilities:
            aid = a["account_id"]
            if aid in result["account_to_location"] or not lookalike(m["loc"], a):
                continue
            m["lookalikes"].append({"account_id": aid, "ruled_out_by_reviewer": aid in ruled_out})

    # Bellhaven accounts that no website location links to.
    for a in facilities:
        if a["parent_id"] != config.BELLHAVEN_PARENT_ID or a["account_id"] in result["account_to_location"]:
            continue
        buyers = [
            b for b in facilities
            if b["account_id"] != a["account_id"]
            and b["parent_id"] not in ("", config.BELLHAVEN_PARENT_ID)
            and b["account_id"] not in result["account_to_location"]
            and confidence(keys(_as_loc(a), b)) == "high"
        ]
        result["not_on_site"].append({"account_id": a["account_id"], "buyers": [b["account_id"] for b in buyers]})
    return result


def _as_loc(a):
    """Treat an account's address as a location, to find another operator's account at the same site."""
    return {"name": a["name"], "street": a["billing_street"], "city": a["billing_city"],
            "state": a["billing_state"], "zip": N.zip5(a["billing_zip"])}
