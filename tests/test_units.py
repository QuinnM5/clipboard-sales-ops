import pytest

import normalize as N
import propose
import scrape
from conftest import site_fetch


# ---------------------------------------------------------------- normalization
@pytest.mark.parametrize("a,b", [
    ("1125 Logan Boulevard", "1125 Logan Blvd"),
    ("4850 Northwest Sylvania Avenue", "4850 NW Sylvania Ave"),
    ("1120 West Main Street", "1120 W Main St"),
    ("3313 Wilmington Pk", "3313 Wilmington Pike"),
    ("199 Barks Road West", "199 Barks Rd W"),
])
def test_street_equivalents(a, b):
    assert N.street(a) == N.street(b)


def test_po_box_is_not_a_street():
    assert N.street("PO Box 517") != N.street("3156 W Prospect Rd")
    assert N.is_po_box("PO Box 517") and N.is_po_box("P.O. Box 9")


def test_zip5():
    assert N.zip5("45662-1234") == "45662" and N.zip5("") == ""


@pytest.mark.parametrize("crm,web", [
    ("Bellhaven of Sycamore Ridge", "Bellhaven at Sycamore Ridge"),
    ("Bellhaven Health Care Center of Ashland", "Bellhaven Healthcare Centre of Ashland"),
    ("Bellhaven Rehab and Nursing of Grove City", "Bellhaven Rehabilitation & Nursing of Grove City"),
    ("Arbors at Bellhaven Dayton", "The Arbors at Bellhaven - Dayton"),
])
def test_spelling_variants_are_equivalent(crm, web):
    assert N.name_equiv(crm) == N.name_equiv(web)


@pytest.mark.parametrize("crm,web", [
    ("Riverbend Manor Care Center", "Bellhaven of Chagrin Falls"),
    ("Sunny Acres Retirement Home", "Bellhaven Willow Creek"),
    ("Bellhaven of New Carlisle", "Bellhaven of Carlisle"),
])
def test_outdated_names_are_not_equivalent(crm, web):
    assert N.name_equiv(crm) != N.name_equiv(web)


def test_care_map_raises_on_unknown_label():
    assert N.care_type("Short-Term Rehabilitation & Nursing") == "Skilled Nursing"
    assert N.care_type("Memory Support") == "Memory Care"
    with pytest.raises(KeyError):
        N.care_type("Hospice")


# ---------------------------------------------------------------- SOP: needs_chow truth table
def acct(rev, ar):
    return {"account_id": "X", "lifetime_revenue": rev, "outstanding_ar": ar}


@pytest.mark.parametrize("rev,ar,expected", [
    (51250, 3800, True), (47000, 0, False), (0, 500, False), (0, 0, False),
    (100, -50, False),            # credit balance is not outstanding AR
    ("9500", "100", True),        # numeric strings are coerced
])
def test_needs_chow_truth_table(rev, ar, expected):
    assert propose.needs_chow(acct(rev, ar)) is expected


@pytest.mark.parametrize("rev,ar", [(None, 0), ("", 100), (100, None), ("n/a", 5), (True, 5)])
def test_needs_chow_never_treats_blank_as_zero(rev, ar):
    with pytest.raises(propose.UnsafeFinancials):
        propose.needs_chow(acct(rev, ar))


# ---------------------------------------------------------------- scraper (saved HTML)
def test_scraper_finds_all_35_including_homepage_only_findlay(locations):
    assert len(locations) == 35
    slugs = {l["slug"] for l in locations}
    assert "bellhaven-meadows-of-findlay" in slugs      # linked only from the homepage


def test_scraper_fields(locations):
    f = next(l for l in locations if l["slug"] == "bellhaven-meadows-of-findlay")
    assert (f["street"], f["city"], f["state"], f["zip"]) == ("1800 N Blanchard St", "Findlay", "OH", "45840")
    assert f["care_offerings"] == ["Assisted Living", "Memory Support"]


def test_scraper_rejects_broken_markup():
    html = site_fetch("/communities/bellhaven-of-goshen").replace("<dt>Address</dt>", "<dt>Location</dt>")
    with pytest.raises(scrape.ScrapeError):
        scrape.parse_detail(html, "goshen")


def test_scraper_rejects_unknown_care_offering():
    html = site_fetch("/communities/bellhaven-of-goshen").replace("Assisted Living", "Hospice")
    with pytest.raises(scrape.ScrapeError):
        scrape.parse_detail(html, "goshen")


def test_scraper_drop_guard(tmp_path):
    prev = tmp_path / "locations.json"
    prev.write_text("[" + ",".join(["{}"] * 35) + "]")
    with pytest.raises(scrape.ScrapeError):
        scrape.check_drop(20, str(prev))
    scrape.check_drop(34, str(prev))     # small drop is fine
