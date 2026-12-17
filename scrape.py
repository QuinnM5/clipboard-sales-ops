"""Crawl the Bellhaven website and extract every community location.

Crawls instead of reading only the directory: Bellhaven Meadows of Findlay is linked
only from the homepage. Fails loudly on anything it can't parse.
"""
import json
import os
import re
import sys
import time
from urllib.parse import urljoin, urlparse

import requests
from bs4 import BeautifulSoup

import config


class ScrapeError(RuntimeError):
    pass


def http_fetch(path, retries=3):
    url = urljoin(config.BASE_URL, path)
    for attempt in range(retries + 1):
        try:
            r = requests.get(url, timeout=30)
            if r.status_code == 200:
                return r.text
            if r.status_code < 500 and r.status_code != 429:
                raise ScrapeError(f"GET {path} -> {r.status_code}")
        except requests.RequestException as e:
            if attempt == retries:
                raise ScrapeError(f"GET {path} failed: {e}")
        time.sleep(2 ** attempt)
    raise ScrapeError(f"GET {path} kept failing")


DETAIL_RE = re.compile(r"^/communities/[a-z0-9-]+/?$")
LISTING_RE = re.compile(r"^/communities/?(\?page=\d+)?$")
CSZ_RE = re.compile(r"^(?P<city>.+?),\s*(?P<state>[A-Z]{2})\s+(?P<zip>\d{5})(?:-\d{4})?$")


def _links(html):
    soup = BeautifulSoup(html, "html.parser")
    out = set()
    for a in soup.find_all("a", href=True):
        p = urlparse(a["href"])
        if p.netloc and p.netloc != urlparse(config.BASE_URL).netloc:
            continue
        path = p.path + (f"?{p.query}" if p.query else "")
        if not path.startswith("/"):
            path = "/communities" + path if path.startswith("?") else "/" + path
        out.add(path)
    return out


def parse_detail(html, slug):
    soup = BeautifulSoup(html, "html.parser")
    h1 = soup.find("h1")
    dl = soup.find("dl", class_="detail")
    if not h1 or not h1.get_text(strip=True) or not dl:
        raise ScrapeError(f"{slug}: missing name or detail block")
    fields = {}
    for dt in dl.find_all("dt"):
        fields[dt.get_text(strip=True).lower()] = dt.find_next_sibling("dd")
    addr = fields.get("address")
    if addr is None:
        raise ScrapeError(f"{slug}: no Address field")
    lines = [s.strip() for s in addr.stripped_strings]
    if len(lines) != 2:
        raise ScrapeError(f"{slug}: unexpected address shape {lines}")
    m = CSZ_RE.match(lines[1])
    if not m:
        raise ScrapeError(f"{slug}: can't parse city/state/zip from {lines[1]!r}")
    care_dd = fields.get("care offerings")
    care = [b.get_text(strip=True) for b in care_dd.find_all(class_="badge")] if care_dd else []
    if not care:
        raise ScrapeError(f"{slug}: no care offerings")
    for c in care:
        if c not in config.CARE_TYPE_MAP:
            raise ScrapeError(f"{slug}: unknown care offering {c!r}; add it to config.CARE_TYPE_MAP")
    text = lambda k: fields[k].get_text(" ", strip=True) if fields.get(k) else ""
    return {
        "slug": slug,
        "url": f"/communities/{slug}",
        "name": h1.get_text(" ", strip=True),
        "street": lines[0],
        "city": m["city"].strip(),
        "state": m["state"],
        "zip": m["zip"],
        "care_offerings": care,
        "administrator": text("administrator"),
        "phone": text("phone"),
    }


def scrape(fetch=http_fetch):
    """Return locations sorted by slug. `fetch(path) -> html` is injectable for tests."""
    to_visit = list(config.SITE_START_PATHS)
    seen, detail_paths = set(), set()
    while to_visit:
        path = to_visit.pop(0)
        if path in seen:
            continue
        seen.add(path)
        for link in _links(fetch(path)):
            if DETAIL_RE.match(link):
                detail_paths.add(link.rstrip("/"))
            elif LISTING_RE.match(link) and link not in seen:
                to_visit.append(link)
    if not detail_paths:
        raise ScrapeError("no community pages found")
    locations = []
    for p in sorted(detail_paths):
        slug = p.rsplit("/", 1)[1]
        locations.append(parse_detail(fetch(p), slug))
    names = [l["name"] for l in locations]
    if len(set(names)) != len(names):
        raise ScrapeError("duplicate community names on the website")
    return locations


def check_drop(new_count, previous_path):
    if os.path.exists(previous_path):
        prev = len(json.load(open(previous_path)))
        if prev and new_count < prev * (1 - config.LOCATION_DROP_GUARD):
            raise ScrapeError(f"location count fell from {prev} to {new_count}; refusing to continue")


def main():
    out = os.path.join(config.OUT_DIR, "locations.json")
    locs = scrape()
    check_drop(len(locs), out)
    os.makedirs(config.OUT_DIR, exist_ok=True)
    import state
    state.write_json(out, locs)
    print(f"scrape: {len(locs)} locations -> {out}")


if __name__ == "__main__":
    try:
        main()
    except ScrapeError as e:
        sys.exit(f"scrape FAILED: {e}")
