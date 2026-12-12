"""Topic-aware communities on top of the Semester 2 Senate graph.

Adds two views to the party-line blocs: issue coalitions (Louvain on each policy area's own
co-sponsorship graph) and legislative focus groups (senators clustered by which policy areas
they legislate on). Functions are reused by ``load_analysis.py`` for Neptune. See the
comment block below for the graph additions.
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
#  Graph additions (written to Neptune by load_analysis.py):
#    (:IssueCoalition {coalitionId, policyArea, size, parties, crossParty, members})
#    (:Senator)-[:IN_COALITION]->(:IssueCoalition)-[:ABOUT]->(:PolicyArea)
#    (:FocusGroup {focusId, name, topAreas, size, parties})
#    (:Senator)-[:IN_FOCUS_GROUP]->(:FocusGroup)
#    PolicyArea gets: bills, coalitions, crossPartyCoalitions, crossPartyShare
#    Senator gets: topAreas (top 3 policy areas by relative emphasis)

import math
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
