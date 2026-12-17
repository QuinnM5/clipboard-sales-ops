"""Every rule the pipeline uses lives here, so a change is one line in one place."""
import os

BASE_URL = os.environ.get("BH_BASE", "https://analyst-assessment-production.up.railway.app")
API_URL = os.environ.get("BH_API", BASE_URL + "/api/v1")
BELLHAVEN_PARENT_ID = "0015QAPLGS3FVYEEEM"

# Website crawl
SITE_START_PATHS = ["/", "/communities"]
LOCATION_DROP_GUARD = 0.20      # stop if the location count falls by more than 20% vs the last run

# Daily-run safety
PROPOSAL_CEILING = 40           # more proposals than this usually means a parser/matching bug

# Address normalization: word -> canonical abbreviation
STREET_WORDS = {
    "street": "st", "avenue": "ave", "road": "rd", "drive": "dr", "lane": "ln",
    "boulevard": "blvd", "court": "ct", "place": "pl", "parkway": "pkwy", "pk": "pike",
    "highway": "hwy", "north": "n", "south": "s", "east": "e", "west": "w",
    "northwest": "nw", "northeast": "ne", "southwest": "sw", "southeast": "se",
}

# Name equivalences (D5). Two names equal after these are a *spelling variant*;
# otherwise a differing name is *outdated*. Both are proposed as fixes.
NAME_EQUIVALENTS = [
    (r"&", " and "),
    (r"\bcentre\b", "center"),
    (r"\bhealth care\b", "healthcare"),
    (r"\brehabilitation\b", "rehab"),
    (r"\bat\b", "of"),
]
NAME_DROP_LEADING = ["the"]

# Website care label -> CRM care_type (D7). Unknown labels raise rather than pass through.
CARE_TYPE_MAP = {
    "Assisted Living": "Assisted Living",
    "Memory Support": "Memory Care",
    "Short-Term Rehabilitation & Nursing": "Skilled Nursing",
    "Skilled Nursing": "Skilled Nursing",
    "Independent Living": "Independent Living",
}

VALID_STATUSES = ["Active", "Inactive", "Needs Review"]
NOTE_TAG = "[auto-reconcile"     # every note we write starts with "[auto-reconcile YYYY-MM-DD]"

# Paths
OUT_DIR = "out"
STATE_DIR = "state"
DECISIONS_LOG = "state/decisions.jsonl"
MATCH_OVERRIDES = "state/match_overrides.json"


def crm_browser_url(account_id: str) -> str:
    """Built at runtime from the token; never written to out/, logs or the repo."""
    return f"{BASE_URL}/crm/{os.environ.get('BH_TOKEN', '')}/accounts/{account_id}"
