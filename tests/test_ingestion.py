"""Data ingestion tests: Congress.gov records are parsed into the DynamoDB formats the graph uses.

Covers ``ingestion/bills_senate.py`` and ``ingestion/current_reps_ingestion.py``. No network
or AWS calls are made.
"""
from decimal import Decimal

import bills_senate as bs
import current_reps_ingestion as cr

DETAIL = {
    "congress": 119, "number": "1021", "type": "S", "title": "Farm Workforce Act",
    "introducedDate": "2025-03-13", "originChamber": "Senate",
    "sponsors": [{"firstName": "Amy", "lastName": "Klobuchar", "bioguideId": "K000367",
                  "party": "D", "state": "MN"}],
    "latestAction": {"text": "Read twice and referred to the Committee on Agriculture.",
                     "actionDate": "2025-03-13"},
}
COSPONSORS = [
    {"firstName": "John", "lastName": "Hoeven", "bioguideId": "H001061", "party": "R", "state": "ND"},
    {"fullName": "Sen. Tina Smith", "bioguideId": "S001203", "party": "D", "state": "MN"},
    "not-a-dict",
]
SUBJECTS = {"policyArea": "Agriculture and Food", "legislativeSubjects": ["Farmland"]}


def test_to_dynamo_converts_floats_and_drops_none():
    out = bs.to_dynamo({"w": 0.25, "nested": [1.5, None], "skip": None})
    assert out == {"w": Decimal("0.25"), "nested": [Decimal("1.5")]}


def test_build_url_uses_type_slug():
    assert bs.build_url(119, "sres", 229) == "https://www.congress.gov/bill/119th-congress/senate-resolution/229"
    assert bs.build_url(119, "S", 1).endswith("/senate-bill/1")


def test_parse_sponsor_builds_full_name():
    assert bs.parse_sponsor(DETAIL) == {"name": "Amy Klobuchar", "bioguideId": "K000367",
                                        "party": "D", "state": "MN"}
    assert bs.parse_sponsor({}) is None


def test_parse_cosponsors_skips_bad_rows_and_falls_back_to_full_name():
    names = [c["name"] for c in bs.parse_cosponsors(COSPONSORS)]
    assert names == ["John Hoeven", "Sen. Tina Smith"]


def test_parse_bill_status_priority():
    def status(text, laws=None):
        return bs.parse_bill_status({"laws": laws or [], "latestAction": {"text": text}})["status"]
    assert status("Became Public Law No: 119-5.", laws=[{"number": "119-5"}]) == "Enacted"
    assert status("Vetoed by President.") == "Vetoed"
    assert status("Passed Senate without amendment by Yea-Nay Vote.") == "Passed Senate"
    assert status("Read twice and referred to the Committee on Finance.") == "Referred to Committee"
    assert status("Introduced in Senate") == "Introduced"
    assert status("Placed on the calendar") == "In Progress"


def test_build_item_matches_graph_schema():
    item = bs.build_item({}, DETAIL, COSPONSORS, SUBJECTS)
    assert item["billId"] == "119-S-1021"          # same id format the Neptune graph uses
    assert item["Number"] == 1021 and item["Type"] == "S"
    assert item["Subject"] == "Agriculture and Food"
    assert item["Sponsor"]["bioguideId"] == "K000367"
    assert item["CosponsorCount"] == 2 and item["SponsorCount"] == 1
    assert item["Status"] == "Referred to Committee" and item["BecameLaw"] is False


def test_extract_members_handles_both_payload_shapes():
    assert cr.extract_members({"members": [1, 2]}) == [1, 2]
    assert cr.extract_members({"data": {"members": [3]}}) == [3]
    assert cr.extract_members("bad") == []


def test_build_name_from_member():
    assert cr.build_name_from_member({"firstName": "Amy", "lastName": "Klobuchar"}) == "Amy Klobuchar"
    assert cr.build_name_from_member({"name": "Klobuchar, Amy"}) == "Klobuchar, Amy"
    assert cr.build_name_from_member({}) is None


def test_parse_terms_sorted_with_dates():
    member = {"terms": [
        {"congress": 119, "chamber": "Senate", "stateCode": "MN", "startYear": 2025},
        {"congress": 110, "chamber": "Senate", "stateCode": "MN", "startYear": 2007},
    ]}
    terms = cr.parse_terms_from_member(member)
    assert [t["congress"] for t in terms] == [110, 119]
    assert terms[0]["start"] == "2007-01-01" and terms[0]["chamber"] == "Senate"


def test_image_from_member_falls_back_to_placeholder():
    assert cr.image_from_member({"depiction": {"imageUrl": "https://x/img.jpg"}}) == "https://x/img.jpg"
    assert cr.image_from_member({}).endswith("placeholder_square.png")


def test_name_slug():
    assert cr.name_slug("Joaquin Castro") == "joaquin-castro"
    assert cr.name_slug("") == "member"
