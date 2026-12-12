"""Build the Senate co-sponsorship graph and detect its communities (the Demo 1 analysis).

Edge weight between two senators is the cosine (Salton) similarity of the bills they took
part in. Each senator keeps their TOP_K strongest ties (the backbone), and Louvain finds the
voting blocs on that backbone. ``load_analysis.py`` imports ``analyse`` and writes its results
to Neptune. See the comment block below for the design notes.
"""
## @package senator_graph.build_graph_v2
#  Semester 2 co-sponsorship graph: builds it from the expanded Senate corpus,
#  detects communities. load_analysis.py writes the results to Neptune.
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

import math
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
