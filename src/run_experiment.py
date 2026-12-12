"""Demo 2 experiment: the same LLM answers every benchmark question four ways.

  baseline       - question only, told to say "I don't know" if unsure (cautious)
  baseline_open  - question only, no "I don't know" instruction (classic closed-book:
                   measures how much the model makes up when it does answer)
  graphrag       - question + numbered facts retrieved from the Neptune graph (fixed pipeline)
  mcp_agent      - the model chooses graph tools itself through the MCP server (mcp_agent.py)
  hybrid         - (Stand-up 3) GraphRAG when the question links to the graph, the MCP agent
                   when it doesn't (hybrid.py routing). Costs NO extra model calls: it routes
                   each question and reuses this run's graphrag / mcp_agent answer, so the
                   three systems are compared on exactly the same answers.

Everything else is identical: same model, temperature 0, same role, same
plain-language definitions of graph terms, same length limit. So the
differences between answers come from the facts (and, for the two baselines,
from whether abstaining is encouraged).

Output: results_su3.jsonl (Stand-up 3 default; --out to change; Demo 2's results.jsonl
is never touched) - one line per (question, condition, model), written the
moment each answer arrives. Re-running skips answers already saved FOR THE
CURRENT MODEL AND CURRENT PROMPT (prompt_version), so if the run stops (daily limit, disconnect) just run it again
and it continues; answers from a different model are never mixed in.

Usage (aws-neptune-congress-graph notebook, next to graphrag.py, neptune_client.py,
benchmark.json and the .env with GEMINI_API_KEY / LLM_MODEL):
    %run run_experiment.py --dry-run                             # routes only, no model calls
    %run run_experiment.py --only S1,R1                          # try two questions first
    %run run_experiment.py                                       # 33 + 10 rephrased questions x
                                                                 #   graphrag, mcp_agent, hybrid
    %run run_experiment.py --conditions mcp_agent --pause 10     # only the MCP agent
    %run run_experiment.py --redo X1                             # ask X1 again (replaces its saved answers)
    %run run_experiment.py --redo all                            # ask every question again (after a prompt change)
    %run run_experiment.py --conditions baseline,baseline_open --out results.jsonl --benchmark benchmark.json
                                                                 # (the Demo 2 baselines, if ever needed)
"""
import argparse
import datetime as dt
import json
import os
import time

import graphrag
from graphrag import GraphRAG, LLM, SYSTEM_PROMPT, build_prompt

RESULTS = "results_su3.jsonl"   # set from --out in main()
BENCHMARKS = "benchmark.json,benchmark_robust.json"
PAUSE_S = 4  # pause between model calls, to stay under free-tier rate limits

# Same role, terms and length rule as the GraphRAG prompt; only the source of facts differs.
BASELINE_PROMPT = """You are the iCitizen congressional assistant. You answer questions about the U.S. Senate in the 119th Congress (2025-2026).

Rules:
- Answer from your own knowledge.
- If you are not sure of a specific fact (a name, number, date or status), say that you don't know rather than guessing.
- Explain graph terms in plain language: "weight" = how often two senators co-sponsor together relative to how active each is; "community" = a group of senators who co-sponsor mostly with each other; "issue coalition" = such a group within one policy area.
- Be concise: at most about 150 words, plain sentences, no headings."""

# Identical to BASELINE_PROMPT except the "say you don't know" rule is replaced by "answer directly".
BASELINE_OPEN_PROMPT = """You are the iCitizen congressional assistant. You answer questions about the U.S. Senate in the 119th Congress (2025-2026).

Rules:
- Answer from your own knowledge.
- Answer the question directly and specifically.
- Explain graph terms in plain language: "weight" = how often two senators co-sponsor together relative to how active each is; "community" = a group of senators who co-sponsor mostly with each other; "issue coalition" = such a group within one policy area.
- Be concise: at most about 150 words, plain sentences, no headings."""

CONDITIONS = ("baseline", "baseline_open", "graphrag", "mcp_agent", "hybrid")


def prompt_versions() -> dict:
    """Short fingerprint of each condition's prompt. An answer saved under an older prompt is
    treated as missing and asked again, so after a prompt change a plain run re-asks only what
    is stale - and still resumes correctly if it stops."""
    import hashlib
    from mcp_agent import AGENT_PROMPT
    fp = lambda *parts: hashlib.sha1("\n".join(parts).encode()).hexdigest()[:8]
    return {"baseline": fp(BASELINE_PROMPT), "baseline_open": fp(BASELINE_OPEN_PROMPT),
            "graphrag": fp(SYSTEM_PROMPT, graphrag.HELP_PROMPT),
            "mcp_agent": fp(AGENT_PROMPT, __import__("mcp_agent").REPAIR_PROMPT)}
DEFAULT_CONDITIONS = "graphrag,mcp_agent,hybrid"   # Stand-up 3: baseline prompts did not change
# mcp_agent - the model picks graph tools itself through the MCP server (see mcp_agent.py)


def call_model(llm: LLM, system: str, prompt: str) -> str:
    """One model call with the given system prompt, using graphrag's retry/time-limit logic."""
    def once():
        """Make one model call with the given system prompt (OpenAI or Gemini) and return the text.
        """
        if llm.provider == "openai":
            r = llm.client.chat.completions.create(
                model=llm.model, temperature=0,
                messages=[{"role": "system", "content": system}, {"role": "user", "content": prompt}])
            return (r.choices[0].message.content or "").strip()
        from google.genai import types
        r = llm.client.models.generate_content(
            model=llm.model, contents=prompt,
            config=types.GenerateContentConfig(system_instruction=system, temperature=0))
        return (r.text or "").strip()

    for attempt in range(1, graphrag.LLM_TRIES + 1):
        try:
            return once()
        except Exception as exc:  # noqa: BLE001
            if not graphrag._retryable(exc) or attempt == graphrag.LLM_TRIES:
                raise
            wait = 5 * 2 ** (attempt - 1)
            print(f"    {type(exc).__name__} ({str(exc)[:60]}) - retry {attempt}/{graphrag.LLM_TRIES - 1} in {wait}s",
                  flush=True)
            time.sleep(wait)


def load_saved(model: str, current_only: bool = True) -> dict:
    """Latest successful answer per (id, condition) for THIS model only (and, for asked
    conditions, only answers made with the current prompt)."""
    versions = prompt_versions() if current_only else {}
    saved = {}
    if os.path.exists(RESULTS):
        with open(RESULTS, encoding="utf-8") as f:
            for line in f:
                r = json.loads(line)
                if r.get("answer") is not None and r.get("model") == model:
                    want = versions.get(r["condition"])
                    if want and r.get("prompt_version") != want:
                        continue
                    saved[(r["id"], r["condition"])] = r
    return saved


def save(row: dict) -> None:
    """Append one answer row to the results file (JSON lines), so a stopped run can resume.

    Args:
        row: Answer record (question id, tier, condition, model, answer, timing, ...).
    """
    with open(RESULTS, "a", encoding="utf-8") as f:
        f.write(json.dumps(row) + "\n")


def main():
    """Command-line entry point: work out which answers are still missing and ask for them."""
    global RESULTS
    ap = argparse.ArgumentParser(description="Baseline vs GraphRAG on the Demo 2 benchmark.")
    ap.add_argument("--only", help="comma-separated question ids, e.g. S1,M1")
    ap.add_argument("--pause", type=float, default=PAUSE_S)
    ap.add_argument("--conditions", default=DEFAULT_CONDITIONS,
                    help=f"comma-separated subset of {CONDITIONS} (default: {DEFAULT_CONDITIONS})")
    ap.add_argument("--out", default=RESULTS, help="answers file (default results_su3.jsonl)")
    ap.add_argument("--benchmark", default=BENCHMARKS, help="comma-separated question files")
    ap.add_argument("--dry-run", action="store_true", help="show linked entities and hybrid routes; no model calls")
    ap.add_argument("--redo", help="question ids to ask again even if already answered, e.g. X1,S6 - or 'all'")
    args = ap.parse_args()
    RESULTS = args.out
    conditions = [c.strip() for c in args.conditions.split(",") if c.strip()]
    unknown = [c for c in conditions if c not in CONDITIONS]
    if unknown:
        raise SystemExit(f"Unknown condition(s) {unknown}; choose from {CONDITIONS}")

    questions = []
    for path in [p.strip() for p in args.benchmark.split(",") if p.strip()]:
        with open(path, encoding="utf-8") as f:
            questions += json.load(f)
    if args.only:
        keep = {x.strip() for x in args.only.split(",")}
        questions = [q for q in questions if q["id"] in keep]

    rag = GraphRAG(use_llm=False, log_path=None)   # retrieval only; the model is called below
    if args.dry_run:
        dry_run(questions, rag)
        return
    llm = LLM()
    model = f"{llm.provider}:{llm.model}"
    done = load_saved(model)
    if args.redo:
        redo = {x.strip() for x in args.redo.split(",")}
        if "all" in {x.lower() for x in redo}:
            redo = {q["id"] for q in questions}
        done = {k: v for k, v in done.items() if k[0] not in redo}
    todo = [(q, c) for q in questions for c in conditions if c != "hybrid" and (q["id"], c) not in done]
    print(f"Model: {model} | {len(questions)} questions x {len(conditions)} conditions ({', '.join(conditions)}) | "
          f"{len(todo)} answers to get (hybrid is derived, no model calls) | writing to {RESULTS}\n")

    try:
        run_todo(todo, rag, llm, model, args.pause)
    finally:
        if "a" in AGENT:
            AGENT.pop("a").close()     # stop the MCP server
    if "hybrid" in conditions:
        derive_hybrid(questions, rag, model)
    summarize(questions, conditions, model)


def dry_run(questions, rag):
    """Linked entities and the hybrid route each question would take (no model calls)."""
    import hybrid
    counts = {}
    for q in questions:
        ents = hybrid.linked_entities(rag.retriever.L, q["question"])
        route = hybrid.pre_route(q["question"], ents) or "graphrag (-> mcp if it finds nothing)"
        counts[route.split(" (")[0]] = counts.get(route.split(" (")[0], 0) + 1
        short = {k: v for k, v in ents.items() if v}
        print(f"{q['id']:<4} {route:<45} {short}\n     {q['question']}")
    print("\nRoutes:", ", ".join(f"{k} {v}" for k, v in counts.items()))


def derive_hybrid(questions, rag, model):
    """Hybrid = route each question (hybrid.py rules) and reuse this run's graphrag / mcp_agent answer."""
    import hybrid
    saved = load_saved(model)
    made, missing = 0, []
    for q in questions:
        ents = hybrid.linked_entities(rag.retriever.L, q["question"])
        route = hybrid.pre_route(q["question"], ents)
        g = saved.get((q["id"], "graphrag"))
        m = saved.get((q["id"], "mcp_agent"))
        if route is None:
            if g is None:
                missing.append(q["id"])
                continue
            route = hybrid.final_route(g["answer"])
        src = g if route == "graphrag" else m
        if src is None:
            missing.append(q["id"])
            continue
        tried_graphrag = route.startswith("graphrag")
        calls = (g.get("llm_calls", 1) if tried_graphrag else 0) + (0 if route == "graphrag" else m.get("llm_calls", 1))
        secs = ((g.get("retrieve_s") or 0) + (g.get("generate_s") or 0) if tried_graphrag else 0) + \
               (0 if route == "graphrag" else m.get("generate_s") or 0)
        row = {k: q[k] for k in ("id", "tier", "question")}
        row.update(condition="hybrid", model=model, temperature=0, route=route, entities=ents,
                   answer=src["answer"], facts=src.get("facts") or [], n_facts=len(src.get("facts") or []),
                   tool_calls=src.get("tool_calls") or [], llm_calls=calls, generate_s=round(secs, 2),
                   citation_repair=bool(src.get("citation_repair")), help_repair=bool(src.get("help_repair")),
                   derived_from=src["condition"],
                   graphrag_answer=g["answer"] if (g and route.startswith("graphrag -> ")) else None,
                   paraphrase_of=q.get("paraphrase_of"),
                   timestamp=dt.datetime.now().isoformat(timespec="seconds"))
        save(row)
        made += 1
    print(f"\nHybrid: {made} answers derived from this run's graphrag / mcp_agent answers"
          + (f"; waiting on {len(missing)} missing answers ({', '.join(missing)})" if missing else ""))


AGENT = {}


def get_agent():
    """Start the MCP server + agent once, on first use."""
    if "a" not in AGENT:
        from mcp_agent import MCPAgent
        AGENT["a"] = MCPAgent(hide_ask_graph=True, verbose=True)
        print(f"MCP server connected: {len(AGENT['a'].tool_names)} tools\n", flush=True)
    return AGENT["a"]


def run_todo(todo, rag, llm, model, pause):
    """Ask every (question, condition) pair that is still missing and save each answer.

    Args:
        todo: List of (question dict, condition) pairs.
        rag: GraphRAG instance (used for the graphrag and hybrid conditions).
        llm: LLM client used for the baseline conditions.
        model: Model label stored with every answer.
        pause: Seconds to wait between calls (helps with free-tier rate limits).
    """
    for i, (q, cond) in enumerate(todo, 1):
        row = {"id": q["id"], "tier": q["tier"], "condition": cond, "question": q["question"],
               "model": model, "temperature": 0, "paraphrase_of": q.get("paraphrase_of"),
               "prompt_version": prompt_versions().get(cond)}
        t0 = time.time()
        try:
            if cond == "mcp_agent":
                r = get_agent().ask(q["question"])
                row.update(answer=r["answer"], facts=r["facts"], n_facts=len(r["facts"]),
                           tool_calls=r["tool_calls"], llm_calls=r["llm_calls"], generate_s=r["seconds"],
                           citation_repair=r.get("citation_repair", False))
            else:
                if cond == "graphrag":
                    ctx = rag.retriever.retrieve(q["question"])
                    row.update(facts=ctx["facts"], n_facts=len(ctx["facts"]), entities=ctx["entities"])
                    row["retrieve_s"] = round(time.time() - t0, 2)
                    system, prompt = SYSTEM_PROMPT, build_prompt(q["question"], ctx["facts"])
                elif cond == "baseline_open":
                    system, prompt = BASELINE_OPEN_PROMPT, f"Question: {q['question']}"
                else:
                    system, prompt = BASELINE_PROMPT, f"Question: {q['question']}"
                t1 = time.time()
                row["answer"] = call_model(llm, system, prompt)
                row["llm_calls"] = 1
                if cond == "graphrag":   # Stand-up 3 help check (same as graphrag.GraphRAG.ask)
                    row["answer"], row["help_repair"] = graphrag.help_repair(
                        lambda s, p: call_model(llm, s, p), q["question"], ctx["facts"], row["answer"])
                    row["llm_calls"] += int(graphrag.needs_help(row["answer"], ctx["facts"]) or row["help_repair"])
                row["generate_s"] = round(time.time() - t1, 2)
        except Exception as exc:  # noqa: BLE001 - record and move on; a re-run retries it
            row["answer"] = None
            row["error"] = f"{type(exc).__name__}: {str(exc)[:300]}"
        row["timestamp"] = dt.datetime.now().isoformat(timespec="seconds")
        save(row)

        status = "ERROR " + row["error"][:60] if row["answer"] is None else (row["answer"][:90].replace("\n", " ") + "...")
        print(f"[{i}/{len(todo)}] {q['id']:<4} {cond:<13} {status}", flush=True)
        if i < len(todo):
            time.sleep(pause)


def summarize(questions, conditions, model):
    """Summary for the current model, the questions and the conditions in this run."""
    ids = {q["id"] for q in questions}
    rows = {k: v for k, v in load_saved(model).items() if k[0] in ids and k[1] in conditions}
    missing = [(q["id"], c) for q in questions for c in conditions if (q["id"], c) not in rows]
    print(f"\nSaved answers for {model}: {len(rows)} of {len(questions) * len(conditions)}")
    for cond in conditions:
        rs = [r for r in rows.values() if r["condition"] == cond]
        if rs:
            avg = sum(r.get("generate_s", 0) for r in rs) / len(rs)
            calls = sum(r.get("llm_calls", 1) for r in rs) / len(rs)
            print(f"  {cond:<13} {len(rs):>3} answers, avg {avg:.1f}s and {calls:.1f} model calls per answer")
    if missing:
        print(f"{len(missing)} answer(s) still missing - run this cell again to retry them.")
    else:
        print("All done. Next: scoring.")


if __name__ == "__main__":
    main()