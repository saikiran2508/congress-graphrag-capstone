"""Build the Semester 2 Senate co-sponsorship graph, detect communities, and load it into Neo4j.

Edge weight between two senators is the cosine (Salton) similarity of the bills they took
part in. Each senator keeps their TOP_K strongest ties (the backbone), and Louvain finds the
voting blocs on that backbone. ``analyse`` is also reused by ``load_analysis.py`` for Neptune.
See the comment block below for the full design notes and usage.
"""
## @package senator_graph.build_graph_v2
#  Semester 2 co-sponsorship graph: builds it from the expanded Senate corpus,
#  detects communities, and loads a GraphRAG-ready graph into Neo4j.
#
#  What changed from Semester 1 (build_graph.py + run_clustering_v2.py):
#    1. Corpus: S. only (4,236)  ->  S + S.Res. + S.J.Res. + S.Con.Res. (6,791)
#    2. Activity cutoff: senators with < MIN_BILLS bills are kept as nodes but
#       excluded from clustering. In Semester 1, Vance and Rubio (2 bills each,
#       left Jan 2025) formed a spurious 2-member "splinter" community.
#    3. Backbone: instead of a global p75 weight cutoff (which left 5-6 senators
#       isolated), each senator keeps their TOP_K strongest ties. Every active
#       senator stays in the graph, and low-volume senators are not dropped just
#       because all their weights are small.
#    4. Graph model: Bill and PolicyArea nodes are added alongside Senator nodes,
#       so GraphRAG can answer multi-hop questions (senator -> bill -> subject).
#
#  Edge weight (unchanged): w(A,B) = shared(A,B) / sqrt(|bills A| * |bills B|)
#  (cosine / Salton similarity on bill participation)
#
#  Usage:
#    python build_graph_v2.py --input bills_cache.json --dry-run    # compute only
#    python build_graph_v2.py --input bills_cache.json --inspect    # show what is in Neo4j now
#    python build_graph_v2.py --input bills_cache.json              # compute + load (MERGE)
#    python build_graph_v2.py --input bills_cache.json --reset      # wipe Neo4j first, then load
#
#  Neo4j credentials come from .env: NEO4J_URI, NEO4J_USERNAME (or NEO4J_USER),
#  NEO4J_PASSWORD, optional NEO4J_DATABASE.

import os
import json
import math
import argparse
from collections import Counter, defaultdict
from itertools import combinations

import numpy as np
import networkx as nx
from networkx.algorithms import community as nxc
from sklearn.metrics import adjusted_rand_score

MIN_BILLS = 50      # activity cutoff for clustering
TOP_K = 10          # strongest ties kept per senator in the backbone
RESOLUTION = 1.0    # Louvain resolution for communities
SUB_RESOLUTION = 1.5  # Louvain resolution for sub-communities
SEED = 42
BATCH = 500


# ---------------------------------------------------------------------------
# Graph construction
# ---------------------------------------------------------------------------

## Sponsor + co-sponsors with a bioguideId, de-duplicated, sponsor first.
def participants(bill: dict) -> list:
    """Return the sponsor and co-sponsors of a bill, without duplicates.

    Args:
        bill: Bill record with ``Sponsor`` and ``Cosponsors`` fields.

    Returns:
        List of member dicts (each with ``bioguideId``, name, party, state).
    """
    out, seen = [], set()
    sp = bill.get("Sponsor") or {}
    for p in [sp] + list(bill.get("Cosponsors") or []):
        g = p.get("bioguideId")
        if g and g not in seen:
            seen.add(g)
            out.append(p)
    return out


## Builds the full weighted senator graph (all senators, all edges).
def build_full_graph(bills: list) -> nx.Graph:
    """Build the weighted co-sponsorship graph over every senator.

    Args:
        bills: Bill records for one Congress.

    Returns:
        networkx Graph with one node per senator (name, party, state, bill count) and an edge per
        pair that shared a bill, with ``shared`` count and cosine ``weight``.
    """
    member_bills, meta, shared = defaultdict(set), {}, Counter()
    for b in bills:
        ps = participants(b)
        for p in ps:
            member_bills[p["bioguideId"]].add(b["billId"])
            meta.setdefault(p["bioguideId"], p)
        for a, c in combinations(sorted(p["bioguideId"] for p in ps), 2):
            shared[(a, c)] += 1

    G = nx.Graph()
    for g, m in meta.items():
        G.add_node(g, name=m.get("name"), party=m.get("party"), state=m.get("state"),
                   billCount=len(member_bills[g]))
    for (a, c), n in shared.items():
        w = n / math.sqrt(len(member_bills[a]) * len(member_bills[c]))
        G.add_edge(a, c, shared=n, weight=w)
    return G


## Keeps each node's k strongest edges (union over both endpoints).
def top_k_backbone(G: nx.Graph, k: int) -> nx.Graph:
    """Keep each senator's k strongest ties.

    Args:
        G: Full weighted graph.
        k: Number of ties kept per senator.

    Returns:
        A new graph with all nodes and only the backbone edges.
    """
    H = nx.Graph()
    H.add_nodes_from(G.nodes(data=True))
    for u in G:
        for v, d in sorted(G[u].items(), key=lambda x: -x[1]["weight"])[:k]:
            H.add_edge(u, v, **d)
    return H


def to_labels(comms) -> dict:
    """Turn a list of communities into a node -> community index map (largest community = 0)."""
    return {n: i for i, c in enumerate(sorted(comms, key=len, reverse=True)) for n in c}


def caucus(party: str) -> str:
    """Map a party code to its caucus: independents (I, ID) count as Democrats."""
    return "D" if party in ("D", "I", "ID") else party


## Names a community from its party mix, e.g. "Republican bloc" or "Democratic bloc (+2 R)".
def community_name(G: nx.Graph, members: list, used: Counter) -> str:
    """Give a community a readable name such as "Republican bloc" or "Democratic-led bipartisan bloc".

    Args:
        G: Graph holding each member's party.
        members: Node ids in the community.
        used: Counter of names already given, used to add a number to repeated names.

    Returns:
        The community name.
    """
    mix = Counter(caucus(G.nodes[m]["party"]) for m in members)
    major, n = mix.most_common(1)[0]
    party = {"R": "Republican", "D": "Democratic"}.get(major, major)
    base = f"{party}-led bipartisan bloc" if len(members) > n else f"{party} bloc"
    used[base] += 1
    return base if used[base] == 1 else f"{base} {used[base]}"


# ---------------------------------------------------------------------------
# Analysis
# ---------------------------------------------------------------------------

def analyse(bills: list) -> dict:
    """Run the full Demo 1 analysis: graph, centrality, backbone, Louvain blocs and stability checks.

    Args:
        bills: Bill records for one Congress.

    Returns:
        Dict with ``G`` (graph with centrality and community on every node), ``backbone``
        (backbone edges) and ``metrics`` (modularity, ARI stability across seeds and k, etc.).
    """
    G = build_full_graph(bills)

    # Centrality on the full weighted graph (every senator)
    for u, v, d in G.edges(data=True):
        d["distance"] = 1.0 / d["weight"]
    deg = nx.degree_centrality(G)
    wdeg = dict(G.degree(weight="weight"))
    clo = nx.closeness_centrality(G, distance="distance")
    btw = nx.betweenness_centrality(G, weight="distance", seed=SEED)
    eig = nx.eigenvector_centrality(G, weight="weight", max_iter=5000)
    for n in G:
        G.nodes[n].update(degree=deg[n], strength=wdeg[n], closeness=clo[n],
                          betweenness=btw[n], eigenvector=eig[n])

    active = [n for n in G if G.nodes[n]["billCount"] >= MIN_BILLS]
    excluded = [n for n in G if n not in active]
    A = G.subgraph(active).copy()
    B = top_k_backbone(A, TOP_K)

    comms = nxc.louvain_communities(B, weight="weight", resolution=RESOLUTION, seed=SEED)
    subs = nxc.louvain_communities(B, weight="weight", resolution=SUB_RESOLUTION, seed=SEED)
    lab, sub = to_labels(comms), to_labels(subs)

    # Stability across 20 random seeds
    nodes = list(B)
    runs = [to_labels(nxc.louvain_communities(B, weight="weight", resolution=RESOLUTION, seed=s))
            for s in range(20)]
    seed_ari = float(np.mean([adjusted_rand_score([runs[0][n] for n in nodes],
                                                  [r[n] for n in nodes]) for r in runs[1:]]))

    # Robustness across k
    k_sweep = []
    for k in (5, 8, 10, 15, 20):
        Bk = top_k_backbone(A, k)
        lk = to_labels(nxc.louvain_communities(Bk, weight="weight", resolution=RESOLUTION, seed=SEED))
        k_sweep.append({"k": k, "communities": len(set(lk.values())),
                        "ARI_vs_k10": adjusted_rand_score([lab[n] for n in nodes], [lk[n] for n in nodes])})

    groups = defaultdict(list)
    for n, l in lab.items():
        groups[l].append(n)
    used, communities = Counter(), []
    for l in sorted(groups, key=lambda x: -len(groups[x])):
        ms = groups[l]
        name = community_name(B, ms, used)
        top = sorted(ms, key=lambda m: -G.nodes[m]["eigenvector"])[:5]
        cross = [G.nodes[m]["name"] for m in ms
                 if caucus(G.nodes[m]["party"]) != Counter(caucus(G.nodes[x]["party"]) for x in ms).most_common(1)[0][0]]
        communities.append({"id": l, "name": name, "size": len(ms),
                            "parties": dict(Counter(G.nodes[m]["party"] for m in ms)),
                            "mostCentral": [G.nodes[m]["name"] for m in top],
                            "crossParty": cross})
        for m in ms:
            G.nodes[m]["communityId"] = l
            G.nodes[m]["community"] = name
            G.nodes[m]["subCommunityId"] = sub[m]
    for e in excluded:
        G.nodes[e]["communityId"] = None
    backbone_edges = {tuple(sorted(e)) for e in B.edges()}

    party_split = [{n for n in A if caucus(A.nodes[n]["party"]) == "D"},
                   {n for n in A if caucus(A.nodes[n]["party"]) != "D"}]
    metrics = {
        "records": len(bills),
        "records_by_type": dict(Counter(b["Type"] for b in bills)),
        "senators_total": G.number_of_nodes(),
        "senators_clustered": len(active),
        "excluded_low_activity": [(G.nodes[e]["name"], G.nodes[e]["billCount"]) for e in excluded],
        "edges_full": G.number_of_edges(),
        "edges_backbone": B.number_of_edges(),
        "isolated_in_backbone": sum(1 for n in B if B.degree(n) == 0),
        "communities": len(groups),
        "sub_communities": len(set(sub.values())),
        "modularity_backbone": nxc.modularity(B, comms, weight="weight"),
        "modularity_full_graph": nxc.modularity(A, comms, weight="weight"),
        "modularity_party_split_full_graph": nxc.modularity(A, party_split, weight="weight"),
        "seed_stability_ARI": seed_ari,
        "k_sweep": k_sweep,
        "community_table": communities,
        "semester1_reference": {"records": 4236, "senators": 100, "edges": 5029,
                                "modularity_p75": 0.3872, "communities": 3,
                                "isolated": 6, "artifact_community": "Vance + Rubio (2 bills each)"},
    }
    return {"G": G, "backbone": backbone_edges, "metrics": metrics}


# ---------------------------------------------------------------------------
# Neo4j
# ---------------------------------------------------------------------------

def neo4j_driver():
    """Create a Neo4j driver from .env settings.

    Returns:
        Tuple of (driver, database name or None).

    Raises:
        SystemExit: If NEO4J_URI or NEO4J_PASSWORD is missing.
    """
    from dotenv import load_dotenv
    from neo4j import GraphDatabase
    load_dotenv()
    uri = os.getenv("NEO4J_URI")
    user = os.getenv("NEO4J_USERNAME") or os.getenv("NEO4J_USER") or "neo4j"
    pwd = os.getenv("NEO4J_PASSWORD")
    if not uri or not pwd:
        raise SystemExit("Set NEO4J_URI and NEO4J_PASSWORD in .env")
    return GraphDatabase.driver(uri, auth=(user, pwd)), os.getenv("NEO4J_DATABASE")


def inspect(driver, db) -> None:
    """Print node and relationship counts currently stored in Neo4j."""
    with driver.session(database=db) as s:
        print("Node labels:")
        for r in s.run("MATCH (n) RETURN labels(n) AS l, count(*) AS c ORDER BY c DESC"):
            print(f"  {r['l']}: {r['c']}")
        print("Relationship types:")
        for r in s.run("MATCH ()-[r]->() RETURN type(r) AS t, count(*) AS c ORDER BY c DESC"):
            print(f"  {r['t']}: {r['c']}")


def batched(rows, n=BATCH):
    """Yield successive slices of ``rows`` with at most ``n`` items each."""
    for i in range(0, len(rows), n):
        yield rows[i:i + n]


def load(driver, db, bills: list, result: dict, reset: bool) -> None:
    """Write senators, bills, policy areas, co-sponsorship edges and communities to Neo4j.

    Uses MERGE, so it is safe to run more than once.

    Args:
        driver: Neo4j driver.
        db: Database name (None for the default).
        bills: Bill records.
        result: Output of ``analyse``.
        reset: If True, delete the whole graph first.
    """
    G, backbone, m = result["G"], result["backbone"], result["metrics"]
    with driver.session(database=db) as s:
        if reset:
            print("Deleting existing graph...")
            s.run("MATCH (n) CALL (n) { DETACH DELETE n } IN TRANSACTIONS OF 2000 ROWS").consume()

        for q in ["CREATE CONSTRAINT senator_id IF NOT EXISTS FOR (n:Senator) REQUIRE n.bioguideId IS UNIQUE",
                  "CREATE CONSTRAINT bill_id IF NOT EXISTS FOR (n:Bill) REQUIRE n.billId IS UNIQUE",
                  "CREATE CONSTRAINT policy_name IF NOT EXISTS FOR (n:PolicyArea) REQUIRE n.name IS UNIQUE",
                  "CREATE CONSTRAINT community_id IF NOT EXISTS FOR (n:Community) REQUIRE n.communityId IS UNIQUE",
                  "CREATE INDEX senator_name IF NOT EXISTS FOR (n:Senator) ON (n.name)"]:
            s.run(q).consume()

        senators = [{"bioguideId": n, **{k: v for k, v in d.items() if k != "distance"}}
                    for n, d in G.nodes(data=True)]
        for chunk in batched(senators):
            s.run("""UNWIND $rows AS r
                     MERGE (n:Senator {bioguideId: r.bioguideId})
                     SET n.name = r.name, n.party = r.party, n.state = r.state,
                         n.billCount = r.billCount, n.degree = r.degree, n.strength = r.strength,
                         n.closeness = r.closeness, n.betweenness = r.betweenness,
                         n.eigenvector = r.eigenvector, n.communityId = r.communityId,
                         n.community = r.community, n.subCommunityId = r.subCommunityId,
                         n.clustered = r.communityId IS NOT NULL""", rows=chunk).consume()
        print(f"  Senator: {len(senators)}")

        comms = [{"communityId": c["id"], "name": c["name"], "size": c["size"],
                  "parties": json.dumps(c["parties"]), "mostCentral": c["mostCentral"],
                  "crossParty": c["crossParty"]} for c in m["community_table"]]
        s.run("""UNWIND $rows AS r
                 MERGE (c:Community {communityId: r.communityId})
                 SET c.name = r.name, c.size = r.size, c.parties = r.parties,
                     c.mostCentral = r.mostCentral, c.crossParty = r.crossParty
                 WITH c, r
                 MATCH (s:Senator {communityId: r.communityId})
                 MERGE (s)-[:MEMBER_OF]->(c)""", rows=comms).consume()
        print(f"  Community: {len(comms)}")

        edges = [{"a": a, "b": b, "shared": d["shared"], "weight": d["weight"],
                  "backbone": tuple(sorted((a, b))) in backbone}
                 for a, b, d in G.edges(data=True)]
        for chunk in batched(edges, 2000):
            s.run("""UNWIND $rows AS r
                     MATCH (a:Senator {bioguideId: r.a}), (b:Senator {bioguideId: r.b})
                     MERGE (a)-[e:CO_SPONSORS_WITH]-(b)
                     SET e.shared = r.shared, e.weight = r.weight, e.backbone = r.backbone""",
                  rows=chunk).consume()
        print(f"  CO_SPONSORS_WITH: {len(edges)}")

        rows = [{"billId": b["billId"], "type": b.get("Type"), "number": b.get("Number"),
                 "title": b.get("Title"), "introduced": b.get("Introduced"),
                 "status": b.get("Status"), "becameLaw": b.get("BecameLaw"),
                 "policyArea": b.get("Subject"), "subjects": b.get("Keywords") or [],
                 "latestAction": b.get("LatestAction"), "latestActionDate": b.get("LatestActionDate"),
                 "cosponsorCount": b.get("CosponsorCount"), "url": b.get("url"),
                 "sponsor": (b.get("Sponsor") or {}).get("bioguideId"),
                 "cosponsors": [{"id": c["bioguideId"], "date": c.get("sponsorshipDate"),
                                 "original": bool(c.get("isOriginalCosponsor"))}
                                for c in b.get("Cosponsors") or [] if c.get("bioguideId")]}
                for b in bills]
        for i, chunk in enumerate(batched(rows)):
            s.run("""UNWIND $rows AS r
                     MERGE (b:Bill {billId: r.billId})
                     SET b.type = r.type, b.number = r.number, b.title = r.title,
                         b.introduced = r.introduced, b.status = r.status,
                         b.becameLaw = r.becameLaw, b.policyArea = r.policyArea,
                         b.subjects = r.subjects, b.latestAction = r.latestAction,
                         b.latestActionDate = r.latestActionDate,
                         b.cosponsorCount = r.cosponsorCount, b.url = r.url
                     WITH b, r
                     FOREACH (_ IN CASE WHEN r.policyArea IS NULL THEN [] ELSE [1] END |
                       MERGE (p:PolicyArea {name: r.policyArea})
                       MERGE (b)-[:IN_POLICY_AREA]->(p))
                     CALL (b, r) {
                       MATCH (s:Senator {bioguideId: r.sponsor})
                       MERGE (s)-[:SPONSORED]->(b)
                     }
                     CALL (b, r) {
                       UNWIND r.cosponsors AS c
                       MATCH (s:Senator {bioguideId: c.id})
                       MERGE (s)-[e:COSPONSORED]->(b)
                       SET e.date = c.date, e.original = c.original
                     }""", rows=chunk).consume()
            print(f"  Bill: {min((i + 1) * BATCH, len(rows))}/{len(rows)}", end="\r")
        print()
    inspect(driver, db)


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

def main() -> None:
    """Command-line entry point: compute the graph and optionally load it into Neo4j."""
    ap = argparse.ArgumentParser(description="Build Semester 2 co-sponsorship graph and load into Neo4j.")
    ap.add_argument("--input", default="bills_cache.json")
    ap.add_argument("--congress", type=int, default=119)
    ap.add_argument("--out", default="graph_v2_results.json")
    ap.add_argument("--dry-run", action="store_true", help="Compute only; do not touch Neo4j.")
    ap.add_argument("--inspect", action="store_true", help="Print what is in Neo4j now and exit.")
    ap.add_argument("--reset", action="store_true", help="Delete everything in Neo4j before loading.")
    args = ap.parse_args()

    if args.inspect:
        d, db = neo4j_driver()
        inspect(d, db)
        d.close()
        return

    with open(args.input, encoding="utf-8") as f:
        bills = [b for b in json.load(f) if int(b.get("Congress") or 0) == args.congress]

    result = analyse(bills)
    m = result["metrics"]
    with open(args.out, "w", encoding="utf-8") as f:
        json.dump(m, f, indent=2)

    print(f"Records: {m['records']}  {m['records_by_type']}")
    print(f"Senators: {m['senators_total']} total, {m['senators_clustered']} clustered; "
          f"excluded (<{MIN_BILLS} bills): {m['excluded_low_activity']}")
    print(f"Edges: {m['edges_full']} full, {m['edges_backbone']} backbone (top-{TOP_K}); "
          f"isolated: {m['isolated_in_backbone']}")
    print(f"Communities: {m['communities']}  sub-communities: {m['sub_communities']}")
    print(f"Modularity (backbone): {m['modularity_backbone']:.4f}   "
          f"seed stability ARI: {m['seed_stability_ARI']:.3f}")
    for c in m["community_table"]:
        print(f"  [{c['id']}] {c['name']:40s} size={c['size']:3d} {c['parties']}  "
              f"central: {', '.join(c['mostCentral'][:3])}")
        if c["crossParty"]:
            print(f"      cross-party members: {', '.join(c['crossParty'])}")
    print(f"Saved metrics to {args.out}")

    if args.dry_run:
        return
    d, db = neo4j_driver()
    print("\nLoading into Neo4j...")
    load(d, db, bills, result, args.reset)
    d.close()
    print("Done.")


if __name__ == "__main__":
    main()
