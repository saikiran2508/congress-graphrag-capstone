"""Add the Demo 1 analysis results to the congress-graph Neptune cluster.

Runs YOUR Demo 1 code unchanged, on the same DynamoDB data:
  build_graph_v2.analyse()           -> 3 blocs, senator centrality, top-10 backbone
  topic_communities.issue_coalitions -> issue coalitions + per-topic bipartisanship
  topic_communities.focus_groups     -> legislative focus groups

and writes the results into Neptune with the same labels graphrag.py expects:
  Senator gets: billCount, degree, strength, closeness, betweenness, eigenvector,
                communityId, community, subCommunityId, clustered, topAreas
  (:Community {communityId, name, size, parties, mostCentral, crossParty})
  (:Senator)-[:MEMBER_OF]->(:Community)
  CO_SPONSORS_WITH gets: backbone (true for the top-10 ties)
  Bill gets: cosponsorCount
  PolicyArea gets: bills, coalitions, crossPartyCoalitions, crossPartyShare
  (:IssueCoalition {coalitionId, policyArea, size, parties, crossParty, leaders})
  (:Senator)-[:IN_COALITION]->(:IssueCoalition)-[:ABOUT]->(:PolicyArea)
  (:FocusGroup {focusId, name, topAreas, size, parties})
  (:Senator)-[:IN_FOCUS_GROUP]->(:FocusGroup)

Neptune cannot store lists, so list values (mostCentral, crossParty, leaders,
topAreas) are stored as text joined with "; ". graphrag.py splits them back.

Safety: the existing senators and links only get NEW properties; nothing of theirs is
removed or overwritten. The only thing ever deleted is this script's own
Community / IssueCoalition / FocusGroup nodes, so a re-run starts them fresh.

Usage (in the aws-neptune-congress-graph notebook, same folder as
neptune_client.py, load_senate_graph.py, build_graph_v2.py, topic_communities.py):
    %pip install networkx scikit-learn      # once, if not installed
    %run load_analysis.py                   # DRY RUN: computes and compares to Demo 1, writes nothing
    %run load_analysis.py --write           # writes to Neptune, then verifies
"""
import argparse
import json
from collections import Counter

from build_graph_v2 import analyse
from load_senate_graph import scan_bills
from neptune_client import run, run_retry
from topic_communities import focus_groups, issue_coalitions, participants

BATCH = 100
SEP = "; "

# What Demo 1 produced from the same 6,791 bills (graph_v2_results.json / deck)
DEMO1 = {
    "senators_clustered": 101,
    "edges_backbone": 794,
    "communities": 3,
    "sub_communities": 4,
    "community_sizes": [52, 30, 19],
    "modularity_backbone": 0.5102,
    "seed_stability_ARI": 0.977,
    "issue_coalitions": 114,
    "focus_groups": 5,
}


def num(x):
    """numpy / Decimal -> plain float for JSON."""
    return None if x is None else float(x)


def joined(xs):
    """Join a list into one "; "-separated string (Neptune cannot store list properties)."""
    return SEP.join(str(x) for x in (xs or []))


# --- Compute (your Demo 1 code) --------------------------------------------
def compute(items):
    """Run the Demo 1 analysis on the 119th Congress bills.

    Args:
        items: Bill records read from DynamoDB.

    Returns:
        Tuple of (bills, analyse result, coalitions, area_stats, focus groups, each senator's top
        areas, focus-group modularity).
    """
    bills = [b for b in items if str(b.get("Congress")) == "119"]
    result = analyse(bills)

    meta = {}
    for b in bills:
        for g, p in participants(b).items():
            meta.setdefault(g, p)
    coalitions, area_stats = issue_coalitions(bills, meta)
    groups, senator_top, q_focus = focus_groups(bills, meta)
    return bills, result, coalitions, area_stats, groups, senator_top, q_focus


def compare(result, coalitions, groups):
    """Check the recomputed results against the published Demo 1 numbers and print the comparison.

    Args:
        result: Output of ``build_graph_v2.analyse``.
        coalitions: Issue coalitions.
        groups: Focus groups.

    Returns:
        True if every check matches.
    """
    m = result["metrics"]
    sizes = [c["size"] for c in m["community_table"]]
    got = {
        "senators_clustered": m["senators_clustered"],
        "edges_backbone": m["edges_backbone"],
        "communities": m["communities"],
        "sub_communities": m["sub_communities"],
        "community_sizes": sizes,
        "modularity_backbone": round(m["modularity_backbone"], 4),
        "seed_stability_ARI": round(m["seed_stability_ARI"], 3),
        "issue_coalitions": len(coalitions),
        "focus_groups": len(groups),
    }
    print("\nComparison with Demo 1:")
    all_ok = True
    for k, want in DEMO1.items():
        ok = got[k] == want
        all_ok &= ok
        print(f"  [{'OK ' if ok else 'DIFF'}] {k:<20} {str(got[k]):<16} (Demo 1: {want})")
    print("\nBlocs:")
    for c in m["community_table"]:
        print(f"  [{c['id']}] {c['name']:<34} size={c['size']:3d} {c['parties']}  "
              f"central: {', '.join(c['mostCentral'][:3])}")
        if c["crossParty"]:
            print(f"      cross-party members: {', '.join(c['crossParty'])}")
    print(f"  Excluded from clustering (<50 bills): {m['excluded_low_activity']}")
    return all_ok


# --- Rows for Neptune -------------------------------------------------------
def build_rows(bills, result, coalitions, area_stats, groups, senator_top):
    """Turn the analysis results into row dicts ready for batched openCypher writes.

    Args:
        bills: Bill records.
        result: Output of ``build_graph_v2.analyse``.
        coalitions: Issue coalitions.
        area_stats: Per-policy-area statistics.
        groups: Focus groups.
        senator_top: Each senator's top policy areas.

    Returns:
        Dict of row lists keyed by what they load (senators, communities, member_of, edges, ...).
    """
    G, backbone, m = result["G"], result["backbone"], result["metrics"]

    senators = []
    for n, d in G.nodes(data=True):
        senators.append({
            "id": n,
            "billCount": int(d["billCount"]),
            "degree": num(d["degree"]), "strength": num(d["strength"]),
            "closeness": num(d["closeness"]), "betweenness": num(d["betweenness"]),
            "eigenvector": num(d["eigenvector"]),
            "communityId": d.get("communityId"),
            "community": d.get("community") or "",
            "subCommunityId": d.get("subCommunityId"),
            "clustered": d.get("communityId") is not None,
            "topAreas": joined(senator_top.get(n)),
        })

    communities = [{
        "communityId": c["id"], "name": c["name"], "size": c["size"],
        "parties": json.dumps(c["parties"]),
        "mostCentral": joined(c["mostCentral"]), "crossParty": joined(c["crossParty"]),
    } for c in m["community_table"]]
    member_of = [{"s": n, "c": d["communityId"]} for n, d in G.nodes(data=True)
                 if d.get("communityId") is not None]

    edges = [{"a": a, "b": b, "backbone": tuple(sorted((a, b))) in backbone}
             for a, b in G.edges()]

    cos_counts = []
    for b in bills:
        try:
            n = int(b.get("CosponsorCount") or 0)
        except (TypeError, ValueError):
            n = len(b.get("Cosponsors") or [])
        cos_counts.append({"b": b["billId"], "n": n})

    areas = [{"area": a, "bills": int(v["bills"]), "coalitions": int(v["coalitions"]),
              "crossPartyCoalitions": int(v["crossPartyCoalitions"]),
              "crossPartyShare": num(v["crossPartyShare"])} for a, v in area_stats.items()]

    coal_nodes = [{"coalitionId": c["coalitionId"], "policyArea": c["policyArea"], "size": c["size"],
                   "parties": json.dumps(c["parties"]), "crossParty": bool(c["crossParty"]),
                   "leaders": joined(c["leaders"])} for c in coalitions]
    in_coal = [{"s": g, "c": c["coalitionId"]} for c in coalitions for g in c["members"]]

    focus_nodes = [{"focusId": f["focusId"], "name": f["name"], "topAreas": joined(f["topAreas"]),
                    "size": f["size"], "parties": json.dumps(f["parties"])} for f in groups]
    in_focus = [{"s": g, "f": f["focusId"]} for f in groups for g in f["members"]]

    return {"senators": senators, "communities": communities, "member_of": member_of,
            "edges": edges, "cos_counts": cos_counts, "areas": areas,
            "coal_nodes": coal_nodes, "in_coal": in_coal,
            "focus_nodes": focus_nodes, "in_focus": in_focus}


# --- Queries ----------------------------------------------------------------
# MATCH (never MERGE) on Senator, Bill and PolicyArea: existing nodes only get properties.
SENATOR_Q = """
UNWIND $rows AS r
MATCH (s:Senator {bioguideId: r.id})
SET s.billCount = r.billCount, s.degree = r.degree, s.strength = r.strength,
    s.closeness = r.closeness, s.betweenness = r.betweenness, s.eigenvector = r.eigenvector,
    s.communityId = r.communityId, s.community = r.community,
    s.subCommunityId = r.subCommunityId, s.clustered = r.clustered, s.topAreas = r.topAreas
"""
COMMUNITY_Q = """
UNWIND $rows AS r
MERGE (c:Community {communityId: r.communityId})
SET c.name = r.name, c.size = r.size, c.parties = r.parties,
    c.mostCentral = r.mostCentral, c.crossParty = r.crossParty
"""
MEMBER_OF_Q = """
UNWIND $rows AS r
MATCH (s:Senator {bioguideId: r.s}), (c:Community {communityId: r.c})
MERGE (s)-[:MEMBER_OF]->(c)
"""
# The senator graph stores each pair once (a -> b); match either direction
BACKBONE_Q = """
UNWIND $rows AS r
MATCH (a:Senator {bioguideId: r.a})-[e:CO_SPONSORS_WITH]-(b:Senator {bioguideId: r.b})
SET e.backbone = r.backbone
"""
COS_COUNT_Q = """
UNWIND $rows AS r
MATCH (b:Bill {billId: r.b})
SET b.cosponsorCount = r.n
"""
AREA_Q = """
UNWIND $rows AS r
MATCH (p:PolicyArea {name: r.area})
SET p.bills = r.bills, p.coalitions = r.coalitions,
    p.crossPartyCoalitions = r.crossPartyCoalitions, p.crossPartyShare = r.crossPartyShare
"""
COALITION_Q = """
UNWIND $rows AS r
MERGE (c:IssueCoalition {coalitionId: r.coalitionId})
SET c.policyArea = r.policyArea, c.size = r.size, c.parties = r.parties,
    c.crossParty = r.crossParty, c.leaders = r.leaders
WITH c, r
MATCH (p:PolicyArea {name: r.policyArea})
MERGE (c)-[:ABOUT]->(p)
"""
IN_COALITION_Q = """
UNWIND $rows AS r
MATCH (s:Senator {bioguideId: r.s}), (c:IssueCoalition {coalitionId: r.c})
MERGE (s)-[:IN_COALITION]->(c)
"""
FOCUS_Q = """
UNWIND $rows AS r
MERGE (f:FocusGroup {focusId: r.focusId})
SET f.name = r.name, f.topAreas = r.topAreas, f.size = r.size, f.parties = r.parties
"""
IN_FOCUS_Q = """
UNWIND $rows AS r
MATCH (s:Senator {bioguideId: r.s}), (f:FocusGroup {focusId: r.f})
MERGE (s)-[:IN_FOCUS_GROUP]->(f)
"""


def load_in_batches(label, query, rows):
    """Run a write query over rows in batches of ``BATCH``, with retries.

    Args:
        label: Name printed in the progress message.
        query: openCypher query that takes ``$rows``.
        rows: Row dicts to write.
    """
    for i in range(0, len(rows), BATCH):
        run_retry(query, {"rows": rows[i:i + BATCH]})
    print(f"  {label}: {len(rows)}")


def write(rows):
    """Replace this script's analysis nodes in Neptune and write all rows.

    Only Community, IssueCoalition and FocusGroup nodes are deleted first; senators, bills and
    their links are updated with MERGE.

    Args:
        rows: Output of ``build_rows``.
    """
    print("\nClearing this script's own analysis nodes (Community, IssueCoalition, FocusGroup)...")
    for label in ("Community", "IssueCoalition", "FocusGroup"):
        run_retry(f"MATCH (n:{label}) DETACH DELETE n")

    print("Writing to Neptune...")
    load_in_batches("Senator properties", SENATOR_Q, rows["senators"])
    load_in_batches("Community", COMMUNITY_Q, rows["communities"])
    load_in_batches("MEMBER_OF", MEMBER_OF_Q, rows["member_of"])
    load_in_batches("CO_SPONSORS_WITH backbone flag", BACKBONE_Q, rows["edges"])
    load_in_batches("Bill cosponsorCount", COS_COUNT_Q, rows["cos_counts"])
    load_in_batches("PolicyArea stats", AREA_Q, rows["areas"])
    load_in_batches("IssueCoalition", COALITION_Q, rows["coal_nodes"])
    load_in_batches("IN_COALITION", IN_COALITION_Q, rows["in_coal"])
    load_in_batches("FocusGroup", FOCUS_Q, rows["focus_nodes"])
    load_in_batches("IN_FOCUS_GROUP", IN_FOCUS_Q, rows["in_focus"])


# --- Checks -----------------------------------------------------------------
def count(query):
    """Run a ``RETURN count(...) AS n`` query and return n."""
    return run(query)["results"][0]["n"]


def verify(rows):
    """Compare the counts stored in Neptune with the counts that were written.

    Args:
        rows: Output of ``build_rows``.

    Returns:
        True if every count matches.
    """
    print("\nCounts in Neptune:")
    checks = [
        ("Community", "MATCH (c:Community) RETURN count(c) AS n", len(rows["communities"])),
        ("MEMBER_OF", "MATCH ()-[r:MEMBER_OF]->() RETURN count(r) AS n", len(rows["member_of"])),
        ("backbone links", "MATCH ()-[e:CO_SPONSORS_WITH]->() WHERE e.backbone = true RETURN count(e) AS n",
         sum(e["backbone"] for e in rows["edges"])),
        ("IssueCoalition", "MATCH (c:IssueCoalition) RETURN count(c) AS n", len(rows["coal_nodes"])),
        ("IN_COALITION", "MATCH ()-[r:IN_COALITION]->() RETURN count(r) AS n", len(rows["in_coal"])),
        ("FocusGroup", "MATCH (f:FocusGroup) RETURN count(f) AS n", len(rows["focus_nodes"])),
        ("IN_FOCUS_GROUP", "MATCH ()-[r:IN_FOCUS_GROUP]->() RETURN count(r) AS n", len(rows["in_focus"])),
        ("senators w/ eigenvector", "MATCH (s:Senator) WHERE s.eigenvector IS NOT NULL RETURN count(s) AS n",
         len(rows["senators"])),
    ]
    for label, q, want in checks:
        got = count(q)
        print(f"  [{'OK ' if got == want else 'DIFF'}] {label:<24} {got:>5}   (expected {want})")

    senators = count("MATCH (s:Senator) RETURN count(s) AS n")
    links = count("MATCH ()-[r:CO_SPONSORS_WITH]->() RETURN count(r) AS n")
    bills = count("MATCH (b:Bill) RETURN count(b) AS n")
    print(f"  Untouched: {senators} senators (expect 104), {links} co-sponsor links (expect 5345), "
          f"{bills} bills (expect 6791)")

    print("\nDemo 1 check - Klobuchar:")
    r = run("""
        MATCH (s:Senator {bioguideId: 'K000367'})-[:MEMBER_OF]->(c:Community)
        OPTIONAL MATCH (s)-[:IN_COALITION]->(ic:IssueCoalition)
        WHERE ic.policyArea = 'Agriculture and Food'
        RETURN c.name AS bloc, ic.size AS agSize, ic.parties AS agParties
    """)["results"]
    for row in r:
        print(f"  Bloc: {row['bloc']}  |  Agriculture coalition: {row['agSize']} senators {row['agParties']}")
    print("  (Demo 1: Democratic-led bipartisan bloc; agriculture coalition of 28 D + 1 R)")


def main():
    """Command-line entry point: dry run by default; ``--write`` writes the results to Neptune."""
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--write", action="store_true",
                        help="actually write to Neptune (default is a dry run)")
    args = parser.parse_args()

    items = scan_bills()
    print(f"{len(items)} bill records read from DynamoDB")
    bills, result, coalitions, area_stats, groups, senator_top, q_focus = compute(items)
    all_ok = compare(result, coalitions, groups)
    print(f"\nIssue coalitions: {len(coalitions)} across {len(area_stats)} policy areas; "
          f"focus groups: {len(groups)} (modularity {q_focus:.3f})")
    for g in groups:
        print(f"  [{g['focusId']}] {g['name'][:60]:<60} size={g['size']:2d} {g['parties']}")

    rows = build_rows(bills, result, coalitions, area_stats, groups, senator_top)

    if not args.write:
        print("\nDRY RUN - nothing written.",
              "Everything matches Demo 1." if all_ok else "Some numbers differ from Demo 1 - send me a screenshot before writing.")
        print("When ready:  %run load_analysis.py --write")
        return

    write(rows)
    verify(rows)


if __name__ == "__main__":
    main()
