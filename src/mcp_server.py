"""MCP server exposing the Senate co-sponsorship graph in Neptune as read-only tools.

Every tool reuses the GraphRAG retriever and returns numbered, source-tagged facts that an
MCP client's LLM answers from. Run over stdio with ``python mcp_server.py``. See the comment
block below for the list of tools.
"""
## @package graphrag.mcp_server
#  MCP server: exposes the iCitizen Senate co-sponsorship graph (Amazon Neptune) as tools
#  that any MCP client (Claude Desktop, VS Code, the Demo 2 MCP agent) can call.
#
#  Reuses the GraphRAG retriever in graphrag.py, so every tool returns the same
#  numbered, source-tagged facts [F1], [F2]... The client LLM answers from them.
#  All tools are read-only templates: the LLM never writes graph queries itself.
#
#  Tools:
#    ask_graph(question)                     - general question, auto entity linking
#                                              (hidden when MCP_HIDE_ASK_GRAPH=1, as in the
#                                              Demo 2 experiment, so the agent picks specific tools)
#    senator_profile(senator)                - bloc, focus group, centrality, partners, bills
#    topic_partners(senator, topic)          - who a senator works with on one policy area
#    compare_senators(senator_a, senator_b)  - shared measures and tie strength between two senators
#    policy_area_overview(topic)             - bipartisanship, coalitions, top sponsors for a topic
#    bill_lookup(bill)                       - e.g. "S. 1021", "S.Res. 229"
#    bipartisanship_ranking()                - most / least bipartisan topics and senators
#    bloc_overview()                         - the co-sponsorship blocs and legislative focus groups
#    centrality_ranking()                    - the most central (best-connected) senators
#    list_policy_areas()                     - valid topic names
#
#  Run (stdio):  python mcp_server.py
#  Must run inside the Neptune VPC (the aws-neptune-congress-graph notebook), next to
#  graphrag.py and neptune_client.py.

import contextlib
import functools
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
os.chdir(HERE)                      # so graphrag.py's load_dotenv() finds .env here
sys.path.insert(0, HERE)

try:                                # mcp >= 2.0
    from mcp.server.mcpserver import MCPServer as Server
except ImportError:                 # mcp 1.x
    from mcp.server.fastmcp import FastMCP as Server

import graphrag as gr

INSTRUCTIONS = (
    "Tools over a verified Amazon Neptune graph of U.S. Senate co-sponsorship in the 119th Congress "
    "(6,791 measures, 104 senators, 31 policy areas, 3 co-sponsorship blocs, issue coalitions, focus groups). "
    "Each tool returns numbered facts [F1], [F2]... with the graph element they came from. "
    "Answer ONLY from those facts, cite them, and say clearly when the graph does not "
    "contain the answer instead of using outside knowledge."
)

mcp = Server(name="icitizen-senate-graph", instructions=INSTRUCTIONS)

_state = {}


def stdout_safe(fn):
    """stdio MCP uses stdout for the protocol; send any stray print() (e.g. a Neptune
    error message) to stderr so it can never corrupt the connection. A bad argument
    (unknown senator / topic / bill) comes back as a readable "Error: ..." message, so
    the calling model can correct itself (MCP 2.x would otherwise hide the reason)."""
    @functools.wraps(fn)
    def wrapper(*args, **kwargs):
        """Run the tool with stdout sent to stderr (stdout carries the MCP protocol); return errors as text.
        """
        with contextlib.redirect_stdout(sys.stderr):
            try:
                return fn(*args, **kwargs)
            except ValueError as exc:
                return f"Error: {exc}"
    return wrapper


def _rag():
    """Connect lazily so the server starts even if Neptune is slow to answer."""
    if "r" not in _state:
        g = gr.Graph()
        _state["g"], _state["r"] = g, gr.Retriever(g, gr.Linker(g))
    return _state["r"]


def _collect(fn) -> str:
    """Run retriever helpers that append facts, return them as numbered text."""
    r = _rag()
    r.g.queries = []
    facts = []

    def add(text, source):
        """Append a fact with the next F-number and its graph source."""
        facts.append({"id": f"F{len(facts) + 1}", "text": text, "source": source})

    fn(r, add)
    return _format(facts)


def _format(facts: list) -> str:
    """Format facts as "[F1] text  (source: ...)" lines for the client LLM.

    Args:
        facts: Fact dicts.

    Returns:
        The formatted text, or a "no matching facts" message.
    """
    if not facts:
        return "No matching facts in the graph."
    return "\n".join(f"[{f['id']}] {f['text']}  (source: {f['source']})" for f in facts)


def _one_senator(name: str):
    """Resolve a name to exactly one senator.

    Args:
        name: Full name or unique last name.

    Raises:
        ValueError: If no senator matches.
    """
    hits = _rag().L.senators_in(name)
    if not hits:
        raise ValueError(f"No senator matching '{name}'. Use a full name or a unique last name.")
    return hits[0]


def _one_area(topic: str):
    """Resolve a topic to one policy-area name (exact name first, then keywords).

    Args:
        topic: Policy-area name or keyword.

    Raises:
        ValueError: If no policy area matches.
    """
    L = _rag().L
    for a in L.areas:
        if a.lower() == topic.lower().strip():
            return a
    hits = L.areas_in(topic)
    if not hits:
        raise ValueError(f"No policy area matching '{topic}'. Call list_policy_areas for valid names.")
    return hits[0]


# ---------------------------------------------------------------------------
# Tools
# ---------------------------------------------------------------------------

@stdout_safe
def ask_graph(question: str) -> str:
    """Answer a free-form question about Senate co-sponsorship. Names, topics and bill
    numbers in the question are linked to the graph automatically. Use this when no
    more specific tool fits."""
    r = _rag()
    out = r.retrieve(question)
    e = out["entities"]
    head = (f"Linked: senators={e['senators']} topics={e['policyAreas']} bills={e['bills']} "
            f"intents={e['intents']}\n")
    return head + _format(out["facts"])


if os.getenv("MCP_HIDE_ASK_GRAPH") != "1":
    mcp.tool()(ask_graph)


@mcp.tool()
@stdout_safe
def senator_profile(senator: str) -> str:
    """Profile of one senator: party/state, bills sponsored and co-sponsored, co-sponsorship
    bloc and its most central members, focus group, centrality rank, strongest overall and
    cross-party partners, top bills."""
    s = _one_senator(senator)
    return _collect(lambda r, add: r._senator(s, None, set(), add))


@mcp.tool()
@stdout_safe
def topic_partners(senator: str, topic: str) -> str:
    """Who a senator works with on one policy area (e.g. 'agriculture', 'health',
    'Transportation and Public Works'): shared measures, top cross-party partners, their
    issue coalition (size, party mix, members, most connected) and bills in that area."""
    s, a = _one_senator(senator), _one_area(topic)
    return _collect(lambda r, add: (r._senator(s, a, set(), add), r._area(a, add, detailed=False)))


@mcp.tool()
@stdout_safe
def compare_senators(senator_a: str, senator_b: str) -> str:
    """How two senators relate: number of shared measures, co-sponsorship weight, rank on
    each other's partner list, and example measures they both worked on."""
    a, b = _one_senator(senator_a), _one_senator(senator_b)
    return _collect(lambda r, add: r._pair(a, b, add))


@mcp.tool()
@stdout_safe
def policy_area_overview(topic: str) -> str:
    """Overview of one policy area: number of measures, how many became law, share of
    strong ties that cross party lines, its issue coalitions (sizes, party mix, most
    connected members) and top sponsors."""
    a = _one_area(topic)
    return _collect(lambda r, add: r._area(a, add, detailed=True))


@mcp.tool()
@stdout_safe
def bill_lookup(bill: str) -> str:
    """Look up a Senate measure by number, e.g. 'S. 1021', 'S.Res. 229', 'S.J.Res. 38':
    title, sponsor, status, latest action, co-sponsors and congress.gov link."""
    ids = gr.Linker.bills_in(bill)
    if not ids:
        raise ValueError(f"Could not read a bill number from '{bill}'. Try 'S. 1021' or 'S.Res. 229'.")
    return _collect(lambda r, add: [r._bill(i, add) for i in ids])


@mcp.tool()
@stdout_safe
def bipartisanship_ranking() -> str:
    """Most and least bipartisan policy areas, and the senators whose co-sponsorship
    ties cross party lines the most."""
    return _collect(lambda r, add: r._overview({"bipartisan"}, None, add))


@mcp.tool()
@stdout_safe
def bloc_overview() -> str:
    """The Senate's co-sponsorship blocs (communities): name, size, party mix, most central
    members and cross-party members; plus the legislative focus groups."""
    return _collect(lambda r, add: r._overview({"community"}, None, add))


@mcp.tool()
@stdout_safe
def centrality_ranking() -> str:
    """The most central senators in the co-sponsorship network (eigenvector centrality:
    connected to other well-connected co-sponsors)."""
    return _collect(lambda r, add: r._overview({"central"}, None, add))


@mcp.tool()
@stdout_safe
def list_policy_areas() -> str:
    """List the policy area names in the graph (Congress.gov categories)."""
    return "\n".join(sorted(_rag().L.areas))



_REL = {"sponsored": "SPONSORED", "cosponsored": "COSPONSORED"}
_PARTY = {"D": "Democrat", "R": "Republican", "I": "Independent"}


@mcp.tool()
@stdout_safe
def senate_summary() -> str:
    """Senate-wide counts: how many senators are in the graph (everyone who served in the
    119th Congress, including mid-term replacements, so it can exceed 100), the party
    breakdown, and the number of Senate measures. Use for 'how many senators / bills' questions."""
    r = _rag()
    parties = r.g.run("MATCH (s:Senator) RETURN s.party AS party, count(s) AS n")
    bills = r.g.run("MATCH (b:Bill) RETURN count(b) AS n")
    total = sum(p["n"] for p in parties)
    mix = ", ".join(f"{p['n']} {_PARTY.get(p['party'], p['party'])}"
                    for p in sorted(parties, key=lambda p: -p["n"]))
    return (f"The graph has {total} senators ({mix}). This counts everyone who served in the "
            f"119th Congress, including replacements, so it is more than the 100 seats.  (source: Senator:*)\n"
            f"The graph has {bills[0]['n']} Senate measures.  (source: Bill:*)")


@mcp.tool()
@stdout_safe
def senator_ranking(metric: str = "sponsored", limit: int = 10, party: str = "",
                    lowest: bool = False) -> str:
    """Rank senators by how many Senate measures they sponsored or co-sponsored.
    metric: 'sponsored' or 'cosponsored'. limit: 1-25. party: optional 'D', 'R' or 'I'.
    lowest=True gives the least active instead of the most. Use for questions like
    'who sponsored the most bills' or 'which Republicans co-sponsored the least'."""
    m = metric.lower().replace("-", "").replace(" ", "").replace("_", "")
    if m not in _REL:
        raise ValueError("metric must be 'sponsored' or 'cosponsored'")
    limit = max(1, min(int(limit), 25))
    p = party.strip().upper()[:1]
    where = "WHERE s.party = $party" if p else ""
    order = "ASC" if lowest else "DESC"
    rows = _rag().g.run(f"""
        MATCH (s:Senator) {where}
        OPTIONAL MATCH (s)-[:{_REL[m]}]->(b:Bill)
        WITH s, count(b) AS n
        RETURN s.name AS name, s.party AS party, s.state AS state, n
        ORDER BY n {order}, name LIMIT {limit}""", party=p)
    label = "Fewest" if lowest else "Most"
    who_ = f" {_PARTY.get(p, p)}" if p else ""
    lines = [f"{i}. {x['name']} ({x['party']}-{x['state']}): {x['n']}" for i, x in enumerate(rows, 1)]
    return (f"{label} measures {m} by{who_} senators, 119th Congress:\n" + "\n".join(lines) +
            f"\n(source: Senator-[{_REL[m]}]->Bill)")


if __name__ == "__main__":
    mcp.run()          # stdio transport