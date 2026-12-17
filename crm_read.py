"""Read-only CRM client (GET only). Writes live in crm_write.py and nowhere else."""
import os
import time

import requests

import config


class CRMError(RuntimeError):
    pass


def _session():
    token = os.environ.get("BH_TOKEN")
    if not token:
        raise CRMError("BH_TOKEN is not set (copy .env.example to .env)")
    s = requests.Session()
    s.headers["Authorization"] = f"Bearer {token}"
    return s


def get(path, params=None, session=None, retries=3):
    s = session or _session()
    for attempt in range(retries + 1):
        r = s.get(config.API_URL + path, params=params, timeout=30)
        if r.status_code == 401:
            raise CRMError("CRM token expired or invalid (401)")
        if r.status_code in (429, 500, 502, 503, 504) and attempt < retries:
            time.sleep(2 ** attempt)
            continue
        if r.status_code >= 400:
            raise CRMError(f"GET {path} -> {r.status_code}: {r.text[:200]}")
        return r.json()


def get_all(kind, session=None):
    """Every row of accounts/contacts; checks the row count against the API's total."""
    s = session or _session()
    rows, page = [], 1
    while True:
        d = get(f"/{kind}", {"page": page, "page_size": 50}, s)
        rows += d["data"]
        if len(d["data"]) < 50 or len(rows) >= d.get("total", 0):
            break
        page += 1
    if "total" in d and len(rows) != d["total"]:
        raise CRMError(f"{kind}: pulled {len(rows)} rows but API reports {d['total']}")
    return rows


def get_account(account_id, session=None):
    d = get(f"/accounts/{account_id}", session=session)
    return d["data"] if isinstance(d, dict) and isinstance(d.get("data"), dict) else d
