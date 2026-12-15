"""Build the 119th Senate co-sponsorship graph from DynamoDB and load it into Neptune.

Author: Aditi Reddy Doma

Graph model
  (:Senator {bioguideId, name, party, state, bills})
  (:Senator)-[:CO_SPONSORS_WITH {shared, weight}]->(:Senator)

Edge weight is the cosine-normalised co-sponsorship strength used throughout the
project:  weight(A,B) = shared(A,B) / sqrt(bills(A) * bills(B))
so a senator who co-sponsors hundreds of bills does not look close to everyone.

Usage (from the Neptune notebook or any host inside the VPC):
    python load_senate_graph.py            # rebuild from scratch
    python load_senate_graph.py --keep     # upsert without wiping the graph
"""
import argparse
import math
from collections import defaultdict
from itertools import combinations

import boto3

from neptune_client import REGION, run, run_retry

NODE_BATCH = 200
EDGE_BATCH = 100   # 500 per batch hit InternalFailureException on db.t3.medium


def scan_bills(table_name="Bills"):
    """Read every record from the DynamoDB Bills table (handles pagination)."""
    table = boto3.resource("dynamodb", region_name=REGION).Table(table_name)
    items, kwargs = [], {}
    while True:
        page = table.scan(**kwargs)
        items += page["Items"]
        if "LastEvaluatedKey" not in page:
            return items
        kwargs["ExclusiveStartKey"] = page["LastEvaluatedKey"]


def build_graph(items):
    """Return (nodes, edges) for every senator pair that shares at least one bill."""
    senators = {}
    senator_bills = defaultdict(set)
    pair_shared = defaultdict(int)

    for bill in items:
        people = [bill.get("Sponsor")] + list(bill.get("Cosponsors") or [])
        ids = set()
        for person in people:
            if person and person.get("bioguideId"):
                pid = person["bioguideId"]
                ids.add(pid)
                senators.setdefault(pid, {
                    "name": person.get("name"),
                    "party": person.get("party"),
                    "state": person.get("state"),
                })
        for pid in ids:
            senator_bills[pid].add(bill["billId"])
        for a, b in combinations(sorted(ids), 2):
            pair_shared[(a, b)] += 1

    nodes = [{"id": sid, **info, "bills": len(senator_bills[sid])} for sid, info in senators.items()]
    edges = [
        {
            "a": a,
            "b": b,
            "shared": n,
            "weight": round(n / math.sqrt(len(senator_bills[a]) * len(senator_bills[b])), 4),
        }
        for (a, b), n in pair_shared.items()
    ]
    return nodes, edges


NODE_QUERY = """
UNWIND $rows AS r
MERGE (s:Senator {bioguideId: r.id})
SET s.name = r.name, s.party = r.party, s.state = r.state, s.bills = r.bills
"""

# MERGE (not CREATE) so a re-run batch never duplicates an edge
EDGE_QUERY = """
UNWIND $rows AS r
MATCH (a:Senator {bioguideId: r.a}), (b:Senator {bioguideId: r.b})
MERGE (a)-[e:CO_SPONSORS_WITH]->(b)
SET e.shared = r.shared, e.weight = r.weight
"""


def load(nodes, edges, wipe=True):
    """Load Senator nodes and CO_SPONSORS_WITH links into Neptune in batches.

    Args:
        nodes: Senator rows.
        edges: Co-sponsorship link rows.
        wipe: If True, delete the whole graph first (use ``--keep`` to upsert instead).
    """
    if wipe:
        run("MATCH (n) DETACH DELETE n")
    for i in range(0, len(nodes), NODE_BATCH):
        run_retry(NODE_QUERY, {"rows": nodes[i:i + NODE_BATCH]})
    for i in range(0, len(edges), EDGE_BATCH):
        run_retry(EDGE_QUERY, {"rows": edges[i:i + EDGE_BATCH]})
        if (i // EDGE_BATCH) % 10 == 0:
            print(f"loaded {min(i + EDGE_BATCH, len(edges))} / {len(edges)} edges")


def verify(expected_nodes, expected_edges):
    """Check that Neptune holds the expected numbers of senators and links.

    Args:
        expected_nodes: Number of senators written.
        expected_edges: Number of links written.

    Returns:
        True if both counts match.
    """
    senators = run("MATCH (s:Senator) RETURN count(s) AS n")["results"][0]["n"]
    links = run("MATCH ()-[r:CO_SPONSORS_WITH]->() RETURN count(r) AS n")["results"][0]["n"]
    print(f"Neptune: {senators} senators (expected {expected_nodes}), "
          f"{links} links (expected {expected_edges})")
    return senators == expected_nodes and links == expected_edges


def main():
    """Command-line entry point: read bills from DynamoDB, build the senator graph, load it into Neptune.
    """
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--keep", action="store_true", help="upsert without wiping the graph first")
    args = parser.parse_args()

    items = scan_bills()
    print(f"{len(items)} bill records read from DynamoDB")
    nodes, edges = build_graph(items)
    print(f"{len(nodes)} senators, {len(edges)} co-sponsor links computed")
    load(nodes, edges, wipe=not args.keep)
    ok = verify(len(nodes), len(edges))
    print("Load verified" if ok else "COUNT MISMATCH - check the load")


if __name__ == "__main__":
    main()
