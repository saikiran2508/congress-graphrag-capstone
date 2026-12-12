"""Add bills and policy areas to the congress-graph Neptune cluster.

Adds to the existing senator graph (never deletes or changes it):
  (:Bill {billId, congress, type, number, title, status, statusRaw, introduced,
          latestAction, latestActionDate, becameLaw, url, keywords, policyArea})
  (:PolicyArea {name})
  (:Senator)-[:SPONSORED]->(:Bill)
  (:Senator)-[:COSPONSORED {date, original}]->(:Bill)
  (:Bill)-[:IN_POLICY_AREA]->(:PolicyArea)

Same labels and relationship names as the Demo 1 Neo4j graph, so graphrag.py
can be ported without renaming anything.

Fixes the Demo 1 bug: resolutions agreed to by unanimous consent were stored as
"In Progress". Their status becomes "Agreed To"; the original stays in statusRaw.

Usage (from the aws-neptune-congress-graph notebook, in a notebook cell):
    %run load_bills.py            # DRY RUN: reads DynamoDB, prints what it would load, writes nothing
    %run load_bills.py --write    # loads into Neptune, then verifies

Needs neptune_client.py and load_senate_graph.py in the same folder.
Uses MERGE everywhere, so it is safe to run more than once.
"""
import argparse
import re

from load_senate_graph import scan_bills
from neptune_client import run, run_retry

BATCH = 100  # same as the senator-graph edge batch; larger batches failed on db.t3.medium

# Counts from the Demo 1 Neo4j graph, used as the target in verify()
NEO4J_TARGETS = {
    "Bill": 6791,
    "PolicyArea": 31,
    "SPONSORED": 6791,
    "COSPONSORED": 35720,
    "IN_POLICY_AREA": 6713,
}

# --- Unanimous-consent fix -------------------------------------------------
# Matches the Senate passing the measure itself, e.g.
#   "Submitted in the Senate, considered, and agreed to ... by Unanimous Consent."
#   "Resolution agreed to in Senate ... by Unanimous Consent."
# but NOT procedural steps such as "Motion to proceed ... agreed to" or
# "Amendment SA 123 agreed to", which do not mean the measure passed.
PASSED_RE = re.compile(
    r"(considered,?\s+and\s+agreed\s+to|resolution\s+agreed\s+to|agreed\s+to\s+in\s+senate)",
    re.IGNORECASE,
)
PROCEDURAL_RE = re.compile(r"(motion\s+to|amendment\s+s[ap]\s*\d+|cloture)", re.IGNORECASE)


def fixed_status(bill):
    """Return the corrected status for one bill."""
    status = bill.get("Status") or ""
    action = bill.get("LatestAction") or ""
    if (
        status == "In Progress"
        and "unanimous consent" in action.lower()
        and PASSED_RE.search(action)
        and not PROCEDURAL_RE.search(action)
    ):
        return "Agreed To"
    return status


# --- Build rows from the DynamoDB records ---------------------------------
def text(value):
    """DynamoDB returns strings, Decimals and bools; Neptune wants plain values."""
    return "" if value is None else str(value)


def build_rows(items):
    """Turn DynamoDB bill records into rows for Bill, PolicyArea and their links.

    Also fixes the Demo 1 status bug: resolutions agreed to by unanimous consent are labeled
    "Agreed To" (the original value is kept in ``statusRaw``).

    Args:
        items: Bill records read from DynamoDB.

    Returns:
        Tuple of (bills, areas, sponsored, cosponsored, in_area) row lists.
    """
    bills, sponsored, cosponsored, in_area = [], [], [], []
    areas = set()
    for b in items:
        bill_id = b["billId"]
        area = text(b.get("Subject")).strip()
        bills.append({
            "billId": bill_id,
            "congress": text(b.get("Congress")),
            "type": text(b.get("Type")),
            "number": text(b.get("Number")),
            "title": text(b.get("Title")),
            "status": fixed_status(b),
            "statusRaw": text(b.get("Status")),
            "introduced": text(b.get("Introduced")),
            "latestAction": text(b.get("LatestAction")),
            "latestActionDate": text(b.get("LatestActionDate")),
            "becameLaw": bool(b.get("BecameLaw")),
            "url": text(b.get("url")),
            # Neptune openCypher does not store list properties, so join keywords
            "keywords": "; ".join(text(k) for k in (b.get("Keywords") or [])),
            "policyArea": area,
        })
        sponsor = b.get("Sponsor") or {}
        if sponsor.get("bioguideId"):
            sponsored.append({"s": sponsor["bioguideId"], "b": bill_id})
        seen = set()
        for c in b.get("Cosponsors") or []:
            cid = (c or {}).get("bioguideId")
            if cid and cid not in seen:
                seen.add(cid)
                cosponsored.append({
                    "s": cid,
                    "b": bill_id,
                    "date": text(c.get("sponsorshipDate")),
                    "original": bool(c.get("isOriginalCosponsor")),
                })
        if area:
            areas.add(area)
            in_area.append({"b": bill_id, "a": area})
    return bills, sorted(areas), sponsored, cosponsored, in_area


# --- Queries (MERGE only: never deletes, never duplicates) -----------------
BILL_Q = """
UNWIND $rows AS r
MERGE (b:Bill {billId: r.billId})
SET b.congress = r.congress, b.type = r.type, b.number = r.number, b.title = r.title,
    b.status = r.status, b.statusRaw = r.statusRaw, b.introduced = r.introduced,
    b.latestAction = r.latestAction, b.latestActionDate = r.latestActionDate,
    b.becameLaw = r.becameLaw, b.url = r.url, b.keywords = r.keywords,
    b.policyArea = r.policyArea
"""
AREA_Q = """
UNWIND $rows AS r
MERGE (:PolicyArea {name: r.name})
"""
# MATCH (not MERGE) on Senator, so the existing senator nodes are never created or changed
SPONSORED_Q = """
UNWIND $rows AS r
MATCH (s:Senator {bioguideId: r.s}), (b:Bill {billId: r.b})
MERGE (s)-[:SPONSORED]->(b)
"""
COSPONSORED_Q = """
UNWIND $rows AS r
MATCH (s:Senator {bioguideId: r.s}), (b:Bill {billId: r.b})
MERGE (s)-[e:COSPONSORED]->(b)
SET e.date = r.date, e.original = r.original
"""
IN_AREA_Q = """
UNWIND $rows AS r
MATCH (b:Bill {billId: r.b}), (a:PolicyArea {name: r.a})
MERGE (b)-[:IN_POLICY_AREA]->(a)
"""


def load_in_batches(label, query, rows):
    """Run a write query over rows in batches, with retries and progress output.

    Args:
        label: Name printed in the progress message.
        query: openCypher query that takes ``$rows``.
        rows: Row dicts to write.
    """
    for i in range(0, len(rows), BATCH):
        run_retry(query, {"rows": rows[i:i + BATCH]})
        done = min(i + BATCH, len(rows))
        if (i // BATCH) % 20 == 0 or done == len(rows):
            print(f"  {label}: {done} / {len(rows)}")


# --- Checks ---------------------------------------------------------------
def count(query):
    """Run a ``RETURN count(...) AS n`` query and return n."""
    return run(query)["results"][0]["n"]


def verify():
    """Compare node and relationship counts in Neptune with the Demo 1 Neo4j targets.

    Returns:
        True if every count matches.
    """
    print("\nCounts in Neptune (target = Demo 1 Neo4j):")
    got = {
        "Bill": count("MATCH (b:Bill) RETURN count(b) AS n"),
        "PolicyArea": count("MATCH (a:PolicyArea) RETURN count(a) AS n"),
        "SPONSORED": count("MATCH ()-[r:SPONSORED]->() RETURN count(r) AS n"),
        "COSPONSORED": count("MATCH ()-[r:COSPONSORED]->() RETURN count(r) AS n"),
        "IN_POLICY_AREA": count("MATCH ()-[r:IN_POLICY_AREA]->() RETURN count(r) AS n"),
    }
    for k, target in NEO4J_TARGETS.items():
        mark = "OK " if got[k] == target else "DIFF"
        print(f"  [{mark}] {k:<15} {got[k]:>6}   (target {target})")

    senators = count("MATCH (s:Senator) RETURN count(s) AS n")
    links = count("MATCH ()-[r:CO_SPONSORS_WITH]->() RETURN count(r) AS n")
    print(f"  Senator graph untouched: {senators} senators (expect 104), "
          f"{links} CO_SPONSORS_WITH (expect 5345)")

    agreed = count("MATCH (b:Bill {status: 'Agreed To'}) RETURN count(b) AS n")
    print(f"  Unanimous-consent fix: {agreed} bills now 'Agreed To'")

    print("\nDemo 1 check - Klobuchar's top Republican agriculture partners")
    print("  (Demo 1 answer: Ernst 15, Marshall 14, Hyde-Smith 13)")
    res = run("""
        MATCH (k:Senator {bioguideId: 'K000367'})-[:SPONSORED|COSPONSORED]->(b:Bill)
              -[:IN_POLICY_AREA]->(a:PolicyArea)
        WHERE a.name CONTAINS 'Agriculture'
        MATCH (p:Senator)-[:SPONSORED|COSPONSORED]->(b)
        WHERE p.party = 'R'
        RETURN p.name AS partner, count(DISTINCT b) AS shared
        ORDER BY shared DESC LIMIT 5
    """)["results"]
    for row in res:
        print(f"  {row['partner']:<25} {row['shared']}")


def main():
    """Command-line entry point: dry run by default; ``--write`` loads the bills into Neptune."""
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--write", action="store_true",
                        help="actually load into Neptune (default is a dry run)")
    args = parser.parse_args()

    items = scan_bills()
    print(f"{len(items)} bill records read from DynamoDB")
    bills, areas, sponsored, cosponsored, in_area = build_rows(items)

    changed = [b for b in bills if b["status"] != b["statusRaw"]]
    print(f"Would load: {len(bills)} bills, {len(areas)} policy areas, "
          f"{len(sponsored)} SPONSORED, {len(cosponsored)} COSPONSORED, "
          f"{len(in_area)} IN_POLICY_AREA")
    print(f"Unanimous-consent fix: {len(changed)} bills 'In Progress' -> 'Agreed To'. Examples:")
    for b in changed[:3]:
        print(f"  {b['billId']}: {b['latestAction'][:110]}")

    if not args.write:
        print("\nDRY RUN - nothing written. Check the numbers above, then run:  %run load_bills.py --write")
        return

    print("\nLoading into Neptune (adds only; nothing is deleted)...")
    load_in_batches("Bill", BILL_Q, bills)
    load_in_batches("PolicyArea", AREA_Q, [{"name": a} for a in areas])
    load_in_batches("SPONSORED", SPONSORED_Q, sponsored)
    load_in_batches("COSPONSORED", COSPONSORED_Q, cosponsored)
    load_in_batches("IN_POLICY_AREA", IN_AREA_Q, in_area)
    verify()


if __name__ == "__main__":
    main()
