"""Pure normalization helpers (no I/O)."""
import re

import config


def street(s: str) -> str:
    s = re.sub(r"[^a-z0-9 ]", " ", (s or "").lower())
    return " ".join(config.STREET_WORDS.get(w, w) for w in s.split())


def zip5(z: str) -> str:
    m = re.match(r"\s*(\d{5})", z or "")
    return m.group(1) if m else ""


def phone(p: str) -> str:
    d = re.sub(r"\D", "", p or "")
    return d[-10:] if len(d) >= 10 else d


def city(c: str) -> str:
    return " ".join(re.sub(r"[^a-z ]", " ", (c or "").lower()).split())


def is_po_box(s: str) -> bool:
    return bool(re.match(r"\s*p\.?\s*o\.?\s*box\b", s or "", re.I))


def name_basic(n: str) -> str:
    """Case, punctuation and whitespace only."""
    return " ".join(re.sub(r"[^a-z0-9& ]", " ", (n or "").lower()).split())


def name_equiv(n: str) -> str:
    """name_basic plus config.NAME_EQUIVALENTS; equal results = spelling variant."""
    s = (n or "").lower()
    for pat, rep in config.NAME_EQUIVALENTS:
        s = re.sub(pat, rep, s)
    s = " ".join(re.sub(r"[^a-z0-9 ]", " ", s).split())
    words = s.split()
    while words and words[0] in config.NAME_DROP_LEADING:
        words = words[1:]
    return " ".join(words)


def name_tokens(n: str) -> set:
    stop = {"of", "at", "the", "and", "bellhaven", "senior", "living", "care", "center", "centre"}
    return {w for w in name_equiv(n).split() if w not in stop}


def care_type(website_label: str) -> str:
    if website_label not in config.CARE_TYPE_MAP:
        raise KeyError(f"unknown care offering {website_label!r}; add it to config.CARE_TYPE_MAP")
    return config.CARE_TYPE_MAP[website_label]


def money(v):
    """Strict: returns a number or raises. Blank/None never silently becomes 0 (R3)."""
    if isinstance(v, bool):
        raise ValueError(f"not a number: {v!r}")
    if isinstance(v, (int, float)):
        return v
    if isinstance(v, str) and re.fullmatch(r"-?\d+(\.\d+)?", v.strip()):
        return float(v)
    raise ValueError(f"not a number: {v!r}")
