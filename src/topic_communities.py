"""Topic-aware communities on top of the Semester 2 Senate graph.

Adds two views to the party-line blocs: issue coalitions (Louvain on each policy area's own
co-sponsorship graph) and legislative focus groups (senators clustered by which policy areas
they legislate on). Functions are reused by ``load_analysis.py`` for Neptune. See the
comment block below for the graph additions and usage.
"""
## @package senator_graph.topic_communities
#  Topic-based communities on top of the Semester 2 graph.
#
#  The overall co-sponsorship graph splits mostly along party lines (3 blocs).
#  This script adds two topic-aware views:
#
#  A. Issue coalitions - for each policy area, build a co-sponsorship graph from
#     only that area's bills and run Louvain. Shows who works together on WHICH
#     issue, and which issues produce cross-party coalitions.
#
#  B. Legislative focus groups - describe each senator by what they legislate on
#     (share of their bills per policy area, relative to the Senate average) and
#     group senators with similar issue profiles, regardless of who they work with.
#
#  Neo4j additions (run after build_graph_v2.py; safe to re-run):
#    (:IssueCoalition {coalitionId, policyArea, size, parties, crossParty, members})
#    (:Senator)-[:IN_COALITION]->(:IssueCoalition)-[:ABOUT]->(:PolicyArea)
#    (:FocusGroup {focusId, name, topAreas, size, parties})
#    (:Senator)-[:IN_FOCUS_GROUP]->(:FocusGroup)
#    PolicyArea gets: bills, coalitions, crossPartyCoalitions, crossPartyShare
#    Senator gets: topAreas (top 3 policy areas by relative emphasis)
#
#  Usage:
#    python topic_communities.py --input bills_cache.json --dry-run
#    python topic_communities.py --input bills_cache.json

import os
import json
import math
import argparse
from collections import Counter, defaultdict
from itertools import combinations

import numpy as np
import networkx as nx
from networkx.algorithms import community as nxc
from sklearn.metrics.pairwise import cosine_similarity

MIN_AREA_BILLS = 40     # policy areas with fewer bills are too sparse for coalitions
MIN_SENATOR_AREA = 3    # senator must touch >= 3 bills in an area to be in its graph
TOP_K_AREA = 8          # strongest ties kept per senator in each area graph
MIN_SENATOR_BILLS = 50  # activity cutoff for focus groups (same as build_graph_v2)
TOP_K_FOCUS = 8         # nearest neighbours in the issue-profile similarity graph
SPONSOR_WEIGHT = 3      # sponsoring a bill counts 3x co-sponsoring in issue profiles
SEED = 42


def participants(bill: dict) -> dict:
    """Return the sponsor and co-sponsors of a bill keyed by bioguide id.

    Args:
        bill: Bill record with ``Sponsor`` and ``Cosponsors`` fields.

    Returns:
        Dict mapping bioguide id to the member dict.
    """
    out = {}
    for p in [bill.get("Sponsor") or {}] + list(bill.get("Cosponsors") or []):
        if p.get("bioguideId"):
            out.setdefault(p["bioguideId"], p)
    return out


def caucus(party: str) -> str:
    """Map a party code to its caucus: independents (I, ID) count as Democrats."""
    return "D" if party in ("D", "I", "ID") else party


def top_k(G: nx.Graph, k: int) -> nx.Graph:
    """Keep each node's k strongest ties.

    Args:
        G: Weighted graph.
        k: Ties kept per node.

    Returns:
        A new graph with all nodes and only the kept edges.
    """
    H = nx.Graph()
    H.add_nodes_from(G.nodes(data=True))
    for u in G:
        for v, d in sorted(G[u].items(), key=lambda x: -x[1]["weight"])[:k]:
            H.add_edge(u, v, **d)
    return H


# ---------------------------------------------------------------------------
# A. Issue coalitions
# ---------------------------------------------------------------------------

def issue_coalitions(bills: list, meta: dict) -> tuple:
    """Find issue coalitions: Louvain communities within each policy area's bills.

    Args:
        bills: Bill records with a ``Subject`` (policy area).
        meta: bioguide id -> member info (name, party, state).

    Returns:
        Tuple of (coalitions, area_stats): the list of coalitions with members, size, party mix
        and cross-party flag, and per-area counts and cross-party share.
    """
    areas = Counter(b.get("Subject") for b in bills if b.get("Subject"))
    coalitions, area_stats = [], {}
    for area, n in areas.most_common():
        if n < MIN_AREA_BILLS:
            continue
        bs = [b for b in bills if b.get("Subject") == area]
        mb, shared = defaultdict(set), Counter()
        for b in bs:
            ids = sorted(participants(b))
            for g in ids:
                mb[g].add(b["billId"])
            for a, c in combinations(ids, 2):
                shared[(a, c)] += 1
        G = nx.Graph()
        for (a, c), k in shared.items():
            if len(mb[a]) >= MIN_SENATOR_AREA and len(mb[c]) >= MIN_SENATOR_AREA:
                G.add_edge(a, c, weight=k / math.sqrt(len(mb[a]) * len(mb[c])))
        if G.number_of_nodes() < 10:
            continue
        H = top_k(G, TOP_K_AREA)
        comms = sorted(nxc.louvain_communities(H, weight="weight", seed=SEED), key=len, reverse=True)

        w_all = sum(d["weight"] for *_, d in H.edges(data=True))
        w_cross = sum(d["weight"] for a, b, d in H.edges(data=True)
                      if caucus(meta[a]["party"]) != caucus(meta[b]["party"]))
        n_cross = 0
        for i, c in enumerate(comms):
            mix = Counter(caucus(meta[g]["party"]) for g in c)
            cross = len(mix) > 1 and min(mix.values()) >= 2  # 2+ members from each side
            n_cross += cross
            top = sorted(c, key=lambda g: -H.degree(g, weight="weight"))
            coalitions.append({
                "coalitionId": f"{area}::{i}", "policyArea": area, "size": len(c),
                "parties": dict(Counter(meta[g]["party"] for g in c)), "crossParty": cross,
                "members": sorted(c), "leaders": [meta[g]["name"] for g in top[:3]]})
        area_stats[area] = {
            "bills": n, "senators": H.number_of_nodes(), "coalitions": len(comms),
            "crossPartyCoalitions": n_cross,
            "crossPartyShare": w_cross / w_all if w_all else 0.0,
            "modularity": nxc.modularity(H, comms, weight="weight")}
    return coalitions, area_stats


# ---------------------------------------------------------------------------
# B. Legislative focus groups
# ---------------------------------------------------------------------------

def focus_groups(bills: list, meta: dict) -> tuple:
    """Cluster senators by their legislative focus (share of bills per policy area).

    Args:
        bills: Bill records with a ``Subject`` (policy area).
        meta: bioguide id -> member info.

    Returns:
        Tuple of (groups, senator_top, modularity): the focus groups, each senator's top
        policy areas, and the modularity of the grouping.
    """
    areas = [a for a, _ in Counter(b.get("Subject") for b in bills if b.get("Subject")).most_common()]
    prof, total = defaultdict(Counter), Counter()
    for b in bills:
        if not b.get("Subject"):
            continue
        sp = (b.get("Sponsor") or {}).get("bioguideId")
        for g in participants(b):
            prof[g][b["Subject"]] += SPONSOR_WEIGHT if g == sp else 1
            total[g] += 1
    sen = sorted(g for g in prof if total[g] >= MIN_SENATOR_BILLS)
    X = np.array([[prof[g][a] for a in areas] for g in sen], float)
    X = X / X.sum(1, keepdims=True)
    lift = X / X.mean(0)                      # emphasis relative to the Senate average
    S = cosine_similarity(np.log1p(lift))

    G = nx.Graph()
    G.add_nodes_from(range(len(sen)))
    for i in range(len(sen)):
        for j in np.argsort(-S[i])[1:TOP_K_FOCUS + 1]:
            G.add_edge(i, int(j), weight=float(max(S[i, j], 1e-6)))
    comms = sorted(nxc.louvain_communities(G, weight="weight", seed=SEED), key=len, reverse=True)

    senator_top = {g: [areas[k] for k in np.argsort(-lift[i])[:3]] for i, g in enumerate(sen)}
    groups, used = [], set()
    for i, c in enumerate(comms):
        idx = list(c)
        order = [areas[k] for k in np.argsort(-lift[idx].mean(0))]
        top = [a for a in order if a not in used][:3] or order[:3]
        used.update(top[:1])
        groups.append({"focusId": i, "name": " / ".join(top), "topAreas": top, "size": len(idx),
                       "parties": dict(Counter(meta[sen[j]]["party"] for j in idx)),
                       "members": sorted(sen[j] for j in idx)})
    return groups, senator_top, nxc.modularity(G, comms, weight="weight")


# ---------------------------------------------------------------------------
# Neo4j
# ---------------------------------------------------------------------------

def load(coalitions, area_stats, groups, senator_top) -> None:
    """Write issue coalitions and focus groups to Neo4j (replacing earlier ones).

    Args:
        coalitions: Output of ``issue_coalitions``.
        area_stats: Per-area statistics from ``issue_coalitions``.
        groups: Focus groups from ``focus_groups``.
        senator_top: Each senator's top policy areas.
    """
    from dotenv import load_dotenv
    from neo4j import GraphDatabase
    load_dotenv()
    uri, pwd = os.getenv("NEO4J_URI"), os.getenv("NEO4J_PASSWORD")
    user = os.getenv("NEO4J_USERNAME") or os.getenv("NEO4J_USER") or "neo4j"
    if not uri or not pwd:
        raise SystemExit("Set NEO4J_URI and NEO4J_PASSWORD in .env")
    driver = GraphDatabase.driver(uri, auth=(user, pwd))
    with driver.session(database=os.getenv("NEO4J_DATABASE")) as s:
        s.run("MATCH (n) WHERE n:IssueCoalition OR n:FocusGroup DETACH DELETE n").consume()
        for q in ["CREATE CONSTRAINT coalition_id IF NOT EXISTS FOR (n:IssueCoalition) REQUIRE n.coalitionId IS UNIQUE",
                  "CREATE CONSTRAINT focus_id IF NOT EXISTS FOR (n:FocusGroup) REQUIRE n.focusId IS UNIQUE"]:
            s.run(q).consume()

        s.run("""UNWIND $rows AS r
                 MATCH (p:PolicyArea {name: r.area})
                 SET p.bills = r.bills, p.coalitions = r.coalitions,
                     p.crossPartyCoalitions = r.crossPartyCoalitions,
                     p.crossPartyShare = r.crossPartyShare""",
              rows=[{"area": a, **v} for a, v in area_stats.items()]).consume()

        s.run("""UNWIND $rows AS r
                 CREATE (c:IssueCoalition {coalitionId: r.coalitionId, policyArea: r.policyArea,
                         size: r.size, parties: r.parties, crossParty: r.crossParty,
                         leaders: r.leaders})
                 WITH c, r
                 MATCH (p:PolicyArea {name: r.policyArea})
                 MERGE (c)-[:ABOUT]->(p)
                 WITH c, r
                 UNWIND r.members AS m
                 MATCH (s:Senator {bioguideId: m})
                 MERGE (s)-[:IN_COALITION]->(c)""",
              rows=[{**c, "parties": json.dumps(c["parties"])} for c in coalitions]).consume()

        s.run("""UNWIND $rows AS r
                 CREATE (f:FocusGroup {focusId: r.focusId, name: r.name, topAreas: r.topAreas,
                         size: r.size, parties: r.parties})
                 WITH f, r
                 UNWIND r.members AS m
                 MATCH (s:Senator {bioguideId: m})
                 MERGE (s)-[:IN_FOCUS_GROUP]->(f)""",
              rows=[{**g, "parties": json.dumps(g["parties"])} for g in groups]).consume()

        s.run("""UNWIND $rows AS r
                 MATCH (s:Senator {bioguideId: r.id}) SET s.topAreas = r.top""",
              rows=[{"id": g, "top": t} for g, t in senator_top.items()]).consume()

        for r in s.run("MATCH (n) WHERE n:IssueCoalition OR n:FocusGroup "
                       "RETURN labels(n)[0] AS l, count(*) AS c"):
            print(f"  {r['l']}: {r['c']}")
        for r in s.run("MATCH ()-[r:IN_COALITION|IN_FOCUS_GROUP|ABOUT]->() "
                       "RETURN type(r) AS t, count(*) AS c"):
            print(f"  {r['t']}: {r['c']}")
    driver.close()


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

def main() -> None:
    """Command-line entry point: compute coalitions and focus groups, optionally load into Neo4j."""
    ap = argparse.ArgumentParser(description="Topic-based communities for the Senate graph.")
    ap.add_argument("--input", default="bills_cache.json")
    ap.add_argument("--congress", type=int, default=119)
    ap.add_argument("--out", default="topic_results.json")
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()

    with open(args.input, encoding="utf-8") as f:
        bills = [b for b in json.load(f) if int(b.get("Congress") or 0) == args.congress]
    meta = {}
    for b in bills:
        for g, p in participants(b).items():
            meta.setdefault(g, p)

    coalitions, area_stats = issue_coalitions(bills, meta)
    groups, senator_top, q_focus = focus_groups(bills, meta)

    print(f"A. ISSUE COALITIONS: {len(coalitions)} coalitions across {len(area_stats)} policy areas")
    print(f"   {'Policy area':40s} {'bills':>5} {'coal.':>5} {'cross':>5} {'x-party ties':>12}")
    for a, v in sorted(area_stats.items(), key=lambda x: -x[1]["crossPartyShare"]):
        print(f"   {a[:40]:40s} {v['bills']:5d} {v['coalitions']:5d} "
              f"{v['crossPartyCoalitions']:5d} {100 * v['crossPartyShare']:11.1f}%")
    print(f"\nB. FOCUS GROUPS: {len(groups)} groups (modularity {q_focus:.3f})")
    for g in groups:
        names = [meta[m]["name"] for m in g["members"]][:5]
        print(f"   [{g['focusId']}] {g['name'][:70]:70s} size={g['size']:2d} {g['parties']}")
        print(f"       e.g. {', '.join(names)}")

    with open(args.out, "w", encoding="utf-8") as f:
        json.dump({"area_stats": area_stats, "focus_modularity": q_focus,
                   "focus_groups": [{**g, "members": [meta[m]["name"] for m in g["members"]]} for g in groups],
                   "coalitions": [{**c, "members": [meta[m]["name"] for m in c["members"]]} for c in coalitions]},
                  f, indent=2)
    print(f"\nSaved {args.out}")

    if not args.dry_run:
        print("\nLoading into Neo4j...")
        load(coalitions, area_stats, groups, senator_top)
        print("Done.")


if __name__ == "__main__":
    main()
