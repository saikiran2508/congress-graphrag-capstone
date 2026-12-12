"""Sponsor-bills API tests with the DynamoDB table replaced by a fake."""
from decimal import Decimal

import sponsor_bills as sb


class FakeTable:
    def __init__(self, items):
        self.items = items
        self.last_kwargs = None

    def scan(self, **kwargs):
        self.last_kwargs = kwargs
        return {"Items": self.items}


def test_groups_bills_by_subject(monkeypatch):
    table = FakeTable([
        {"billId": "119-S-1", "Subject": "Health", "CosponsorCount": Decimal("3")},
        {"billId": "119-S-2", "Subject": "Health"},
        {"billId": "119-S-3"},
    ])
    monkeypatch.setattr(sb, "bills_table", table)
    r = sb.app.test_client().get("/bills/sponsor/Amy%20Klobuchar")
    body = r.get_json()
    assert r.status_code == 200
    assert body["sponsor"] == "Amy Klobuchar" and body["billCount"] == 3
    assert [b["billId"] for b in body["billsBySubject"]["Health"]] == ["119-S-1", "119-S-2"]
    assert "Other" in body["billsBySubject"]
    assert table.last_kwargs["ExpressionAttributeValues"] == {":name": "Amy Klobuchar"}


def test_health():
    assert sb.app.test_client().get("/health").get_json() == {"status": "healthy"}
