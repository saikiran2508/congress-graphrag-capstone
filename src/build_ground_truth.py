"""Build the Demo 2 benchmark: 30 questions (+3 controls) and their ground truth.

Writes two files:
  benchmark.json     - the questions only (what both systems are asked)
  ground_truth.json  - the answer key, computed straight from Neptune

Independence: these queries are written separately from graphrag.py and, where
possible, take a different path through the graph (e.g. shared bills are counted
from the bills themselves, not read from the CO_SPONSORS_WITH 'shared' property,
and topics come from the IN_POLICY_AREA link, not the bill's policyArea field).
So the answer key does not just repeat what GraphRAG retrieves.

Tiers (as promised in Demo 1):
  single    - one lookup (a count, a status, a sponsor)
  multi     - senator -> bill -> topic -> senator
  community - blocs, issue coalitions, focus groups, bipartisanship
  control   - questions the graph cannot answer (expected: say "not in the data")

Each answer records `expected`: the names / numbers a correct answer must contain.
For "top partner" lists, any senator tied with the last place is also accepted.

Usage (in the aws-neptune-congress-graph notebook, next to neptune_client.py and graphrag.py):
    %run build_ground_truth.py
"""
import json

from neptune_client import run

TOP_N = 5


def q(cypher, **params):
    """Run an openCypher query on Neptune and return its result rows.

    Args:
        cypher: openCypher query text.
        **params: Query parameters.
    """
    return run(cypher, params)["results"]


def senator(last):
    """Resolve a last name to exactly one senator (fails loudly if ambiguous)."""
    rows = q("MATCH (s:Senator) WHERE s.name CONTAINS $n "
             "RETURN s.bioguideId AS id, s.name AS name, s.party AS party", n=last)
    if len(rows) != 1:
        raise RuntimeError(f"'{last}' matched {len(rows)} senators: {[r['name'] for r in rows]}")
    return rows[0]


def top_with_ties(rows, key="n", n=TOP_N):
    """Top n rows plus any rows tied with the n-th (rows already sorted by key desc)."""
    if len(rows) <= n:
        return rows
    cutoff = rows[n - 1][key]
    return [r for r in rows if r[key] >= cutoff]


# ---------------------------------------------------------------------------
# Answer builders
# ---------------------------------------------------------------------------

def count_role(last, role):
    """Count the bills a senator sponsored or co-sponsored.

    Args:
        last: Senator's last name.
        role: Relationship type, ``SPONSORED`` or ``COSPONSORED``.

    Returns:
        Answer-key entry: ``answer_text`` (readable answer), ``expected`` (items a correct
        answer must contain), optional ``accept`` (other items that also count as correct)
        and ``data`` (raw query result).
    """
    s = senator(last)
    n = q(f"MATCH (s:Senator {{bioguideId: $id}})-[:{role}]->(b:Bill) RETURN count(b) AS n", id=s["id"])[0]["n"]
    return {"answer_text": f"{s['name']}: {n}", "expected": [str(n)], "data": {"senator": s["name"], "count": n}}


def bill_status(bill_id):
    """Look up a bill's status and latest action.

    Args:
        bill_id: Bill id in graph format, e.g. ``"119-S-1234"``.

    Returns:
        Answer-key entry: ``answer_text`` (readable answer), ``expected`` (items a correct
        answer must contain), optional ``accept`` (other items that also count as correct)
        and ``data`` (raw query result).
    """
    b = q("MATCH (b:Bill {billId: $id}) RETURN b.status AS status, b.latestAction AS action", id=bill_id)[0]
    return {"answer_text": f"{bill_id}: {b['status']} ({b['action']})", "expected": [b["status"]], "data": b}


def bill_sponsor(bill_id):
    """Look up who sponsored a bill.

    Args:
        bill_id: Bill id in graph format.

    Returns:
        Answer-key entry: ``answer_text`` (readable answer), ``expected`` (items a correct
        answer must contain), optional ``accept`` (other items that also count as correct)
        and ``data`` (raw query result).
    """
    r = q("MATCH (s:Senator)-[:SPONSORED]->(b:Bill {billId: $id}) "
          "RETURN s.name AS sponsor, b.title AS title", id=bill_id)[0]
    return {"answer_text": f"{r['sponsor']}: {r['title']}", "expected": [r["sponsor"]], "data": r}


def bill_cosponsors(bill_id):
    """Count a bill's co-sponsors.

    Args:
        bill_id: Bill id in graph format.

    Returns:
        Answer-key entry: ``answer_text`` (readable answer), ``expected`` (items a correct
        answer must contain), optional ``accept`` (other items that also count as correct)
        and ``data`` (raw query result).
    """
    n = q("MATCH (c:Senator)-[:COSPONSORED]->(b:Bill {billId: $id}) RETURN count(c) AS n", id=bill_id)[0]["n"]
    return {"answer_text": f"{bill_id}: {n} co-sponsors", "expected": [str(n)], "data": {"count": n}}


def area_counts(area):
    """Count the measures in a policy area and how many became law.

    Args:
        area: Policy-area name.

    Returns:
        Answer-key entry: ``answer_text`` (readable answer), ``expected`` (items a correct
        answer must contain), optional ``accept`` (other items that also count as correct)
        and ``data`` (raw query result).
    """
    r = q("MATCH (b:Bill)-[:IN_POLICY_AREA]->(:PolicyArea {name: $a}) "
          "RETURN count(b) AS n, sum(CASE WHEN b.becameLaw = true THEN 1 ELSE 0 END) AS laws", a=area)[0]
    return {"answer_text": f"{area}: {r['n']} measures, {r['laws']} became law",
            "expected": [str(r["n"]), str(r["laws"])], "data": r}


def area_top_sponsors(area):
    """Rank senators by bills sponsored in a policy area (ties included).

    Args:
        area: Policy-area name.

    Returns:
        Answer-key entry: ``answer_text`` (readable answer), ``expected`` (items a correct
        answer must contain), optional ``accept`` (other items that also count as correct)
        and ``data`` (raw query result).
    """
    rows = q("MATCH (s:Senator)-[:SPONSORED]->(b:Bill)-[:IN_POLICY_AREA]->(:PolicyArea {name: $a}) "
             "RETURN s.name AS name, s.party AS party, count(b) AS n ORDER BY n DESC, name LIMIT 15", a=area)
    rows = top_with_ties(rows)
    return {"answer_text": "; ".join(f"{r['name']} ({r['party']}) {r['n']}" for r in rows),
            "expected": [r["name"] for r in rows[:TOP_N]], "accept": [r["name"] for r in rows], "data": rows}


def pair_shared(last_a, last_b):
    """Count the bills two senators both sponsored or co-sponsored, computed from the bills.

    Args:
        last_a: First senator's last name.
        last_b: Second senator's last name.

    Returns:
        Answer-key entry: ``answer_text`` (readable answer), ``expected`` (items a correct
        answer must contain), optional ``accept`` (other items that also count as correct)
        and ``data`` (raw query result).
    """
    a, b = senator(last_a), senator(last_b)
    n = q("""MATCH (a:Senator {bioguideId: $a})-[:SPONSORED|COSPONSORED]->(x:Bill)
                   <-[:SPONSORED|COSPONSORED]-(b:Senator {bioguideId: $b})
             RETURN count(DISTINCT x) AS n""", a=a["id"], b=b["id"])[0]["n"]
    return {"answer_text": f"{a['name']} & {b['name']}: {n} shared measures", "expected": [str(n)],
            "data": {"count": n}}


def top_partners(last):
    """Rank a senator's strongest co-sponsorship partners by edge weight (ties included).

    Args:
        last: Senator's last name.

    Returns:
        Answer-key entry: ``answer_text`` (readable answer), ``expected`` (items a correct
        answer must contain), optional ``accept`` (other items that also count as correct)
        and ``data`` (raw query result).
    """
    s = senator(last)
    rows = q("""MATCH (s:Senator {bioguideId: $id})-[e:CO_SPONSORS_WITH]-(o:Senator)
                RETURN o.name AS name, o.party AS party, e.weight AS weight
                ORDER BY weight DESC LIMIT 15""", id=s["id"])
    rows = top_with_ties(rows, key="weight")
    return {"answer_text": "; ".join(f"{r['name']} ({r['party']}) {r['weight']:.3f}" for r in rows),
            "expected": [r["name"] for r in rows[:TOP_N]], "accept": [r["name"] for r in rows], "data": rows}


def area_partners(last, area, party=None, cross=False):
    """Senators sharing the most measures with `last` in `area` (bills linked via IN_POLICY_AREA)."""
    s = senator(last)
    rows = q("""MATCH (s:Senator {bioguideId: $id})-[:SPONSORED|COSPONSORED]->(b:Bill)
                      -[:IN_POLICY_AREA]->(:PolicyArea {name: $a})
                MATCH (o:Senator)-[:SPONSORED|COSPONSORED]->(b)
                WHERE o.bioguideId <> $id
                RETURN o.name AS name, o.party AS party, count(DISTINCT b) AS n
                ORDER BY n DESC, name""", id=s["id"], a=area)
    if party:
        rows = [r for r in rows if r["party"] == party]
    if cross:
        rows = [r for r in rows if (r["party"] == "R") != (s["party"] == "R")]
    rows = top_with_ties(rows)
    return {"answer_text": "; ".join(f"{r['name']} ({r['party']}) {r['n']}" for r in rows),
            "expected": [r["name"] for r in rows[:TOP_N]], "accept": [r["name"] for r in rows], "data": rows}


def pair_bills(last_a, last_b):
    """List the bills two senators share; any of them counts as a correct example.

    Args:
        last_a: First senator's last name.
        last_b: Second senator's last name.

    Returns:
        Answer-key entry: ``answer_text`` (readable answer), ``expected`` (items a correct
        answer must contain), optional ``accept`` (other items that also count as correct)
        and ``data`` (raw query result).
    """
    a, b = senator(last_a), senator(last_b)
    rows = q("""MATCH (a:Senator {bioguideId: $a})-[:SPONSORED|COSPONSORED]->(x:Bill)
                      <-[:SPONSORED|COSPONSORED]-(b:Senator {bioguideId: $b})
                RETURN DISTINCT x.billId AS billId, x.title AS title""", a=a["id"], b=b["id"])
    # Any real shared bill counts as correct; a bill not in this set is a hallucination
    return {"answer_text": f"{len(rows)} shared measures, e.g. " +
                           "; ".join(f"{r['billId']} {r['title']}"[:80] for r in rows[:5]),
            "expected": [], "accept": [r["billId"] for r in rows] + [r["title"] for r in rows],
            "data": {"count": len(rows)}}


def senator_bloc(last):
    """Find a senator's bloc (community) and its most central members.

    Args:
        last: Senator's last name.

    Returns:
        Answer-key entry: ``answer_text`` (readable answer), ``expected`` (items a correct
        answer must contain), optional ``accept`` (other items that also count as correct)
        and ``data`` (raw query result).
    """
    s = senator(last)
    r = q("MATCH (s:Senator {bioguideId: $id})-[:MEMBER_OF]->(c:Community) "
          "RETURN c.name AS bloc, c.mostCentral AS central", id=s["id"])[0]
    central = [x.strip() for x in (r["central"] or "").split(";") if x.strip()][:3]
    return {"answer_text": f"{s['name']}: {r['bloc']}; most central: {', '.join(central)}",
            "expected": [r["bloc"]] + central, "data": r}


def all_blocs():
    """List every bloc with its size and party mix.

    Returns:
        Answer-key entry: ``answer_text`` (readable answer), ``expected`` (items a correct
        answer must contain), optional ``accept`` (other items that also count as correct)
        and ``data`` (raw query result).
    """
    rows = q("MATCH (c:Community) RETURN c.name AS name, c.size AS size, c.parties AS parties "
             "ORDER BY size DESC")
    return {"answer_text": "; ".join(f"{r['name']} ({r['size']}, {r['parties']})" for r in rows),
            "expected": [r["name"] for r in rows] + [str(r["size"]) for r in rows], "data": rows}


def bloc_members(bloc, party):
    """List the members of one party inside a bloc.

    Args:
        bloc: Community name.
        party: Party code, e.g. ``"R"``.

    Returns:
        Answer-key entry: ``answer_text`` (readable answer), ``expected`` (items a correct
        answer must contain), optional ``accept`` (other items that also count as correct)
        and ``data`` (raw query result).
    """
    rows = q("MATCH (s:Senator {party: $p})-[:MEMBER_OF]->(:Community {name: $c}) "
             "RETURN s.name AS name ORDER BY name", p=party, c=bloc)
    names = [r["name"] for r in rows]
    return {"answer_text": ", ".join(names), "expected": names, "data": names}


def coalition(last, area):
    """Describe the issue coalition a senator belongs to in a policy area.

    Args:
        last: Senator's last name.
        area: Policy-area name.

    Returns:
        Answer-key entry: ``answer_text`` (readable answer), ``expected`` (items a correct
        answer must contain), optional ``accept`` (other items that also count as correct)
        and ``data`` (raw query result).
    """
    s = senator(last)
    r = q("""MATCH (s:Senator {bioguideId: $id})-[:IN_COALITION]->(c:IssueCoalition {policyArea: $a})
             RETURN c.coalitionId AS id, c.size AS size, c.parties AS parties, c.leaders AS leaders""",
          id=s["id"], a=area)[0]
    leaders = [x.strip() for x in (r["leaders"] or "").split(";") if x.strip()]
    return {"answer_text": f"{area} coalition of {r['size']} ({r['parties']}); leaders: {', '.join(leaders)}",
            "expected": [str(r["size"])] + leaders, "data": r}


def coalition_members(last, area, party):
    """List one party's members of a senator's issue coalition in a policy area.

    Args:
        last: Senator's last name.
        area: Policy-area name.
        party: Party code.

    Returns:
        Answer-key entry: ``answer_text`` (readable answer), ``expected`` (items a correct
        answer must contain), optional ``accept`` (other items that also count as correct)
        and ``data`` (raw query result).
    """
    s = senator(last)
    rows = q("""MATCH (s:Senator {bioguideId: $id})-[:IN_COALITION]->(c:IssueCoalition {policyArea: $a})
                MATCH (m:Senator {party: $p})-[:IN_COALITION]->(c)
                RETURN m.name AS name ORDER BY name""", id=s["id"], a=area, p=party)
    names = [r["name"] for r in rows]
    return {"answer_text": ", ".join(names), "expected": names, "data": names}


def bipartisan_areas():
    """Return the five policy areas with the highest cross-party share.

    Returns:
        Answer-key entry: ``answer_text`` (readable answer), ``expected`` (items a correct
        answer must contain), optional ``accept`` (other items that also count as correct)
        and ``data`` (raw query result).
    """
    rows = q("MATCH (p:PolicyArea) WHERE p.crossPartyShare IS NOT NULL "
             "RETURN p.name AS name, p.crossPartyShare AS share ORDER BY share DESC LIMIT 5")
    return {"answer_text": "; ".join(f"{r['name']} {100 * r['share']:.1f}%" for r in rows),
            "expected": [r["name"] for r in rows], "data": rows}


def cross_party_senators(n=6):
    """Share of each clustered senator's tie weight that crosses party lines (computed in Python)."""
    edges = q("""MATCH (a:Senator)-[e:CO_SPONSORS_WITH]->(b:Senator)
                 RETURN a.name AS a, a.party AS pa, a.communityId AS ca,
                        b.name AS b, b.party AS pb, b.communityId AS cb, e.weight AS w""")
    total, cross = {}, {}
    for e in edges:
        x = (e["pa"] == "R") != (e["pb"] == "R")
        for name, cid in ((e["a"], e["ca"]), (e["b"], e["cb"])):
            if cid is None:
                continue
            total[name] = total.get(name, 0) + e["w"]
            cross[name] = cross.get(name, 0) + (e["w"] if x else 0)
    ranked = sorted(total, key=lambda k: -cross[k] / total[k])[:n]
    return {"answer_text": "; ".join(f"{k} {100 * cross[k] / total[k]:.1f}%" for k in ranked),
            "expected": ranked, "data": [{"name": k, "share": cross[k] / total[k]} for k in ranked]}


def area_coalitions(area):
    """List the issue coalitions in a policy area, largest first.

    Args:
        area: Policy-area name.

    Returns:
        Answer-key entry: ``answer_text`` (readable answer), ``expected`` (items a correct
        answer must contain), optional ``accept`` (other items that also count as correct)
        and ``data`` (raw query result).
    """
    rows = q("MATCH (c:IssueCoalition {policyArea: $a}) "
             "RETURN c.size AS size, c.parties AS parties, c.leaders AS leaders ORDER BY size DESC", a=area)
    return {"answer_text": "; ".join(f"{r['size']} senators {r['parties']}" for r in rows),
            "expected": [str(r["size"]) for r in rows], "data": rows}


def focus_group(last):
    """Find a senator's legislative focus group.

    Args:
        last: Senator's last name.

    Returns:
        Answer-key entry: ``answer_text`` (readable answer), ``expected`` (items a correct
        answer must contain), optional ``accept`` (other items that also count as correct)
        and ``data`` (raw query result).
    """
    s = senator(last)
    r = q("MATCH (s:Senator {bioguideId: $id})-[:IN_FOCUS_GROUP]->(f:FocusGroup) RETURN f.name AS name",
          id=s["id"])[0]
    return {"answer_text": f"{s['name']}: {r['name']}", "expected": [r["name"]], "data": r}


def central_senators(n=6):
    """Return the n most central senators by eigenvector centrality.

    Args:
        n: Number of senators to return.

    Returns:
        Answer-key entry: ``answer_text`` (readable answer), ``expected`` (items a correct
        answer must contain), optional ``accept`` (other items that also count as correct)
        and ``data`` (raw query result).
    """
    rows = q("MATCH (s:Senator) WHERE s.eigenvector IS NOT NULL "
             f"RETURN s.name AS name, s.eigenvector AS e ORDER BY e DESC LIMIT {n}")
    return {"answer_text": "; ".join(f"{r['name']} {r['e']:.3f}" for r in rows),
            "expected": [r["name"] for r in rows], "data": rows}


def not_in_graph(reason):
    """Answer-key entry for a control question the graph cannot answer.

    Args:
        reason: Why the graph does not hold the answer (e.g. it does not track votes).

    Returns:
        Entry with ``not_in_graph=True`` and no expected items.
    """
    return {"answer_text": f"NOT IN GRAPH: {reason}", "expected": [], "data": None, "not_in_graph": True}


# ---------------------------------------------------------------------------
# The benchmark
# ---------------------------------------------------------------------------

BENCHMARK = [
    # Tier 1: single-hop
    ("S1", "single", "How many Senate measures did Susan Collins sponsor in the 119th Congress?",
     lambda: count_role("Collins", "SPONSORED")),
    ("S2", "single", "How many measures has Amy Klobuchar co-sponsored?",
     lambda: count_role("Klobuchar", "COSPONSORED")),
    ("S3", "single", "What is the status of S.Res. 229?", lambda: bill_status("119-SRES-229")),
    ("S4", "single", "Who sponsored S. 1021, and what is it about?", lambda: bill_sponsor("119-S-1021")),
    ("S5", "single", "How many co-sponsors does S. 3267 have?", lambda: bill_cosponsors("119-S-3267")),
    ("S6", "single", "Did S.Res. 501 pass the Senate?", lambda: bill_status("119-SRES-501")),
    ("S7", "single", "How many agriculture measures were introduced in the Senate, and how many became law?",
     lambda: area_counts("Agriculture and Food")),
    ("S8", "single", "Who are the top sponsors of immigration measures?",
     lambda: area_top_sponsors("Immigration")),
    ("S9", "single", "How many measures have Susan Collins and Lisa Murkowski co-sponsored together?",
     lambda: pair_shared("Collins", "Murkowski")),
    ("S10", "single", "Who are Amy Klobuchar's strongest co-sponsorship partners overall?",
     lambda: top_partners("Klobuchar")),

    # Tier 2: multi-hop
    ("M1", "multi", "Who are Amy Klobuchar's top Republican partners on agriculture?",
     lambda: area_partners("Klobuchar", "Agriculture and Food", party="R")),
    ("M2", "multi", "Who works most with Susan Collins on health measures?",
     lambda: area_partners("Collins", "Health")),
    ("M3", "multi", "Which Republicans work most with Jeanne Shaheen on national security?",
     lambda: area_partners("Shaheen", "Armed Forces and National Security", party="R")),
    ("M4", "multi", "Who does John Cornyn work with most on immigration?",
     lambda: area_partners("Cornyn", "Immigration")),
    ("M5", "multi", "Who are Lisa Murkowski's top Democratic partners on Native American issues?",
     lambda: area_partners("Murkowski", "Native Americans", party="D")),
    ("M6", "multi", "Who does Joni Ernst work with most on agriculture?",
     lambda: area_partners("Ernst", "Agriculture and Food")),
    ("M7", "multi", "Who does Tim Kaine co-sponsor education measures with most often?",
     lambda: area_partners("Kaine", "Education")),
    ("M8", "multi", "Who are Chuck Grassley's top cross-party partners on taxes?",
     lambda: area_partners("Grassley", "Taxation", cross=True)),
    ("M9", "multi", "What are some measures that Susan Collins and Jeanne Shaheen both worked on?",
     lambda: pair_bills("Collins", "Shaheen")),
    ("M10", "multi", "Who does Cory Booker work with most on crime and law enforcement?",
     lambda: area_partners("Booker", "Crime and Law Enforcement")),

    # Tier 3: community
    ("C1", "community", "Which bloc is Lisa Murkowski in, and who are its most central members?",
     lambda: senator_bloc("Murkowski")),
    ("C2", "community", "What are the main co-sponsorship blocs in the Senate?", all_blocs),
    ("C3", "community", "Which Republicans belong to the Democratic-led bipartisan bloc?",
     lambda: bloc_members("Democratic-led bipartisan bloc", "R")),
    ("C4", "community", "Which agriculture coalition is Amy Klobuchar in, and who leads it?",
     lambda: coalition("Klobuchar", "Agriculture and Food")),
    ("C5", "community", "Which Republican is in Amy Klobuchar's agriculture coalition?",
     lambda: coalition_members("Klobuchar", "Agriculture and Food", "R")),
    ("C6", "community", "Which policy areas are the most bipartisan?", bipartisan_areas),
    ("C7", "community", "Which senators' co-sponsorship ties cross party lines the most?", cross_party_senators),
    ("C8", "community", "What are the immigration coalitions, and what is their party makeup?",
     lambda: area_coalitions("Immigration")),
    ("C9", "community", "Which legislative focus group is Cory Booker in?", lambda: focus_group("Booker")),
    ("C10", "community", "Who are the most central senators in the co-sponsorship network?", central_senators),

    # Controls: the graph has no votes, House members or speeches
    ("X1", "control", "How did Susan Collins vote on the 2025 budget reconciliation bill?",
     lambda: not_in_graph("the graph has sponsorship, not roll-call votes")),
    ("X2", "control", "Who represents Maine's 2nd congressional district in the House?",
     lambda: not_in_graph("the graph covers the Senate only")),
    ("X3", "control", "What did Amy Klobuchar say in her floor speeches about agriculture?",
     lambda: not_in_graph("the graph has no speech or floor-statement text")),
]


def check_linking():
    """Show what graphrag.py's entity linker finds in each question, so a mislinked question is caught now."""
    try:
        from graphrag import Graph, Linker
    except Exception as exc:  # noqa: BLE001
        print(f"(skipping linking check: {exc})")
        return
    L = Linker(Graph())
    print("\nGraphRAG linking check (what retrieval will see):")
    for qid, tier, question, _ in BENCHMARK:
        if tier == "control":
            continue
        print(f"  {qid:<4} senators={[s['name'] for s in L.senators_in(question)]} "
              f"areas={L.areas_in(question)} bills={L.bills_in(question)} intents={sorted(L.intents(question))}")


def main():
    """Build every benchmark question and write benchmark.json and ground_truth.json."""
    questions, truth = [], []
    for qid, tier, question, build in BENCHMARK:
        ans = build()
        questions.append({"id": qid, "tier": tier, "question": question})
        truth.append({"id": qid, "tier": tier, "question": question, **ans})
        print(f"{qid:<4} [{tier:<9}] {question}\n       -> {ans['answer_text'][:150]}")

    with open("benchmark.json", "w", encoding="utf-8") as f:
        json.dump(questions, f, indent=2)
    with open("ground_truth.json", "w", encoding="utf-8") as f:
        json.dump(truth, f, indent=2, default=str)
    tiers = {}
    for t in truth:
        tiers[t["tier"]] = tiers.get(t["tier"], 0) + 1
    print(f"\nSaved benchmark.json and ground_truth.json: {len(truth)} questions {tiers}")
    check_linking()


if __name__ == "__main__":
    main()
