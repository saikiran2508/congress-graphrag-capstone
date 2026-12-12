"""Hybrid: GraphRAG when the question links to the graph, the MCP agent when it doesn't.

Routing (three triggers)
  1. The linker finds no senator, policy area, bill number or intent word
     -> send the question straight to the MCP agent (GraphRAG would only retrieve
        an unrelated overview).
  2. The question names a topic ("... on rural subsidies", "about ...") but the linker found
     no policy area or bill -> MCP (GraphRAG would retrieve facts without the topic).
  3. GraphRAG answers "I couldn't find graph facts for that." (retrieval missed,
     e.g. a topic phrased without keywords) -> retry the question with the MCP agent.
  Otherwise the GraphRAG answer is final. Known-missing data (votes, speeches, bill text,
  House districts) gets GraphRAG's "decline, then help" answer, which is also final.

The MCP agent is started only the first time a question needs it (it launches
mcp_server.py), so questions that GraphRAG answers stay fast and cost one model call.

Usage (aws-neptune-congress-graph notebook, next to graphrag.py, mcp_agent.py,
mcp_server.py, neptune_client.py and .env):
    %run hybrid.py "Who is Maine's senior senator closest to?"
    %run hybrid.py --serve --port 5055      # website API: POST /ask {"question": ...}

Every question/answer is appended to hybrid_log.jsonl.
"""
import argparse
import datetime as dt
import json
import re
import time

import graphrag

# "... on rural subsidies", "about crop insurance", "regarding ..." -> the question names a topic
TOPIC_RE = re.compile(r"\b(?:on|about|regarding|concerning|related to|when it comes to|in the area of)\s+"
                      r"(?:the\s+)?([a-z][a-z\-']+)((?:\s+[a-z][a-z\-']+){0,2})", re.I)
# words after "on/about" that are not a topic
NOT_TOPICS = {"bills", "bill", "measures", "measure", "legislation", "co-sponsorship", "cosponsorship",
              "sponsorship", "average", "graph", "senate", "record", "both", "each", "their", "his", "her",
              "this", "that", "it", "them", "a", "an", "which", "what", "how", "most", "many", "eigenvector",
              "centrality", "party", "parties"}


def linked_entities(linker, question: str) -> dict:
    """Return the senators, policy areas, bills and intents the linker finds in a question.

    Args:
        linker: ``graphrag.Linker`` instance.
        question: The user's question.

    Returns:
        Dict with ``senators``, ``policyAreas``, ``bills`` and ``intents``.
    """
    return {"senators": [s["name"] for s in linker.senators_in(question)],
            "policyAreas": linker.areas_in(question),
            "bills": linker.bills_in(question),
            "intents": sorted(linker.intents(question))}


def pre_route(question: str, ents: dict):
    """Route decided before any model call: an 'mcp (...)' string, or None = try GraphRAG first."""
    if not any(ents.values()):
        return "mcp (nothing linked)"
    topic = unlinked_topic(question, ents)
    if topic:
        return f"mcp (topic not linked: '{topic}')"
    return None


def final_route(graphrag_answer: str) -> str:
    """After GraphRAG answered: keep it, or retry with MCP if it found nothing."""
    if graphrag.NOT_FOUND_RE.search(graphrag_answer or ""):
        return "graphrag -> mcp (graphrag found nothing)"
    return "graphrag"


def unlinked_topic(question: str, ents: dict):
    """The topic phrase if the question names a topic the linker did not map to a policy area."""
    if ents["policyAreas"] or ents["bills"]:
        return None
    for m in TOPIC_RE.finditer(question):
        if m.group(1).lower() not in NOT_TOPICS:
            return m.group(0)
    return None


class Hybrid:
    """Hybrid router: GraphRAG when the question links to the graph, the MCP agent when it doesn't.

    Example:
        >>> h = Hybrid()
        >>> r = h.ask("Which policy areas are most bipartisan?")
        >>> r["route"], r["answer"]
    """
    def __init__(self, verbose: bool = True, log_path: str = "hybrid_log.jsonl"):
        """Create the GraphRAG pipeline; the MCP agent starts on first use.

        Args:
            verbose: Print routing and progress messages.
            log_path: JSON-lines file each question and answer is appended to; None disables logging.
        """
        self.rag = graphrag.GraphRAG(log_path=None)
        self._agent = None
        self.verbose = verbose
        self.log_path = log_path

    @property
    def agent(self):
        """The MCP agent, started the first time a question is routed to it."""
        if self._agent is None:
            from mcp_agent import MCPAgent
            self._log("Starting MCP agent (first question that needs it)...")
            self._agent = MCPAgent(hide_ask_graph=True, verbose=self.verbose)
        return self._agent

    def linked(self, question: str) -> dict:
        """Return the entities the GraphRAG linker finds in a question (see ``linked_entities``)."""
        return linked_entities(self.rag.retriever.L, question)

    def ask(self, question: str) -> dict:
        """Route and answer one question.

        Tries a route from the linked entities first; if none is chosen, runs GraphRAG and falls
        back to the MCP agent when GraphRAG finds no graph facts.

        Args:
            question: The user's question.

        Returns:
            Dict with the question, answer, ``route`` taken, facts, linked entities and seconds taken.
        """
        t0 = time.time()
        ents = self.linked(question)
        rag_result = None
        route = pre_route(question, ents)
        if route is None:
            rag_result = self.rag.ask(question)
            route = final_route(rag_result["answer"])
        self._log(f"Route: {route}")

        if route == "graphrag":
            out = {"answer": rag_result["answer"], "facts": rag_result["facts"],
                   "cypher": rag_result["cypher"], "tool_calls": [], "llm_calls": 1}
        else:
            m = self.agent.ask(question)
            out = {"answer": m["answer"], "facts": m["facts"], "cypher": rag_result["cypher"] if rag_result else [],
                   "tool_calls": m["tool_calls"], "llm_calls": m["llm_calls"] + (1 if rag_result else 0),
                   "citation_repair": m.get("citation_repair", False),
                   "graphrag_answer": rag_result["answer"] if rag_result else None}

        out = {"question": question, **out, "route": route, "entities": ents,
               "seconds": round(time.time() - t0, 2), "model": self.rag.llm and
               f"{self.rag.llm.provider}:{self.rag.llm.model}",
               "timestamp": dt.datetime.now().isoformat(timespec="seconds")}
        if self.log_path:
            with open(self.log_path, "a", encoding="utf-8") as f:
                f.write(json.dumps(out) + "\n")
        return out

    def close(self):
        """Stop the MCP agent (if started) and close the graph connection."""
        if self._agent is not None:
            self._agent.close()
        self.rag.close()

    def _log(self, msg):
        """Print a message when verbose mode is on."""
        if self.verbose:
            print(msg, flush=True)


def serve(h: Hybrid, port: int) -> None:
    """Run a small Flask server with a POST /ask endpoint (development use).

    Args:
        h: Hybrid instance that answers the questions.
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
        """Handle POST /ask with JSON ``{"question": "..."}`` and return the routed answer."""
        if request.method == "OPTIONS":
            return "", 204
        q = (request.get_json(silent=True) or {}).get("question", "").strip()
        if not q:
            return jsonify({"error": "question is required"}), 400
        r = h.ask(q)
        return jsonify({k: r[k] for k in ("question", "answer", "route", "facts", "entities", "seconds")})

    print(f"Hybrid API on http://localhost:{port}/ask")
    app.run(port=port, threaded=False)   # one question at a time: the graph client and MCP session are shared


def main():
    """Command-line entry point: answer a question, or start the server with --serve."""
    ap = argparse.ArgumentParser(description="GraphRAG when the question links, the MCP agent when it doesn't.")
    ap.add_argument("question", nargs="*")
    ap.add_argument("--serve", action="store_true")
    ap.add_argument("--port", type=int, default=5055)
    args = ap.parse_args()
    h = Hybrid()
    try:
        if args.serve:
            serve(h, args.port)
        elif args.question:
            r = h.ask(" ".join(args.question))
            print(f"\nAnswer ({r['route']}; {r['llm_calls']} model calls, {r['seconds']}s):\n{r['answer']}\n")
        else:
            print("Hybrid ready. Ctrl+C to quit.")
            while True:
                q = input("\n> ").strip()
                if q:
                    r = h.ask(q)
                    print(f"\nAnswer ({r['route']}):\n{r['answer']}")
    except (KeyboardInterrupt, EOFError):
        pass
    finally:
        h.close()


if __name__ == "__main__":
    main()