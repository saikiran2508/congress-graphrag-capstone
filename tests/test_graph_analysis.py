"""Graph analysis tests: co-sponsorship weights, backbone and topic communities on a toy corpus."""
import math

import build_graph_v2 as bg
import topic_communities as tc


def bill(bid, sponsor, cosponsors, subject="Health"):
    """A minimal bill record in the DynamoDB format."""
    def m(g, party):
        return {"bioguideId": g, "name": g, "party": party, "state": "XX"}
    return {"billId": bid, "Subject": subject, "Sponsor": m(*sponsor), "Cosponsors": [m(*c) for c in cosponsors]}


BILLS = [
    bill("b1", ("A", "D"), [("B", "D"), ("C", "R")]),
    bill("b2", ("A", "D"), [("B", "D")]),
    bill("b3", ("C", "R"), [("D", "R")], subject="Taxation"),
    bill("b4", ("B", "D"), [("B", "D")]),          # duplicate sponsor/co-sponsor counted once
]


def test_participants_deduplicates_sponsor_first():
    ids = [p["bioguideId"] for p in bg.participants(BILLS[3])]
    assert ids == ["B"]
    assert list(tc.participants(BILLS[0])) == ["A", "B", "C"]


def test_edge_weight_is_cosine_similarity():
    G = bg.build_full_graph(BILLS)
    # A took part in b1, b2; B in b1, b2, b4; they share 2 bills -> 2 / sqrt(2 * 3)
    assert G["A"]["B"]["shared"] == 2
    assert math.isclose(G["A"]["B"]["weight"], 2 / math.sqrt(2 * 3), rel_tol=1e-6)
    assert not G.has_edge("A", "D")


def test_top_k_backbone_keeps_strongest_ties():
    G = bg.build_full_graph(BILLS)
    H = bg.top_k_backbone(G, 1)
    assert set(H.nodes) == set(G.nodes)                 # nobody is dropped
    assert H.has_edge("A", "B")                         # A's strongest tie
    assert H.number_of_edges() < G.number_of_edges()


def test_caucus_and_labels():
    assert bg.caucus("I") == "D" and bg.caucus("R") == "R" and tc.caucus("ID") == "D"
    labels = bg.to_labels([{"x"}, {"a", "b", "c"}])
    assert labels["a"] == 0 and labels["x"] == 1        # largest community gets 0


def test_community_names():
    G = bg.build_full_graph(BILLS)
    used = __import__("collections").Counter()
    assert bg.community_name(G, ["A", "B"], used) == "Democratic bloc"
    assert bg.community_name(G, ["A", "B", "C"], used) == "Democratic-led bipartisan bloc"
    assert bg.community_name(G, ["B", "A"], used) == "Democratic bloc 2"
