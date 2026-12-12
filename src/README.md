# Senate co-sponsorship graph on AWS Neptune: GraphRAG, MCP and Demo 2 evaluation

> Per-file guide written for the SageMaker notebook (`%run script.py`). From a terminal, use `python script.py` instead. To reproduce the results without AWS, see Part A of the main README.

This folder holds the code that builds the full iCitizen Senate co-sponsorship graph in **Amazon Neptune** and answers questions over it with an LLM. The graph covers senators, bills, policy areas, blocs, issue coalitions and focus groups. The code also measures, for RQ2, whether grounding the LLM in the graph reduces hallucination.

DSCI 602 (Applied Data Science II), RIT, Fall 2026. Authors: Aditi Reddy Doma and Sai Kiran Gopu. Advisor: Prof. Tony Harkin. Sponsor: iCitizen.

---

## Where it runs

Neptune can only be reached from inside its VPC, so **every script runs in the SageMaker notebook `aws-neptune-congress-graph`** (JupyterLab, folder `/home/ec2-user/SageMaker`). Run each script in a notebook cell with `%run <script>.py`. Every script uses Aditi's `neptune_client.py`, which signs openCypher requests over HTTPS with IAM (SigV4).

**Setup (once):**
```python
%pip install google-genai python-dotenv networkx scikit-learn mcp
```
Create a `.env` file in the same folder. Never commit it or paste it anywhere:
```
GEMINI_API_KEY=...            # your own Google AI Studio key
LLM_MODEL=gemini-3.5-flash-lite
```
JupyterLab blocks uploading dot-files, so write `.env` from a notebook cell with `getpass`.

---

## Files

### Already in the repo (used as they are)
| File | What it is |
|---|---|
| `neptune_client.py` | Aditi's Neptune connection: `run(query, params)` and `run_retry(...)`. Every other script goes through it. |
| `load_senate_graph.py` | Aditi's loader for Senator nodes and `CO_SPONSORS_WITH` links from DynamoDB. |
| `build_graph_v2.py`, `topic_communities.py` | The Demo 1 analysis functions: blocs, centrality, backbone, issue coalitions, focus groups. `load_analysis.py` imports them and writes the results to Neptune. |

### 1. Building the graph
| File | What it does | Run |
|---|---|---|
| `load_bills.py` | Adds 6,791 `Bill` nodes, 31 `PolicyArea` nodes, and the `SPONSORED`, `COSPONSORED {date, original}` and `IN_POLICY_AREA` links. It also **fixes the Demo 1 status bug**: 415 resolutions agreed to by unanimous consent were labeled "In Progress" and are now "Agreed To". The original value is kept in `statusRaw`. | `%run load_bills.py` (dry run)<br>`%run load_bills.py --write` |
| `load_analysis.py` | Runs the Demo 1 analysis on the same data and writes the results to Neptune: the 3 blocs (52/30/19), centrality scores, backbone ties, 114 issue coalitions and 5 focus groups. In dry-run mode it compares the results with Demo 1; every check matched (ARI 0.977, modularity 0.5102). | `%run load_analysis.py` (dry run)<br>`%run load_analysis.py --write` |

Both loaders use `MERGE` only, so running them twice is safe. They add data to Aditi's senator graph and never delete it. The one exception: `load_analysis.py` re-creates its own Community, IssueCoalition and FocusGroup nodes on each run. **Never run `DETACH DELETE` on the whole graph.**

### 2. Answering questions
| File | What it does | Run |
|---|---|---|
| `graphrag.py` | The GraphRAG pipeline, ported from Neo4j to Neptune. It works in four steps: (1) link the senators, topics and bill numbers named in the question; (2) run fixed openCypher queries (the LLM never writes queries); (3) turn the results into numbered facts `[F1]`, `[F2]`…; (4) the LLM answers **only from those facts** and cites them. It includes retry and timeout handling for busy or rate-limited model errors. | `%run graphrag.py "Who does Klobuchar work with on agriculture?"`<br>`--no-llm` gives retrieval only<br>`--show-facts` prints the facts |
| `mcp_server.py` | An **MCP server** that exposes the graph as 9 read-only tools: `senator_profile`, `topic_partners`, `compare_senators`, `policy_area_overview`, `bill_lookup`, `bipartisanship_ranking`, `bloc_overview`, `centrality_ranking`, `list_policy_areas`. A tenth tool, `ask_graph`, is hidden when `MCP_HIDE_ASK_GRAPH=1`. Any MCP client can use it, including Claude Desktop, VS Code or the agent below. | started automatically by `mcp_agent.py` |
| `mcp_agent.py` | An **MCP agent**: Gemini chooses which tools to call through function calling (at most 6 calls) and answers from the tool results, citing them as `[T1.F3]`. | `%run mcp_agent.py "your question"` |

### 3. Demo 2 evaluation (RQ2)
| File | What it does | Run |
|---|---|---|
| `build_ground_truth.py` | Builds the benchmark of **33 questions**: 10 single-hop, 10 multi-hop, 10 community and 3 control questions the graph can't answer. Writes `benchmark.json` (questions only) and `ground_truth.json` (the answer key). The answer key comes from separate queries that take a different route through the graph than GraphRAG does, so it doesn't just repeat what GraphRAG retrieves. | `%run build_ground_truth.py` |
| `run_experiment.py` | Asks the same model each question under 4 conditions: `baseline` (told to say "I don't know"), `baseline_open` (told to answer directly), `graphrag`, and `mcp_agent`. Same model, temperature 0, same rules. Every answer is saved to `results.jsonl` as soon as it arrives. If you run it again, it continues from where it stopped, for the current model only. | `%run run_experiment.py --only S1,M1` (test)<br>`%run run_experiment.py`<br>`--conditions mcp_agent --pause 10` |
| `score.py` | Labels every answer automatically (correct / partial / hallucinated / abstained / vague; for the controls, declined / answered) by checking its names, numbers and statuses against the answer key. It also scores the Gemini 3.1 Pro app answers. Writes `scores.csv` for review by hand; then `--final` writes summary tables and charts. | `%run score.py`<br>`%run score.py --final scores.csv` |
| `gemini_pro_app_answers.txt` (in `data/`), `gemini_pro_websearch_answers.txt` (not included in this repo) | The 33 answers from the Gemini 3.1 Pro app, without and with web search, given the questions only (no answer key). These are the frontier-model comparison. | read by `score.py` |

### Generated outputs (created in the notebook; not code)
`benchmark.json`, `ground_truth.json`, `results.jsonl`, `scores.csv`, `summary_by_system.csv`, `summary_by_tier.csv`, `claims_by_system.csv`, `chart_labels.png`, `chart_tiers.png`, `senators.json` (cached senator list used by `score.py`).

---

## Graph model

```
(:Senator)-[:CO_SPONSORS_WITH {shared, weight, backbone}]-(:Senator)
(:Senator)-[:SPONSORED]->(:Bill)-[:IN_POLICY_AREA]->(:PolicyArea)
(:Senator)-[:COSPONSORED {date, original}]->(:Bill)
(:Senator)-[:MEMBER_OF]->(:Community)                       3 blocs
(:Senator)-[:IN_COALITION]->(:IssueCoalition)-[:ABOUT]->(:PolicyArea)   114 coalitions
(:Senator)-[:IN_FOCUS_GROUP]->(:FocusGroup)                 5 focus groups
```
Neptune can't store lists, so list values (`mostCentral`, `crossParty`, `leaders`, `topAreas`) are saved as text joined with `"; "`. `graphrag.py` splits them back into lists.

---

## Order to run everything from scratch
1. `load_bills.py --write`
2. `load_analysis.py --write`
3. `graphrag.py "test question"` to check that the pipeline works
4. `build_ground_truth.py`
5. `run_experiment.py`
6. `score.py`, then review `scores.csv` by hand, then `score.py --final scores.csv`

## Demo 2 result (automatic labels, before review by hand)
On 30 benchmark questions, GraphRAG got **100% correct with 0% hallucination**, and the MCP agent got **90% correct with 0% hallucination**. The same model without the graph either refused or made up names and numbers. Gemini 3.1 Pro with web search handled lookups but answered **0 of 20** relationship questions.

## Notes
- **Keys:** use only your own Gemini key, kept in `.env`. Don't use the company keys from the backend `.env` without Prof. Harkin's approval.
- **Model limits:** the free Gemini tier has rate limits. If you get 429 or 503 errors, run the script again (it resumes) or add `--pause 10`.
- **Cost:** stop the notebook instance when you're not using it.
