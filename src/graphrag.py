"""GraphRAG pipeline over the Senate co-sponsorship graph in Amazon Neptune.

Links the senators, policy areas and bill numbers in a question to graph nodes, runs fixed
openCypher templates to collect numbered facts ([F1], [F2], ...), and asks an LLM to answer
only from those facts with citations. See the comment block below for the full design notes.

Usage:
    python graphrag.py "Who does Klobuchar work with on agriculture?"
    python graphrag.py --no-llm --show-facts "..."   # retrieval only, no API key needed
    python graphrag.py --serve --port 5055            # small HTTP /ask endpoint
"""
## @package graphrag.graphrag
#  GraphRAG over the iCitizen Senate co-sponsorship graph (Amazon Neptune).
#
#  Ported from the Demo 1 Neo4j version. Same pipeline, same facts, same prompt:
#    1. Retrieve - link the senators, policy areas and bill numbers named in
#       the question to graph nodes, then run openCypher templates that pull the
#       relevant subgraph (profile, top partners, issue coalitions, bills,
#       communities, bipartisanship). Every result becomes a numbered fact
#       [F1], [F2], ... tagged with the graph element it came from.
#    2. Generate - the LLM answers using ONLY those facts and cites them. If
#       the facts do not answer the question it must say so instead of guessing.
#
#  Stand-up 3 changes:
#    - "Decline, then help": for data the graph does not track (votes, speeches,
#      bill text, House districts) the answer says so in one sentence, gives the
#      related graph facts (only if any relate) and points to the official source.
#    - For other misses it starts with "I couldn't find graph facts for that."
#      (NOT_FOUND below) - hybrid.py uses that to retry the question with MCP.
#    - "Economics and Public Finance" keywords (budget, appropriations, ...).
#    - Help check: a "does not track" decline that cites no facts gets one extra call that
#      adds the related facts (help_repair below); recorded as help_repair.
#
#  What changed from the Neo4j version:
#    - Connection: Aditi's neptune_client.run (SigV4-signed, IAM auth) instead of
#      the Neo4j driver. Must run inside the Neptune VPC (the congress-graph notebook).
#    - Neo4j-only syntax (CALL (x) { ... } subqueries, list-index rank, ORDER BY
#      on a CASE alias) is replaced by plain openCypher plus a little Python.
#    - Neptune cannot store lists, so list properties (topAreas, leaders,
#      mostCentral, crossParty) are stored as "a; b; c" text and split here.
#
#  LLM: OpenAI or Gemini, picked from whichever key is set (environment
#  variable, or a .env file next to this script - never commit it).
#    OPENAI_API_KEY  (model: LLM_MODEL, default gpt-4o-mini)
#    GEMINI_API_KEY  (model: LLM_MODEL, default gemini-2.5-flash)
#    LLM_PROVIDER=openai|gemini to force one.
#
#  Usage (in the notebook: %run graphrag.py ...):
#    python graphrag.py "Who does Klobuchar work with on agriculture?"
#    python graphrag.py --no-llm "..."                   # retrieval only, no key needed
#    python graphrag.py --show-facts "..."               # print retrieved facts too
#    python graphrag.py --serve --port 5055              # REST API: POST /ask {"question": ...}
#
#  Every question/answer is appended to graphrag_log.jsonl (for the Demo 2 evaluation).

import os
import re
import sys
import json
import time
import argparse
import datetime as dt
from typing import Optional

try:  # .env support is optional; environment variables work without it
    from dotenv import load_dotenv
    load_dotenv()
except ImportError:
    pass

MAX_SENATORS = 3
MAX_AREAS = 2
LIST_SEP = ";"

# Last names that are also ordinary words: only matched with a first name or "Senator X".
COMMON_WORD_NAMES = {"young", "king", "banks", "lee", "moody", "rounds", "justice", "scott",
                     "paul", "kim", "smith", "graham", "warner", "marshall", "booker", "kennedy",
                     "murray", "hassan", "kelly", "britt", "budd", "risch", "lummis", "reed"}

# Plain-language keywords -> Congress.gov policy area names
AREA_KEYWORDS = {
    "Health": ["health", "healthcare", "health care", "medicare", "medicaid", "drug", "hospital", "opioid"],
    "Armed Forces and National Security": ["defense", "military", "armed forces", "national security",
                                           "veteran", "veterans", "army", "navy", "pentagon"],
    "International Affairs": ["foreign policy", "international affairs", "ukraine", "israel", "china",
                              "russia", "sanctions", "diplomacy"],
    "Taxation": ["tax", "taxes", "taxation", "irs"],
    "Government Operations and Politics": ["government operations", "elections", "federal workforce",
                                           "government ethics"],
    "Crime and Law Enforcement": ["crime", "criminal", "police", "law enforcement", "fentanyl", "gun"],
    "Finance and Financial Sector": ["finance", "financial", "banking", "crypto", "securities"],
    "Agriculture and Food": ["agriculture", "farm", "farmers", "food", "farm bill", "snap"],
    "Public Lands and Natural Resources": ["public lands", "national park", "forest", "natural resources",
                                          "wilderness"],
    "Education": ["education", "school", "schools", "student", "college", "teachers"],
    "Transportation and Public Works": ["transportation", "infrastructure", "highway", "aviation",
                                        "rail", "roads", "bridges"],
    "Science, Technology, Communications": ["technology", "tech", "artificial intelligence", "ai",
                                            "broadband", "internet", "science", "cyber", "telecom"],
    "Immigration": ["immigration", "border", "immigrants", "asylum", "visa"],
    "Environmental Protection": ["environment", "environmental", "climate", "pollution", "epa"],
    "Commerce": ["commerce", "small business", "consumer"],
    "Labor and Employment": ["labor", "jobs", "workers", "employment", "wages", "union"],
    "Energy": ["energy", "oil", "gas", "nuclear", "renewable", "electricity"],
    "Native Americans": ["native american", "native americans", "tribal", "tribes"],
    "Foreign Trade and International Finance": ["trade", "tariff", "tariffs", "exports", "imports"],
    "Housing and Community Development": ["housing", "rent", "homeless", "mortgage"],
    "Civil Rights and Liberties, Minority Issues": ["civil rights", "civil liberties", "voting rights",
                                                    "discrimination"],
    "Emergency Management": ["disaster", "emergency", "fema", "wildfire", "hurricane"],
    "Social Welfare": ["social security", "social welfare", "welfare"],
    "Families": ["families", "child care", "childcare", "parents"],
    "Water Resources Development": ["water", "dams", "water resources"],
    "Sports and Recreation": ["sports", "recreation"],
    "Congress": ["senate rules", "senate procedure"],
    # Stand-up 3: budget questions (e.g. "How did Collins vote on the budget bill?") linked no area before
    "Economics and Public Finance": ["budget", "appropriations", "deficit", "federal spending",
                                     "debt ceiling"],
}

INTENT_WORDS = {
    "bipartisan": ["bipartisan", "cross-party", "cross party", "across the aisle", "both parties",
                   "work with democrats", "work with republicans", "bridge", "moderate"],
    "central": ["central", "influential", "most connected", "key player", "important", "powerful"],
    "community": ["community", "communities", "bloc", "blocs", "coalition", "coalitions", "faction",
                  "group", "groups", "cluster"],
}

BILL_RE = re.compile(r"\bS\.?\s*((?i:J\.?\s*Res|Con\.?\s*Res|Res))?\.?\s*(\d{1,4})\b")

# Cross-party test written without comparing two booleans (safer on Neptune):
# true when exactly one of the two senators is a Republican.
CROSS = "((s.party = 'R' AND o.party <> 'R') OR (s.party <> 'R' AND o.party = 'R'))"


def split_list(value) -> list:
    """'a; b; c' (how Neptune stores lists) -> ['a', 'b', 'c']."""
    if isinstance(value, list):
        return value
    if not isinstance(value, str) or not value.strip():
        return []
    return [x.strip() for x in value.split(LIST_SEP) if x.strip()]


def is_cross(p1, p2) -> bool:
    """Return True if two party codes are on opposite sides (Republican vs. non-Republican).

    Args:
        p1: Party code of the first senator (e.g. "R", "D", "I").
        p2: Party code of the second senator.

    Returns:
        True when exactly one of the two is "R".
    """
    return (p1 == "R") != (p2 == "R")


TOP_CROSS = 5  # cross-party partner lists: top 5 (plus ties in topic lists)


def top_with_ties(rows: list, n: int, key: str = "n") -> list:
    """First n rows (already sorted desc) plus any later rows tied with the n-th."""
    if len(rows) <= n:
        return rows
    cutoff = rows[n - 1][key]
    return [r for r in rows if r[key] >= cutoff]


# ---------------------------------------------------------------------------
# Neptune access
# ---------------------------------------------------------------------------

class Graph:
    """Thin wrapper around Aditi's signed Neptune openCypher client.

    Records every query run for the current question in ``queries`` so the pipeline can show
    exactly which graph lookups produced the facts.
    """
    def __init__(self):
        """Import the Neptune client lazily and start an empty query log."""
        from neptune_client import run   # Aditi's signed openCypher client
        self._run = run
        self.queries = []  # openCypher run for the current question (shown for transparency)

    def run(self, cypher: str, **params) -> list:
        """Run one openCypher query on Neptune and return its rows.

        Args:
            cypher: openCypher query text.
            **params: Query parameters (e.g. ``id="K000367"``).

        Returns:
            List of result rows (dicts) from the ``results`` field of the Neptune response.
        """
        self.queries.append(" ".join(cypher.split()))
        return self._run(cypher, params)["results"]

    def close(self):
        """No-op kept for API compatibility; Neptune calls are stateless HTTPS requests."""
        pass  # HTTPS requests; nothing to close


# ---------------------------------------------------------------------------
# Entity linking (unchanged from Demo 1)
# ---------------------------------------------------------------------------

class Linker:
    """Entity linker: finds senators, policy areas, bill numbers and intents named in a question.

    The senator and policy-area lists are loaded from the graph once, at construction.
    """
    def __init__(self, g: Graph):
        """Load all Senator and PolicyArea names from the graph and index senators by last name.

        Args:
            g: Open graph connection.
        """
        self.senators = g.run("MATCH (s:Senator) RETURN s.bioguideId AS id, s.name AS name, "
                              "s.party AS party, s.state AS state")
        self.areas = [r["name"] for r in g.run("MATCH (p:PolicyArea) RETURN p.name AS name")]
        last = {}
        for s in self.senators:
            toks = [t for t in re.split(r"\s+", s["name"].replace(".", " ")) if len(t) > 1]
            s["first"], s["last"] = toks[0], toks[-1]
            last.setdefault(s["last"].lower(), []).append(s)
        self.last = last

    def senators_in(self, q: str) -> list:
        """Find the senators mentioned in a question, in the order they appear.

        Matches full names, "Senator <last name>", or a bare last name when it is unique in the
        Senate and not a common English word.

        Args:
            q: The user's question.

        Returns:
            List of senator dicts (id, name, party, state, first, last), without duplicates.
        """
        found, ql = [], q.lower()
        for s in self.senators:
            first, lastn = s["first"].lower(), s["last"].lower()
            full = re.search(rf"\b{re.escape(first)}\s+(\w\.?\s+)?{re.escape(lastn)}\b", ql)
            titled = re.search(rf"\b(senator|sen\.)\s+{re.escape(lastn)}\b", ql)
            bare = re.search(rf"\b{re.escape(lastn)}('s)?\b", ql)
            unique = len(self.last[lastn]) == 1
            if full or titled and unique or (bare and unique and lastn not in COMMON_WORD_NAMES):
                found.append((full.start() if full else (titled or bare).start(), s))
        found.sort(key=lambda x: x[0])
        out, seen = [], set()
        for _, s in found:
            if s["id"] not in seen:
                seen.add(s["id"])
                out.append(s)
        return out[:MAX_SENATORS]

    def areas_in(self, q: str) -> list:
        """Find the policy areas a question refers to, by exact name or by keyword.

        Args:
            q: The user's question.

        Returns:
            List of policy-area names in the order they appear in the question.
        """
        ql, hits = q.lower(), []
        for area in self.areas:
            if area in ("Congress", "Law"):   # too generic to match by name ("119th Congress", "became law")
                continue
            if area.lower() in ql:
                hits.append((ql.index(area.lower()), area))
        for area, kws in AREA_KEYWORDS.items():
            if area not in self.areas:
                continue
            for kw in kws:
                m = re.search(rf"\b{re.escape(kw)}\b", ql)
                if m:
                    hits.append((m.start(), area))
                    break
        hits.sort()
        out = []
        for _, a in hits:
            if a not in out:
                out.append(a)
        return out[:MAX_AREAS]

    @staticmethod
    def bills_in(q: str) -> list:
        """Extract Senate bill numbers (S., S.Res., S.J.Res., S.Con.Res.) from a question.

        Args:
            q: The user's question.

        Returns:
            Up to three bill ids in graph format, e.g. ``"119-S-1234"``.
        """
        out = []
        for m in BILL_RE.finditer(q):
            kind = (m.group(1) or "").lower().replace(".", "").replace(" ", "")
            t = {"": "S", "res": "SRES", "jres": "SJRES", "conres": "SCONRES"}.get(kind, "S")
            out.append(f"119-{t}-{int(m.group(2))}")
        return out[:3]

    @staticmethod
    def intents(q: str) -> set:
        """Detect question intents (e.g. community, bipartisan, centrality) from trigger words.

        Args:
            q: The user's question.

        Returns:
            Set of intent keys from ``INTENT_WORDS`` whose words appear in the question.
        """
        ql = q.lower()
        return {k for k, ws in INTENT_WORDS.items() if any(w in ql for w in ws)}


# ---------------------------------------------------------------------------
# Retrieval
# ---------------------------------------------------------------------------

def pct(x) -> str:
    """Format a fraction as a percentage string with one decimal, or "n/a" for None."""
    return f"{100 * x:.1f}%" if x is not None else "n/a"


def mix(parties) -> str:
    """'{"D": 28, "R": 1}' -> '28 D, 1 R'"""
    try:
        d = json.loads(parties) if isinstance(parties, str) else dict(parties or {})
    except (ValueError, TypeError):
        return str(parties)
    return ", ".join(f"{n} {p}" for p, n in sorted(d.items(), key=lambda x: -x[1]))


def who(r: dict, n="name", p="party", s="state") -> str:
    """Format a row as "Name (Party-State)".

    Args:
        r: Row dict.
        n: Key of the name field.
        p: Key of the party field.
        s: Key of the state field.
    """
    return f"{r[n]} ({r[p]}-{r[s]})"


class Retriever:
    """Turns a question into a list of numbered, source-tagged facts from the graph.

    Each fact is ``{"id": "F1", "text": "...", "source": "Senator:K000367"}``.
    """
    def __init__(self, g: Graph, linker: Linker):
        """Create a retriever.

        Args:
            g: Graph connection used for all queries.
            linker: Entity linker built on the same graph.
        """
        self.g, self.L = g, linker
        self.total_senators = len(linker.senators)

    def retrieve(self, q: str) -> dict:
        """Link entities in the question and collect every relevant graph fact.

        Args:
            q: The user's question.

        Returns:
            Dict with ``facts`` (numbered facts), ``entities`` (linked senators, policy areas,
            bills, intents) and ``cypher`` (the queries that were run).
        """
        self.g.queries = []
        facts = []

        def add(text, source):
            """Append a fact with the next F-number and its graph source."""
            facts.append({"id": f"F{len(facts) + 1}", "text": text, "source": source})

        sens = self.L.senators_in(q)
        areas = self.L.areas_in(q)
        bills = self.L.bills_in(q)
        intents = self.L.intents(q)
        area = areas[0] if areas else None

        for s in sens:
            self._senator(s, area, intents, add)
        if len(sens) >= 2:
            self._pair(sens[0], sens[1], add)
        for a in areas:
            self._area(a, add, detailed=not sens)
        for b in bills:
            self._bill(b, add)
        if not sens and not bills:
            self._overview(intents, area, add)

        return {"facts": facts, "entities": {"senators": [s["name"] for s in sens], "policyAreas": areas,
                                             "bills": bills, "intents": sorted(intents)},
                "cypher": list(self.g.queries)}

    # ---- senator -----------------------------------------------------------
    def _senator(self, s, area, intents, add):
        """Add facts about one senator: profile, community, bills, partners and coalitions.

        Args:
            s: Linked senator dict.
            area: Policy area named in the question, if any (narrows partners and coalitions).
            intents: Detected question intents.
            add: Callback that records a fact.
        """
        sid = s["id"]
        r = self.g.run("""
            MATCH (s:Senator {bioguideId: $id})
            OPTIONAL MATCH (s)-[:MEMBER_OF]->(c:Community)
            OPTIONAL MATCH (s)-[:IN_FOCUS_GROUP]->(f:FocusGroup)
            RETURN s.name AS name, s.party AS party, s.state AS state, s.billCount AS billCount,
                   s.topAreas AS topAreas, s.eigenvector AS eigenvector,
                   c.name AS community, c.mostCentral AS communityCentral, f.name AS focus""", id=sid)
        if not r:
            return
        r = r[0]
        roles = {row["role"]: row["n"] for row in self.g.run("""
            MATCH (s:Senator {bioguideId: $id})-[rel:SPONSORED|COSPONSORED]->(:Bill)
            RETURN type(rel) AS role, count(*) AS n""", id=sid)}
        r["sponsored"], r["cosponsored"] = roles.get("SPONSORED", 0), roles.get("COSPONSORED", 0)
        rank = None
        if r["eigenvector"] is not None:
            rank = self.g.run("MATCH (o:Senator) WHERE o.eigenvector > $e RETURN count(o) + 1 AS rank",
                              e=r["eigenvector"])[0]["rank"]

        src = f"Senator:{sid}"
        add(f"{r['name']} is a {dict(D='Democratic', R='Republican', I='Independent').get(r['party'], r['party'])} senator from {r['state']}.", src)
        add(f"{who(r)} sponsored {r['sponsored']} and co-sponsored {r['cosponsored']} Senate measures "
            f"in the 119th Congress.", src)
        if r["community"]:
            add(f"{r['name']} belongs to the co-sponsorship community '{r['community']}'.", src + "->Community")
            central = split_list(r["communityCentral"])
            if central:
                add(f"The most central members of the '{r['community']}' community: {', '.join(central[:5])}.",
                    f"Community:{r['community']}")
        else:
            add(f"{r['name']} is not assigned to a community (fewer than 50 measures; partial term).", src)
        if r["focus"]:
            add(f"{r['name']}'s legislative focus group is '{r['focus']}'.", src + "->FocusGroup")
        top_areas = split_list(r["topAreas"])
        if top_areas:
            add(f"Policy areas {r['name']} emphasizes most relative to the Senate average: "
                f"{', '.join(top_areas)}.", src)
        if rank:
            add(f"{r['name']} ranks #{rank} of {self.total_senators} senators by eigenvector centrality "
                f"(how connected they are to other well-connected co-sponsors).", src)

        rows = self.g.run("""
            MATCH (s:Senator {bioguideId: $id})-[e:CO_SPONSORS_WITH]-(o:Senator)
            RETURN o.name AS name, o.party AS party, o.state AS state, e.shared AS shared, e.weight AS weight
            ORDER BY e.weight DESC LIMIT 5""", id=sid)
        if rows:
            add(f"{r['name']}'s strongest co-sponsorship partners overall: " +
                "; ".join(f"{who(o)} - {o['shared']} shared measures, weight {o['weight']:.3f}" for o in rows),
                src + "-[CO_SPONSORS_WITH]")

        rows = self.g.run(f"""
            MATCH (s:Senator {{bioguideId: $id}})-[e:CO_SPONSORS_WITH]-(o:Senator)
            WHERE {CROSS}
            RETURN o.name AS name, o.party AS party, o.state AS state, e.shared AS shared, e.weight AS weight
            ORDER BY e.weight DESC LIMIT {TOP_CROSS}""", id=sid)
        if rows:
            add(f"{r['name']}'s strongest cross-party partners: " +
                "; ".join(f"{who(o)} - {o['shared']} shared measures" for o in rows),
                src + "-[CO_SPONSORS_WITH cross-party]")

        if area:
            rows = self.g.run("""
                MATCH (s:Senator {bioguideId: $id})-[:IN_COALITION]->(c:IssueCoalition {policyArea: $area})
                MATCH (m:Senator)-[:IN_COALITION]->(c)
                RETURN c.coalitionId AS cid, c.size AS size, c.parties AS parties, c.leaders AS leaders,
                       collect(m.name + ' (' + m.party + '-' + m.state + ')') AS members""",
                           id=sid, area=area)
            if rows:
                c = rows[0]
                add(f"On {area}, {r['name']} is in an issue coalition of {c['size']} senators "
                    f"({mix(c['parties'])}); most connected: "
                    f"{', '.join(split_list(c['leaders']))}. Members: {', '.join(sorted(c['members']))}.",
                    f"IssueCoalition:{c['cid']}")
            else:
                add(f"{r['name']} is not in any {area} issue coalition (fewer than 3 measures in that area).",
                    f"PolicyArea:{area}")

            rows = self.g.run("""
                MATCH (s:Senator {bioguideId: $id})-[:SPONSORED|COSPONSORED]->(b:Bill {policyArea: $area})
                      <-[:SPONSORED|COSPONSORED]-(o:Senator)
                WHERE o.bioguideId <> $id
                WITH o, count(DISTINCT b) AS n
                RETURN o.name AS name, o.party AS party, o.state AS state, n
                ORDER BY n DESC LIMIT 8""", id=sid, area=area)
            if rows:
                add(f"Senators who most often worked with {r['name']} on {area} measures (shared measures): " +
                    "; ".join(f"{who(o)} {o['n']}" for o in rows[:6]) + ".",
                    f"Senator:{sid}-[SPONSORED|COSPONSORED]->Bill<-({area})")
                # Always a dedicated cross-party query: top 5, plus anyone tied with 5th place
                cross = top_with_ties(self.g.run(f"""
                    MATCH (s:Senator {{bioguideId: $id}})-[:SPONSORED|COSPONSORED]->(b:Bill {{policyArea: $area}})
                          <-[:SPONSORED|COSPONSORED]-(o:Senator)
                    WHERE {CROSS}
                    WITH o, count(DISTINCT b) AS n
                    RETURN o.name AS name, o.party AS party, o.state AS state, n
                    ORDER BY n DESC LIMIT 15""", id=sid, area=area), TOP_CROSS)
                if cross:
                    add(f"{r['name']}'s top cross-party partners on {area}: " +
                        "; ".join(f"{who(o)} {o['n']} shared measures" for o in cross) + ".",
                        f"Senator:{sid}-[cross-party]->Bill<-({area})")

        # Bills: sponsored first, then co-sponsored, each by co-sponsor count (as in Demo 1)
        area_filter = "WHERE b.policyArea = $area" if area else ""
        bills = []
        for role in ("SPONSORED", "COSPONSORED"):
            params = {"id": sid, "area": area} if area else {"id": sid}
            bills += [dict(b, role=role) for b in self.g.run(f"""
                MATCH (s:Senator {{bioguideId: $id}})-[:{role}]->(b:Bill)
                {area_filter}
                RETURN b.billId AS billId, b.title AS title, b.status AS status, b.introduced AS introduced,
                       b.policyArea AS area, b.cosponsorCount AS cos
                ORDER BY b.cosponsorCount DESC LIMIT 5""", **params)]
        for b in bills[:5]:
            add(f"{r['name']} {'sponsored' if b['role'] == 'SPONSORED' else 'co-sponsored'} {b['billId']} "
                f"'{(b['title'] or '')[:140]}' ({b['area']}; introduced {b['introduced']}; status: {b['status']}; "
                f"{b['cos']} co-sponsors).", f"Bill:{b['billId']}")

    # ---- pair --------------------------------------------------------------
    def _pair(self, a, b, add):
        """Add facts about the co-sponsorship tie between two senators.

        Args:
            a: First linked senator.
            b: Second linked senator.
            add: Callback that records a fact.
        """
        edge = self.g.run("""
            MATCH (a:Senator {bioguideId: $a})-[e:CO_SPONSORS_WITH]-(b:Senator {bioguideId: $b})
            RETURN e.shared AS shared, e.weight AS weight""", a=a["id"], b=b["id"])
        if not edge or edge[0]["shared"] is None:
            add(f"{a['name']} and {b['name']} have not co-sponsored any measure together.",
                f"Senator:{a['id']}-Senator:{b['id']}")
            return
        r = edge[0]
        partners = self.g.run("""
            MATCH (a:Senator {bioguideId: $a})-[e:CO_SPONSORS_WITH]-(o:Senator)
            RETURN o.bioguideId AS id, e.weight AS weight ORDER BY e.weight DESC""", a=a["id"])
        ids = [p["id"] for p in partners]
        rk = (f", making {b['name']} #{ids.index(b['id']) + 1} of {len(ids)} on {a['name']}'s partner list"
              if b["id"] in ids else "")
        add(f"{a['name']} and {b['name']} share {r['shared']} measures (co-sponsorship weight {r['weight']:.3f}{rk}).",
            f"CO_SPONSORS_WITH:{a['id']}-{b['id']}")
        shared = self.g.run("""
            MATCH (a:Senator {bioguideId: $a})-[:SPONSORED|COSPONSORED]->(x:Bill)
                  <-[:SPONSORED|COSPONSORED]-(b:Senator {bioguideId: $b})
            RETURN DISTINCT x.billId AS billId, x.title AS title, x.cosponsorCount AS cos
            ORDER BY cos ASC LIMIT 5""", a=a["id"], b=b["id"])
        if shared:
            add("Examples of measures both worked on: " +
                "; ".join(f"{x['billId']} {x['title'] or ''}"[:110] for x in shared) + ".",
                f"Bill:shared({a['id']},{b['id']})")

    # ---- policy area -------------------------------------------------------
    def _area(self, area, add, detailed=True):
        """Add facts about a policy area: bill counts, laws, cross-party share and coalitions.

        Args:
            area: Policy-area name.
            add: Callback that records a fact.
            detailed: If True, also add ranking and coalition details.
        """
        p = self.g.run("""
            MATCH (p:PolicyArea {name: $area})
            RETURN p.crossPartyShare AS share, p.coalitions AS coalitions,
                   p.crossPartyCoalitions AS crossCoal""", area=area)
        if not p:
            return
        p = p[0]
        n = self.g.run("""
            MATCH (b:Bill)-[:IN_POLICY_AREA]->(:PolicyArea {name: $area})
            RETURN count(b) AS n, sum(CASE WHEN b.becameLaw = true THEN 1 ELSE 0 END) AS laws""", area=area)[0]
        src = f"PolicyArea:{area}"
        add(f"{area}: {n['n']} Senate measures in the 119th Congress, {n['laws']} became law.", src)
        if p["share"] is not None:
            ranked = self.g.run("MATCH (o:PolicyArea) WHERE o.crossPartyShare IS NOT NULL "
                                "RETURN o.crossPartyShare AS share")
            rank = 1 + sum(1 for o in ranked if o["share"] > p["share"])
            add(f"{area}: {pct(p['share'])} of the strongest co-sponsorship ties cross party lines - "
                f"#{rank} most bipartisan of {len(ranked)} policy areas. It has {p['coalitions']} issue "
                f"coalitions, {p['crossCoal']} of them cross-party.", src)
        if not detailed:
            return
        for c in self.g.run("""
            MATCH (c:IssueCoalition {policyArea: $area})
            RETURN c.coalitionId AS cid, c.size AS size, c.crossParty AS crossParty,
                   c.parties AS parties, c.leaders AS leaders ORDER BY c.size DESC""", area=area):
            add(f"{area} coalition of {c['size']} senators ({mix(c['parties'])}); "
                f"most connected members: {', '.join(split_list(c['leaders']))}.",
                f"IssueCoalition:{c['cid']}")
        rows = self.g.run("""
            MATCH (s:Senator)-[:SPONSORED]->(b:Bill {policyArea: $area})
            RETURN s.name AS name, s.party AS party, s.state AS state, count(b) AS n
            ORDER BY n DESC LIMIT 5""", area=area)
        if rows:
            add(f"Top sponsors of {area} measures: " + "; ".join(f"{who(x)} - {x['n']}" for x in rows) + ".",
                f"{src}<-SPONSORED")

    # ---- bill --------------------------------------------------------------
    def _bill(self, bid, add):
        """Add facts about one bill: title, status, sponsor and co-sponsors.

        Args:
            bid: Bill id in graph format, e.g. ``"119-S-1234"``.
            add: Callback that records a fact.
        """
        rows = self.g.run("""
            MATCH (b:Bill {billId: $id})
            OPTIONAL MATCH (sp:Senator)-[:SPONSORED]->(b)
            OPTIONAL MATCH (c:Senator)-[:COSPONSORED]->(b)
            RETURN b.title AS title, b.status AS status, b.introduced AS introduced, b.policyArea AS area,
                   b.latestAction AS action, b.becameLaw AS law, b.url AS url,
                   sp.name AS sponsor, sp.party AS sparty, sp.state AS sstate,
                   collect(c.name + ' (' + c.party + '-' + c.state + ')') AS cosponsors""", id=bid)
        if not rows:
            add(f"{bid} is not in the graph.", f"Bill:{bid}")
            return
        b = rows[0]
        cos = [x for x in b["cosponsors"] if x]
        parties = {x.split("(")[-1][0] for x in cos}
        add(f"{bid} '{b['title']}' - sponsored by {b['sponsor']} ({b['sparty']}-{b['sstate']}); introduced "
            f"{b['introduced']}; policy area {b['area']}; status {b['status']}; latest action: {b['action']}. "
            f"Source: {b['url']}", f"Bill:{bid}")
        add(f"{bid} has {len(cos)} co-sponsors" + (f": {', '.join(cos[:25])}" if cos else "") +
            (f" (party mix: {', '.join(sorted(parties))})" if cos else "") + ".", f"Bill:{bid}<-COSPONSORED")

    # ---- overview ----------------------------------------------------------
    def _overview(self, intents, area, add):
        """Add Senate-wide facts (communities, focus groups, bipartisanship, centrality).

        Used when the question is about the whole chamber rather than named senators.

        Args:
            intents: Detected question intents.
            area: Policy area named in the question, if any.
            add: Callback that records a fact.
        """
        if "community" in intents or not intents and not area:
            for c in self.g.run("MATCH (c:Community) RETURN c.name AS name, c.size AS size, "
                                "c.parties AS parties, c.mostCentral AS central, c.crossParty AS cross "
                                "ORDER BY c.size DESC"):
                central, cross = split_list(c["central"]), split_list(c["cross"])
                add(f"Co-sponsorship community '{c['name']}': {c['size']} senators ({mix(c['parties'])}); "
                    f"most central: {', '.join(central[:3])}" +
                    (f"; cross-party members: {', '.join(cross)}" if cross else "") + ".",
                    f"Community:{c['name']}")
            for f in self.g.run("MATCH (f:FocusGroup) RETURN f.name AS name, f.size AS size, f.parties AS parties "
                                "ORDER BY f.size DESC"):
                add(f"Legislative focus group '{f['name']}': {f['size']} senators ({mix(f['parties'])}).",
                    f"FocusGroup:{f['name']}")
        if "bipartisan" in intents and not area:
            rows = self.g.run("MATCH (p:PolicyArea) WHERE p.crossPartyShare IS NOT NULL "
                              "RETURN p.name AS name, p.crossPartyShare AS share ORDER BY share DESC")
            if rows:
                add("Most bipartisan policy areas (share of strongest ties crossing party lines): " +
                    "; ".join(f"{x['name']} {pct(x['share'])}" for x in rows[:5]) + ".", "PolicyArea:*")
                add("Least bipartisan policy areas: " +
                    "; ".join(f"{x['name']} {pct(x['share'])}" for x in rows[-5:]) + ".", "PolicyArea:*")
            rows = self.g.run(f"""
                MATCH (s:Senator)-[e:CO_SPONSORS_WITH]-(o:Senator)
                WHERE s.communityId IS NOT NULL
                WITH s, sum(e.weight) AS total,
                     sum(CASE WHEN {CROSS} THEN e.weight ELSE 0.0 END) AS crossW
                RETURN s.name AS name, s.party AS party, s.state AS state, crossW / total AS share
                ORDER BY share DESC LIMIT 6""")
            if rows:
                add("Senators whose co-sponsorship ties cross party lines most (share of tie weight): " +
                    "; ".join(f"{who(x)} {pct(x['share'])}" for x in rows) + ".", "Senator:*-[CO_SPONSORS_WITH]")
        if "central" in intents:
            rows = self.g.run("MATCH (s:Senator) WHERE s.eigenvector IS NOT NULL "
                              "RETURN s.name AS name, s.party AS party, s.state AS state, "
                              "s.eigenvector AS e ORDER BY e DESC LIMIT 6")
            add("Most central senators by eigenvector centrality: " +
                "; ".join(f"{who(x)} {x['e']:.3f}" for x in rows) + ".", "Senator:*")


# ---------------------------------------------------------------------------
# Generation (unchanged from Demo 1)
# ---------------------------------------------------------------------------

SYSTEM_PROMPT = """You are the iCitizen congressional assistant. You answer questions about the U.S. Senate in the 119th Congress (2025-2026) using a verified co-sponsorship graph.

Rules:
- Use ONLY the numbered facts provided. Do not use outside knowledge, even if you are confident.
- Cite the fact IDs after each claim, like [F2] or [F1, F4].
- The graph covers Senate sponsorship and co-sponsorship only. It does NOT contain floor votes (roll calls), speeches or public statements, full bill text, or House members and districts. If the question asks for one of these:
  1. Say in one sentence that the graph does not track it.
  2. If any fact is about the same senator, bill or policy area as the question, you MUST give the 2-3 most relevant ones with citations. Prefer facts about the specific topic or bill over general profile facts. Skip this step only if no fact relates; never pad with unrelated facts.
  3. Point only to the official source for what was asked: senate.gov roll-call votes for votes, the Congressional Record for speeches, congress.gov for bill text, house.gov for House members and districts.
  Never state a vote, position or quote that is not in the facts.
  Use this "does not track" answer ONLY for those four kinds of data. For anything else the graph may hold the answer, and a miss means retrieval did not find it (see the next rule).
  The graph DOES hold each measure's status, whether it passed or was agreed to, and whether it became law - answer those from the facts. "Floor votes" means how individual senators voted.
- If the question is about sponsorship or co-sponsorship but the facts do not answer it - including when the question asks about a topic and none of the facts are about that topic (check the policy area named in each fact) - do NOT say the graph lacks the information (it may just not have been retrieved). Do not reinterpret the topic yourself. Start your answer with exactly: "I couldn't find graph facts for that." Then suggest rephrasing with the senator's full name, the policy area or the bill number (e.g. "S. 1234"). Do not guess.
- Every sentence that states a fact must end with a citation.
- Explain graph terms in plain language: "weight" = how often two senators co-sponsor together relative to how active each is; "community" = a group of senators who co-sponsor mostly with each other; "issue coalition" = such a group within one policy area.
- Be concise: at most about 150 words, plain sentences, no headings."""


# Answers that start this way mean "retrieval missed it" (not "the graph lacks this data").
NOT_FOUND = "I couldn't find graph facts for that."
NOT_FOUND_RE = re.compile(r"\b(i )?(couldn't|could not|can't|cannot) find (any )?graph facts\b", re.I)


def build_prompt(question: str, facts: list) -> str:
    """Build the user prompt: the numbered facts followed by the question.

    Args:
        question: The user's question.
        facts: Facts from ``Retriever.retrieve``.

    Returns:
        Prompt text sent to the LLM.
    """
    lines = "\n".join(f"[{f['id']}] {f['text']}" for f in facts) or "(no facts retrieved)"
    return f"Facts from the graph:\n{lines}\n\nQuestion: {question}"


# ---- Help check (Stand-up 3) ------------------------------------------------
# A "does not track" decline with no citations, although facts were retrieved, skipped the
# "then help" step (flash-lite does this sometimes). One extra call asks it to add the related facts.
DECLINE_RE = re.compile(r"\b(does not|doesn't|do not|don't) track\b|\bnot tracked\b", re.I)
CITE_RE = re.compile(r"\[F\d+")
VOTE_CLAIM_RE = re.compile(r"\bvoted\s+(yes|no|nay|aye|for|against|in favor)\b", re.I)
HELP_PROMPT = ("Keep that answer, but right after its first sentence add the 2-3 facts above that are most "
               "related to the question (the same senator, bill or policy area), each with its citation. "
               "If none of the facts relate to the question, return the answer unchanged. "
               "Change nothing else. Reply with the full answer only.")


def needs_help(answer: str, facts: list) -> bool:
    """Check whether an answer declined without citing any of the available facts.

    Args:
        answer: The LLM's answer.
        facts: The facts it was given.

    Returns:
        True when facts exist, the answer is a decline and it cites none of them.
    """
    return bool(facts) and bool(DECLINE_RE.search(answer or "")) and not CITE_RE.search(answer or "")


def help_repair(generate, question: str, facts: list, answer: str):
    """generate(system, prompt) -> text. Returns (answer, repaired). The rewrite is kept only if it
    still declines, now cites facts, and claims no vote."""
    if not needs_help(answer, facts):
        return answer, False
    fixed = generate(SYSTEM_PROMPT, f"{build_prompt(question, facts)}\n\nYour answer was:\n{answer}\n\n{HELP_PROMPT}")
    if fixed and DECLINE_RE.search(fixed) and CITE_RE.search(fixed) and not VOTE_CLAIM_RE.search(fixed):
        return fixed, True
    return answer, False


LLM_TIMEOUT_S = 60          # give up on a single call after this long
LLM_TRIES = 5               # attempts per question
RETRY_CODES = {408, 429, 500, 502, 503, 504}   # temporary: timeout, rate limit, server busy


def _retryable(exc) -> bool:
    """True for temporary errors worth retrying; False for real errors (bad key, bad request)."""
    code = getattr(exc, "code", None) or getattr(exc, "status_code", None)
    if isinstance(code, int):
        return code in RETRY_CODES
    name = type(exc).__name__.lower()
    return any(w in name for w in ("timeout", "connection", "unavailable", "ratelimit"))


class LLM:
    """LLM client for OpenAI or Gemini, chosen from environment variables.

    Uses ``LLM_PROVIDER`` if set; otherwise OpenAI when ``OPENAI_API_KEY`` is set, else Gemini
    when ``GEMINI_API_KEY``/``GOOGLE_API_KEY`` is set. Model name comes from ``LLM_MODEL``.
    Temperature is always 0.
    """
    def __init__(self):
        """Pick the provider and create its client.

        Raises:
            SystemExit: If no supported API key is configured.
        """
        prov = (os.getenv("LLM_PROVIDER") or "").lower()
        if not prov:
            prov = "openai" if os.getenv("OPENAI_API_KEY") else "gemini" if (
                os.getenv("GEMINI_API_KEY") or os.getenv("GOOGLE_API_KEY")) else ""
        if prov not in ("openai", "gemini"):
            raise SystemExit("No LLM key found. Set OPENAI_API_KEY or GEMINI_API_KEY (environment or .env), "
                             "or run with --no-llm to see retrieval only.")
        self.provider = prov
        if prov == "openai":
            from openai import OpenAI
            self.model = os.getenv("LLM_MODEL", "gpt-4o-mini")
            # OPENAI_BASE_URL (e.g. an OpenAI-compatible service like RIT GenAI) is read automatically
            self.client = OpenAI(timeout=LLM_TIMEOUT_S, max_retries=0)
        else:
            from google import genai
            from google.genai import types
            self.model = os.getenv("LLM_MODEL", "gemini-3.6-flash")
            self.client = genai.Client(api_key=os.getenv("GEMINI_API_KEY") or os.getenv("GOOGLE_API_KEY"),
                                       http_options=types.HttpOptions(timeout=LLM_TIMEOUT_S * 1000))

    def answer(self, question: str, facts: list) -> str:
        """Call the model, retrying temporary failures (busy server, rate limit, timeout)."""
        return self.generate(SYSTEM_PROMPT, build_prompt(question, facts))

    def generate(self, system: str, prompt: str) -> str:
        """One model call with any system prompt, with the retry logic."""
        for attempt in range(1, LLM_TRIES + 1):
            try:
                return self._call(system, prompt)
            except Exception as exc:  # noqa: BLE001
                if not _retryable(exc) or attempt == LLM_TRIES:
                    raise
                wait = 5 * 2 ** (attempt - 1)   # 5, 10, 20, 40 s
                print(f"  {self.model}: {type(exc).__name__} ({str(exc)[:70]}) "
                      f"- retry {attempt}/{LLM_TRIES - 1} in {wait}s", flush=True)
                time.sleep(wait)

    def _call(self, system: str, prompt: str) -> str:
        """Send one system + user prompt to the provider and return the text reply.

        Args:
            system: System instruction.
            prompt: User prompt.

        Returns:
            The model's reply, stripped of surrounding whitespace.
        """
        if self.provider == "openai":
            r = self.client.chat.completions.create(
                model=self.model, temperature=0,
                messages=[{"role": "system", "content": system}, {"role": "user", "content": prompt}])
            return r.choices[0].message.content.strip()
        from google.genai import types
        r = self.client.models.generate_content(
            model=self.model, contents=prompt,
            config=types.GenerateContentConfig(system_instruction=system, temperature=0))
        return (r.text or "").strip()


# ---------------------------------------------------------------------------
# Pipeline (unchanged from Demo 1)
# ---------------------------------------------------------------------------

class GraphRAG:
    """End-to-end GraphRAG question answering over the Neptune graph.

    Example:
        >>> rag = GraphRAG()
        >>> r = rag.ask("Who does Klobuchar work with on agriculture?")
        >>> print(r["answer"])
    """
    def __init__(self, use_llm: bool = True, log_path: Optional[str] = "graphrag_log.jsonl"):
        """Connect to the graph, build the linker and retriever, and optionally the LLM.

        Args:
            use_llm: If False, only retrieval runs (no API key needed).
            log_path: JSON-lines file that every question and answer is appended to; None disables logging.
        """
        self.g = Graph()
        self.retriever = Retriever(self.g, Linker(self.g))
        self.llm = LLM() if use_llm else None
        self.log_path = log_path

    def ask(self, question: str) -> dict:
        """Answer one question: retrieve facts, generate a cited answer, log the result.

        Args:
            question: The user's question.

        Returns:
            Dict with the question, answer, facts, linked entities, openCypher queries,
            timing, model name and whether the help repair was applied.
        """
        t0 = time.time()
        ctx = self.retriever.retrieve(question)
        t1 = time.time()
        if self.llm:
            print(f"Retrieved {len(ctx['facts'])} facts in {t1 - t0:.2f}s - asking {self.llm.model}...", flush=True)
        answer, repaired = None, False
        if self.llm:
            answer = self.llm.answer(question, ctx["facts"])
            answer, repaired = help_repair(self.llm.generate, question, ctx["facts"], answer)
            if repaired:
                print("  (declined without related facts - added them)", flush=True)
        out = {"question": question, "answer": answer, "help_repair": repaired, **ctx,
               "timing_s": {"retrieve": round(t1 - t0, 2), "generate": round(time.time() - t1, 2)},
               "model": f"{self.llm.provider}:{self.llm.model}" if self.llm else None,
               "timestamp": dt.datetime.now().isoformat(timespec="seconds")}
        if self.log_path:
            with open(self.log_path, "a", encoding="utf-8") as f:
                f.write(json.dumps(out) + "\n")
        return out

    def close(self):
        """Close the graph connection."""
        self.g.close()


def print_result(r: dict, show_facts: bool) -> None:
    """Print a GraphRAG result to the console.

    Args:
        r: Result from ``GraphRAG.ask``.
        show_facts: If True, also print every retrieved fact and its source.
    """
    e = r["entities"]
    print(f"\nLinked: senators={e['senators']} areas={e['policyAreas']} bills={e['bills']} intents={e['intents']}")
    print(f"Retrieved {len(r['facts'])} facts with {len(r['cypher'])} openCypher queries "
          f"in {r['timing_s']['retrieve']}s")
    if show_facts or r["answer"] is None:
        for f in r["facts"]:
            print(f"  [{f['id']}] {f['text']}\n        <- {f['source']}")
    if r["answer"] is not None:
        print(f"\nAnswer ({r['model']}, {r['timing_s']['generate']}s):\n{r['answer']}\n")


def serve(rag: GraphRAG, port: int) -> None:
    """Run a small Flask server with a POST /ask endpoint (development use).

    Args:
        rag: GraphRAG instance that answers the questions.
        port: Port to listen on.
    """
    from flask import Flask, request, jsonify
    app = Flask(__name__)

    @app.after_request
    def cors(resp):
        """Add permissive CORS headers so a browser page can call the endpoint."""
        resp.headers["Access-Control-Allow-Origin"] = "*"
        resp.headers["Access-Control-Allow-Headers"] = "Content-Type"
        return resp

    @app.route("/ask", methods=["POST", "OPTIONS"])
    def ask():
        """Handle POST /ask with JSON ``{"question": "..."}`` and return the answer and facts."""
        if request.method == "OPTIONS":
            return "", 204
        q = (request.get_json(silent=True) or {}).get("question", "").strip()
        if not q:
            return jsonify({"error": "question is required"}), 400
        r = rag.ask(q)
        return jsonify({k: r[k] for k in ("question", "answer", "facts", "entities", "cypher", "timing_s")})

    print(f"GraphRAG API on http://localhost:{port}/ask")
    app.run(port=port)


def main() -> None:
    """Command-line entry point: answer a question, or start the server with --serve."""
    ap = argparse.ArgumentParser(description="GraphRAG over the Senate co-sponsorship graph (Neptune).")
    ap.add_argument("question", nargs="*")
    ap.add_argument("--no-llm", action="store_true", help="Retrieval only (no API key needed).")
    ap.add_argument("--show-facts", action="store_true")
    ap.add_argument("--serve", action="store_true")
    ap.add_argument("--port", type=int, default=5055)
    args = ap.parse_args()

    rag = GraphRAG(use_llm=not args.no_llm)
    try:
        if args.serve:
            serve(rag, args.port)
        elif args.question:
            print_result(rag.ask(" ".join(args.question)), args.show_facts)
        else:
            print("GraphRAG ready. Ask about senators, policy areas, bills (e.g. 'S. 1234'). Ctrl+C to quit.")
            while True:
                q = input("\n> ").strip()
                if q:
                    print_result(rag.ask(q), args.show_facts)
    except (KeyboardInterrupt, EOFError):
        pass
    finally:
        rag.close()


if __name__ == "__main__":
    sys.exit(main())