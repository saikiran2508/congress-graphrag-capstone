"""MCP agent: the LLM decides which graph tools to call, through a real MCP connection.

How it works
  1. Starts mcp_server.py as a subprocess and connects to it over MCP (stdio).
  2. Gives the model (LLM_MODEL from .env, temperature 0) the server's tool list.
  3. Loop: the model asks for a tool -> the MCP server runs it on Neptune -> the result
     goes back to the model -> it calls another tool or answers (max MAX_TOOL_CALLS).
  4. The answer must use only the tool results and cite them as [T1.F3]
     (= fact F3 from tool call 1). If it states facts but cites none, the model is asked
     once to add the citations (Stand-up 3; recorded as citation_repair).

In the Demo 2 experiment ask_graph is hidden (MCP_HIDE_ASK_GRAPH=1): ask_graph runs the
whole GraphRAG pipeline in one call, so an agent using it would simply BE GraphRAG.

Usage (aws-neptune-congress-graph notebook, next to mcp_server.py, graphrag.py,
neptune_client.py and .env; needs `%pip install mcp` once):
    %run mcp_agent.py "Who are Amy Klobuchar's top Republican partners on agriculture?"
    %run mcp_agent.py --with-ask-graph "..."      # also offer ask_graph
"""
import argparse
import asyncio
import concurrent.futures
import os
import re
import sys
import threading
import time

import graphrag

MAX_TOOL_CALLS = 6
HERE = os.path.dirname(os.path.abspath(__file__))

AGENT_PROMPT = """You are the iCitizen congressional assistant. You answer questions about the U.S. Senate in the 119th Congress (2025-2026) using tools over a verified co-sponsorship graph.

How to work:
- Call the tool(s) that fit the question (you may call several, at most 6 in total), then answer.
- Pass senator names as full names (e.g. "Amy Klobuchar") and topics in plain words (e.g. "agriculture").
- If the question asks for something the graph does not track (see below), still call the tool(s) for the closest related facts (e.g. the senator's profile, or the bill) before answering.

Rules for the answer:
- Use ONLY the facts returned by the tools. Do not use outside knowledge, even if you are confident.
- Each tool result's facts are labelled [T1.F2], [T2.F5], ... (tool call number . fact number). Cite them after each claim.
- The graph covers Senate sponsorship and co-sponsorship only. It does NOT contain floor votes (roll calls), speeches or public statements, full bill text, or House members and districts. If the question asks for one of these:
  1. Say in one sentence that the graph does not track it.
  2. If any fact is about the same senator, bill or policy area as the question, you MUST give the 2-3 most relevant ones with citations. Prefer facts about the specific topic or bill over general profile facts. Skip this step only if no fact relates; never pad with unrelated facts.
  3. Point only to the official source for what was asked: senate.gov roll-call votes for votes, the Congressional Record for speeches, congress.gov for bill text, house.gov for House members and districts.
  Never state a vote, position or quote that is not in the facts.
  Use this "does not track" answer ONLY for those four kinds of data. For anything else the graph may hold the answer, and a miss means retrieval did not find it (see the next rule).
  The graph DOES hold each measure's status, whether it passed or was agreed to, and whether it became law - answer those from the facts. "Floor votes" means how individual senators voted.
- If the question is about a specific senator, policy area or bill that the tools could not find, start your answer with exactly: "I couldn't find graph facts for that." Then suggest rephrasing with the senator's full name, the policy area or the bill number. If instead the question asks for something none of the tools provide (for example committee assignments, floor votes, or anything outside Senate co-sponsorship in the 119th Congress), say plainly that this data is not in the graph and briefly list what you can answer: senator profiles, rankings by bills sponsored or co-sponsored, Senate totals, policy areas, specific bills, co-sponsorship blocs and bipartisanship. Do not guess.
- Every sentence that states a fact must end with a citation.
- Only when the question does not name the senator, bill or topic directly (e.g. "Maine's senior senator", "rural subsidies") and you had to work out what it means, say so first: "Assuming you mean Susan Collins (R-ME), ..." or "Taking 'rural subsidies' as Agriculture and Food, ...". If the question names it, do not add an assumption.
- Explain graph terms in plain language: "weight" = how often two senators co-sponsor together relative to how active each is; "community" = a group of senators who co-sponsor mostly with each other; "issue coalition" = such a group within one policy area.
- Be concise: at most about 150 words, plain sentences, no headings."""


CITE_RE = re.compile(r"\[T\d+\.F\d+")
REPAIR_PROMPT = ("Rewrite your answer, adding the fact citations like [T1.F3] after each claim, "
                 "using the tool results above. Do not add, remove or change any facts or wording "
                 "beyond the citations.")


def _same_text(original: str, rewritten: str, min_ratio: float = 0.85) -> bool:
    """The rewrite, with its citations removed, must read the same as the original (facts unchanged)."""
    import difflib
    strip = lambda t: " ".join(re.sub(r"\s*\[[^\]]*\]", "", t).split()).lower()
    return difflib.SequenceMatcher(None, strip(original), strip(rewritten)).ratio() >= min_ratio


def _attr(obj, new, old):
    """MCP 2.x uses snake_case field names (input_schema, is_error); 1.x used camelCase."""
    val = getattr(obj, new, None)
    return val if val is not None else getattr(obj, old, None)


def _schema(input_schema: dict):
    """MCP tool input schema (all our tools take string arguments) -> Gemini Schema."""
    from google.genai import types
    props = (input_schema or {}).get("properties") or {}
    if not props:
        return None
    return types.Schema(
        type="OBJECT",
        properties={k: types.Schema(type="STRING", description=v.get("description") or v.get("title") or k)
                    for k, v in props.items()},
        required=list((input_schema or {}).get("required") or []))


class MCPAgent:
    """Keeps one MCP connection open (in a background thread) and answers questions through it."""

    def __init__(self, hide_ask_graph: bool = True, verbose: bool = True):
        """Start the MCP server as a subprocess and connect to it on a background event loop.

        Args:
            hide_ask_graph: Hide the general ``ask_graph`` tool so the model must pick specific tools.
            verbose: Print tool calls and progress.

        Raises:
            SystemExit: If the configured LLM provider is not Gemini.
        """
        self.llm = graphrag.LLM()
        if self.llm.provider != "gemini":
            raise SystemExit("mcp_agent.py currently supports Gemini (LLM_PROVIDER=gemini) only.")
        self.model = f"{self.llm.provider}:{self.llm.model}"
        self.hide_ask_graph = hide_ask_graph
        self.verbose = verbose
        self._loop = asyncio.new_event_loop()
        self._ready = concurrent.futures.Future()
        self._thread = threading.Thread(target=self._run_loop, daemon=True)
        self._thread.start()
        self.tool_names = self._ready.result(timeout=120)   # raises if the server failed to start

    # --- background event loop holding the MCP session -----------------------
    def _run_loop(self):
        """Background thread body: run the asyncio loop that owns the MCP session."""
        asyncio.set_event_loop(self._loop)
        self._loop.run_until_complete(self._serve())

    async def _serve(self):
        """Open the stdio MCP session, list its tools, then answer queued questions until closed."""
        from mcp import ClientSession, StdioServerParameters
        from mcp.client.stdio import stdio_client
        env = dict(os.environ)
        env["MCP_HIDE_ASK_GRAPH"] = "1" if self.hide_ask_graph else "0"
        params = StdioServerParameters(command=sys.executable, args=[os.path.join(HERE, "mcp_server.py")],
                                       env=env, cwd=HERE)
        self._queue = asyncio.Queue()
        try:
            async with stdio_client(params) as (read, write):
                async with ClientSession(read, write) as session:
                    await session.initialize()
                    tools = (await session.list_tools()).tools
                    self._session, self._tools = session, tools
                    self._ready.set_result([t.name for t in tools])
                    while True:
                        item = await self._queue.get()
                        if item is None:
                            break
                        question, fut = item
                        try:
                            fut.set_result(await self._ask(question))
                        except Exception as exc:  # noqa: BLE001
                            fut.set_exception(exc)
        except Exception as exc:  # noqa: BLE001
            if not self._ready.done():
                self._ready.set_exception(exc)
            raise

    def ask(self, question: str) -> dict:
        """Answer one question (thread-safe; blocks until the answer is ready).

        Args:
            question: The user's question.

        Returns:
            Dict with the answer, tool calls made, facts returned by the tools, number of model
            calls and seconds taken.
        """
        fut = concurrent.futures.Future()
        self._loop.call_soon_threadsafe(self._queue.put_nowait, (question, fut))
        return fut.result()

    def close(self):
        """Stop the MCP session and its background thread."""
        if self._thread.is_alive():
            self._loop.call_soon_threadsafe(self._queue.put_nowait, None)
            self._thread.join(timeout=30)

    # --- one question ---------------------------------------------------------
    def _generate(self, contents, with_tools=True):
        """One model call, with graphrag's retry logic for busy/rate-limited errors."""
        from google.genai import types
        decls = [types.FunctionDeclaration(name=t.name, description=t.description or "",
                                           parameters=_schema(_attr(t, "input_schema", "inputSchema")))
                 for t in self._tools]
        cfg = dict(system_instruction=AGENT_PROMPT, temperature=0)
        if with_tools:
            cfg.update(tools=[types.Tool(function_declarations=decls)],
                       automatic_function_calling=types.AutomaticFunctionCallingConfig(disable=True))
        config = types.GenerateContentConfig(**cfg)
        for attempt in range(1, graphrag.LLM_TRIES + 1):
            try:
                return self.llm.client.models.generate_content(model=self.llm.model, contents=contents, config=config)
            except Exception as exc:  # noqa: BLE001
                if not graphrag._retryable(exc) or attempt == graphrag.LLM_TRIES:
                    raise
                wait = 5 * 2 ** (attempt - 1)
                self._log(f"    {type(exc).__name__} ({str(exc)[:60]}) - retry {attempt} in {wait}s")
                time.sleep(wait)

    async def _ask(self, question: str) -> dict:
        """Agent loop: let Gemini call MCP tools (up to MAX_TOOL_CALLS), then produce a cited answer.

        Args:
            question: The user's question.

        Returns:
            Same dict as ``ask``.
        """
        from google.genai import types
        t0 = time.time()
        contents = [types.Content(role="user", parts=[types.Part(text=question)])]
        calls, facts, llm_calls = [], [], 0
        answer = None
        while True:
            resp = self._generate(contents, with_tools=len(calls) < MAX_TOOL_CALLS)
            llm_calls += 1
            fcs = getattr(resp, "function_calls", None) or []
            if not fcs or len(calls) >= MAX_TOOL_CALLS:
                answer = (resp.text or "").strip() if getattr(resp, "text", None) else ""
                break
            contents.append(resp.candidates[0].content)   # keeps the model's own turn (incl. thought signatures)
            parts = []
            for fc in fcs:
                if len(calls) >= MAX_TOOL_CALLS:
                    break
                n = len(calls) + 1
                args = dict(fc.args or {})
                self._log(f"  -> tool {n}: {fc.name}({', '.join(f'{k}={v!r}' for k, v in args.items())})")
                try:
                    res = await self._session.call_tool(fc.name, args)
                    text = "\n".join(c.text for c in res.content if getattr(c, "type", "") == "text")
                    ok = not _attr(res, "is_error", "isError") and not text.startswith("Error:")
                except Exception as exc:  # noqa: BLE001
                    text, ok = f"Tool error: {exc}", False
                text = re.sub(r"\[F(\d+)\]", lambda m: f"[T{n}.F{m.group(1)}]", text)
                calls.append({"n": n, "tool": fc.name, "args": args, "ok": ok, "chars": len(text)})
                facts += [{"id": m.group(1), "text": m.group(2)}
                          for m in re.finditer(r"\[(T\d+\.F\d+)\]\s*(.+)", text)]
                if not ok:
                    self._log(f"     (tool error: {text[:100]})")
                parts.append(types.Part.from_function_response(name=fc.name, response={"result": text}))
            contents.append(types.Content(role="user", parts=parts))   # Gemini expects tool results in a "user" turn
        if not answer:   # e.g. stopped at the tool limit without text: ask for the answer, no tools
            contents.append(types.Content(role="user", parts=[types.Part(
                text="Answer the question now using only the tool results above.")]))
            resp = self._generate(contents, with_tools=False)
            llm_calls += 1
            answer = (resp.text or "").strip()
        # Citation check: facts were retrieved and the answer states some, but cites none -> ask once to add them
        repaired = False
        if answer and facts and not CITE_RE.search(answer) and not graphrag.NOT_FOUND_RE.search(answer):
            self._log("  (no citations in the answer - asking the model to add them)")
            contents += [types.Content(role="model", parts=[types.Part(text=answer)]),
                         types.Content(role="user", parts=[types.Part(text=REPAIR_PROMPT)])]
            resp = self._generate(contents, with_tools=False)
            llm_calls += 1
            fixed = (resp.text or "").strip()
            if CITE_RE.search(fixed) and _same_text(answer, fixed):
                answer, repaired = fixed, True
            else:
                self._log("  (rewrite changed the wording too much or added no citations - kept the original)")
        return {"answer": answer, "tool_calls": calls, "facts": facts, "llm_calls": llm_calls,
                "citation_repair": repaired, "seconds": round(time.time() - t0, 2), "model": self.model}

    def _log(self, msg):
        """Print a message when verbose mode is on."""
        if self.verbose:
            print(msg, flush=True)


def main():
    """Command-line entry point: answer one question with the MCP agent."""
    ap = argparse.ArgumentParser(description="Answer a question with an MCP agent over the Neptune graph.")
    ap.add_argument("question", nargs="+")
    ap.add_argument("--with-ask-graph", action="store_true", help="also offer the ask_graph tool")
    args = ap.parse_args()
    agent = MCPAgent(hide_ask_graph=not args.with_ask_graph)
    try:
        print(f"Connected to MCP server: {len(agent.tool_names)} tools ({', '.join(agent.tool_names)})")
        print(f"Model: {agent.model}\n")
        r = agent.ask(" ".join(args.question))
        print(f"\nAnswer ({r['llm_calls']} model calls, {len(r['tool_calls'])} tool calls, {r['seconds']}s):\n{r['answer']}\n")
    finally:
        agent.close()


if __name__ == "__main__":
    main()