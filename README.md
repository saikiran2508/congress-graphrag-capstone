# Grounding LLM Answers in a Senate Co-Sponsorship Graph: GraphRAG, MCP and a Hybrid Router

DSCI 601/602 Capstone (Applied Data Science), Rochester Institute of Technology, Fall 2026
**Authors:** Sai Kiran Gopu, Aditi Reddy Doma | **Advisor:** Prof. Tony Harkin | **Sponsor:** iCitizen

> **About this repository:** the project was built for our sponsor, iCitizen, and the original code lives in iCitizen's private repositories (backend, frontend and data ingestion) and in a private AWS SageMaker / Neptune environment. Because we can't share those repositories, we created this separate public repository and added only the code we wrote for the capstone: graph building, GraphRAG, the MCP server and agent, the hybrid router and `/ask` API, the evaluation, the data ingestion, the sponsor-bills API and the Congress map frontend. We removed iCitizen's unrelated code, API keys and private infrastructure details (for example the Neptune endpoint and AWS account ID). The AWS resources themselves (DynamoDB tables, Neptune cluster) are private, so `data/` includes everything needed to reproduce our results without them (see Part A).

This project builds a knowledge graph of who co-sponsors legislation with whom in the 119th U.S. Senate. It then tests whether grounding an LLM in that graph stops it from making up answers.

- **Graph:** 104 senators, 6,791 Senate measures (S., S.Res., S.J.Res., S.Con.Res.), 31 policy areas, 3 co-sponsorship blocs, 114 issue coalitions and 5 legislative focus groups. It is stored in Amazon Neptune.
- **Question answering:** three systems answer questions from the graph:
  1. **GraphRAG:** links the entities in the question, runs fixed openCypher queries, and lets the LLM answer only from numbered facts that it must cite.
  2. **MCP agent:** the graph is exposed as 9 read-only Model Context Protocol tools, and Gemini chooses which tools to call.
  3. **Hybrid:** uses GraphRAG when the question links to the graph and the MCP agent when it doesn't. It is served through the `/ask` API (`src/api.py`), which was built for the iCitizen website's chatbot.
- **Evaluation (RQ2):** a 33-question benchmark (single-hop, multi-hop, community and 3 control questions the graph can't answer) with an answer key computed independently from the graph. Answers are labeled automatically (correct / partial / hallucinated / abstained / vague) and then reviewed by hand.

---

## Preliminary results (reproducible offline, see Part A)

Demo 2, 30 benchmark questions. Every system uses the same model (`gemini-3.5-flash-lite`) at temperature 0, except the Gemini 3.1 Pro app row:

| System | Correct | Partial | Hallucinated | Abstained | Vague | Controls declined |
|---|---|---|---|---|---|---|
| No graph, told to say "I don't know" | 0.0% | 3.3% | 0.0% | 96.7% | 0.0% | 3/3 |
| No graph, told to answer directly | 3.3% | 30.0% | 26.7% | 16.7% | 23.3% | 2/3 |
| Gemini 3.1 Pro app, no graph | 3.3% | 43.3% | 16.7% | 36.7% | 0.0% | 0/3 |
| **GraphRAG** | **100.0%** | 0.0% | **0.0%** | 0.0% | 0.0% | 3/3 |
| **MCP agent** | **90.0%** | 6.7% | **0.0%** | 0.0% | 3.3% | 2/3 |

Stand-up 3 adds "decline, then help" for out-of-graph questions and 10 rephrased (robust) questions:

| System | Correct (30) | Hallucinated | Controls declined / helped | Rephrased questions correct |
|---|---|---|---|---|
| GraphRAG | 100.0% | 0.0% | 3/3 / 2/3 | 0.0% |
| MCP agent | 100.0% | 0.0% | 3/3 / 1/3 | 90.0% |
| **Hybrid** | **100.0%** | **0.0%** | 3/3 / 2/3 | **90.0%** |

GraphRAG's entity linker misses rephrased questions, for example "Minnesota's senior senator" instead of "Klobuchar". That is why the hybrid hands those questions to the MCP agent.

---

## Repository layout

```
.
├── README.md               this file
├── requirements.txt        Python packages
├── .env.example            template for API keys and settings (copy to .env)
├── src/                    all Python code (see src/README.md for a per-file guide)
│   ├── neptune_client.py       signed openCypher client for Neptune
│   ├── load_senate_graph.py    Senator nodes and CO_SPONSORS_WITH links from DynamoDB
│   ├── export_senate_graph.py  Neptune graph -> senateGraph119.json for the Congress map
│   ├── verify_map_vs_graph.py  checks that the map data matches the graph (RQ3)
│   ├── build_graph_v2.py       graph, centrality, backbone, Louvain blocs (Demo 1 analysis)
│   ├── topic_communities.py    issue coalitions and legislative focus groups
│   ├── load_bills.py           Bill and PolicyArea nodes and links into Neptune
│   ├── load_analysis.py        writes blocs, centrality, coalitions and focus groups to Neptune
│   ├── graphrag.py             GraphRAG pipeline
│   ├── mcp_server.py           MCP server (9 graph tools)
│   ├── mcp_agent.py            Gemini agent that calls the MCP tools
│   ├── hybrid.py               router: GraphRAG or the MCP agent
│   ├── api.py                  /ask chatbot API (Flask) around the hybrid
│   ├── public_api.py           exposes api.py from the notebook through a Cloudflare tunnel
│   ├── build_ground_truth.py   benchmark questions and independent answer key
│   ├── run_experiment.py       runs every system on the benchmark
│   ├── score.py                labels answers, writes summary tables and charts
│   └── compare.py              compares two evaluation runs (Demo 2 vs Stand-up 3)
├── ingestion/              Congress.gov -> DynamoDB ingestion: Senate bills and current members
│   ├── bills_senate.py             Senate bills, resolutions -> Bills table (feeds the graph)
│   ├── current_reps_ingestion.py   current members -> reps table (CLI)
│   └── current_reps_lambda/        the same members ingestion as an AWS Lambda handler
├── backend/sponsor_bills/  sponsor-bills API, Flask + Serverless Framework
├── frontend/               Congress map: co-sponsorship graph view and AI chat
├── data/                   benchmark, answer key, graph export and every model answer
├── results/
│   ├── demo2/              scored answers, summary tables and charts (Demo 2)
│   └── standup3/           the same for Stand-up 3, plus the comparison with Demo 2
└── doc/                    generated HTML documentation (open doc/index.html)
```

---

## Datasets

### Source: Congress.gov API (public)
All legislative data comes from the official [Congress.gov API](https://api.congress.gov/) (v3) run by the Library of Congress. Getting the data yourself:

1. Request a free API key at <https://api.congress.gov/sign-up/>. The key arrives by email.
2. List the 119th Congress Senate measures of each type:
   ```
   https://api.congress.gov/v3/bill/119/s?api_key=YOUR_KEY&format=json&limit=250&offset=0
   https://api.congress.gov/v3/bill/119/sres?...     https://api.congress.gov/v3/bill/119/sjres?...     https://api.congress.gov/v3/bill/119/sconres?...
   ```
3. For each bill, get its details, including the sponsor and policy area, plus its co-sponsors:
   ```
   https://api.congress.gov/v3/bill/119/s/{number}?api_key=YOUR_KEY&format=json
   https://api.congress.gov/v3/bill/119/s/{number}/cosponsors?api_key=YOUR_KEY&format=json
   ```

In this project, `ingestion/bills_senate.py` loads these records into a private DynamoDB table (`Bills`), and `ingestion/current_reps_ingestion.py` loads the current members of Congress (names, photos, terms, biographies from Congress.gov and Bioguide). The loaders in `src/` read that table with `load_senate_graph.scan_bills()`. The underlying data is public, but the DynamoDB copy and the Neptune cluster are not, so the `data/` folder provides everything needed to reproduce the results without them.

### Files in `data/`
| File | What it is |
|---|---|
| `senate_graph.json` | Exported co-sponsorship graph: 104 senators (id, name, party, state, bill count) and 5,345 weighted `CO_SPONSORS_WITH` edges (`shared`, `weight`) |
| `senators.json` | Cached senator list (id, name, party) that `score.py` uses for name matching |
| `benchmark.json` | The 33 benchmark questions (id, tier, question) |
| `benchmark_robust.json` | 10 rephrased questions (R1–R10) used in Stand-up 3 |
| `ground_truth.json` | Answer key computed from the graph by separate queries (`build_ground_truth.py`) |
| `results.jsonl` | Demo 2 model answers: baseline, baseline_open, graphrag, mcp_agent (33 each) |
| `results_su3.jsonl` | Stand-up 3 model answers: graphrag, mcp_agent, hybrid |
| `gemini_pro_app_answers.txt` | The Gemini 3.1 Pro app's answers to the 33 questions (frontier-model comparison) |

---

## Installation

Requires **Python 3.10+** and git.

```bash
git clone https://github.com/saikiran2508/congress-graphrag-capstone.git
cd congress-graphrag-capstone
python -m venv .venv
source .venv/bin/activate          # Windows: .venv\Scripts\activate
pip install -r requirements.txt
```

Nothing needs compiling; every component is a Python script.

---

## Part A: Reproduce the preliminary results (offline, no AWS or API key)

Every model answer is saved in `data/`, so the scoring step that produces the tables and charts above runs anywhere. Run the commands **from the `data/` folder**: the scripts read their input files from the current directory.

```bash
cd data

# 1. Demo 2 table (all 5 systems) -> results/demo2_rerun/
mkdir -p ../results/demo2_rerun
python ../src/score.py --final ../results/demo2/scores.csv --outdir ../results/demo2_rerun

# 2. Stand-up 3 table (GraphRAG / MCP / Hybrid + rephrased questions) -> results/standup3_rerun/
mkdir -p ../results/standup3_rerun
python ../src/score.py --results results_su3.jsonl --benchmark benchmark.json,benchmark_robust.json \
       --final ../results/standup3/scores_reviewed.csv --outdir ../results/standup3_rerun

# 3. What changed between the two runs -> compare.csv, label_changes.csv
python ../src/compare.py --before ../results/demo2/scores_reviewed.csv \
                         --after  ../results/standup3/scores_reviewed.csv
```

```bash
# 4. Check that the website's map data matches the graph (RQ3), from the repository root
cd ..
python src/verify_map_vs_graph.py
```

**Expected output:** each `score.py` run prints the per-system table and writes `summary_by_system.csv`, `summary_by_tier.csv`, `claims_by_system.csv`, `chart_labels.png` and `chart_tiers.png`. The numbers match the tables above and the files saved in `results/demo2/` and `results/standup3/`. Step 4 prints a PASS line for each check (senator and link counts, every link's shared-bill count and weight, the party split 57 R / 45 D / 2 I, Klobuchar's top partners, and the Cramer-Hoeven pair in both directions) and ends with "All checks passed".

To re-run **step 1 of scoring**, where labels are suggested automatically before the hand review, run `python ../src/score.py --outdir ../results/demo2_rerun`. It uses the cached `senators.json`, so it also works offline.

### Run the tests
The 55 unit tests run offline (no AWS, Neptune or API key needed):
```bash
pip install pytest flask-cors
python -m pytest -q          # expected: 55 passed
```
GitHub Actions runs the same tests and a flake8 style check on every push (`.github/workflows/`).

---

## Part B: Full pipeline (needs AWS Neptune, the DynamoDB `Bills` table and a Gemini key)

This is how the results were produced. Neptune is only reachable from inside its VPC, so these steps ran in the SageMaker notebook attached to the cluster (`aws-neptune-congress-graph`).

**Setup**
```bash
pip install -r requirements.txt
cp .env.example .env    # then add your GEMINI_API_KEY and LLM_MODEL
export NEPTUNE_HOST=<your-cluster-endpoint>   # and AWS_REGION if not us-east-2
```
The notebook's IAM role provides the AWS credentials. Every Neptune request is signed with SigV4.

**Ingest the data from Congress.gov** (needs `CONGRESS_API_KEY` and AWS credentials with DynamoDB write access):
```bash
export CONGRESS_API_KEY=<your-key>
for t in s sres sjres sconres; do
  python ingestion/bills_senate.py --congress 119 --table Bills --bill-type $t --total 0 --full
done
python ingestion/bills_senate.py --congress 119 --table Bills --bill-type s   # later runs: incremental
python ingestion/current_reps_ingestion.py --congress 119 --table reps --total 0   # --dry-run to preview
```

**Build the graph.** Run these from `src/`. `load_bills.py` and `load_analysis.py` do a dry run unless you pass `--write`. `load_senate_graph.py` writes straight away and wipes the graph first unless you pass `--keep`.
```bash
cd src
python load_senate_graph.py          # senators and co-sponsorship links (wipes the graph unless --keep)
python load_bills.py --write         # 6,791 bills, 31 policy areas, SPONSORED/COSPONSORED/IN_POLICY_AREA
python load_analysis.py --write      # blocs, centrality, backbone, issue coalitions, focus groups
python export_senate_graph.py ../frontend/src/containers/congressMap/senateGraph119.json   # map data
```

**Ask questions**
```bash
python graphrag.py "Who does Klobuchar work with on agriculture?"     # --show-facts, --no-llm
python mcp_agent.py "Which policy areas are the most bipartisan?"
python hybrid.py "Which GOP senators does Minnesota's senior senator team up with on farm policy?"
python mcp_server.py                 # MCP server over stdio, for any MCP client
python api.py --port 5055            # /ask API: POST {"question": "..."}; GET /health
```

**Run the evaluation**
```bash
python build_ground_truth.py         # writes benchmark.json and ground_truth.json
python run_experiment.py --conditions baseline,baseline_open,graphrag,mcp_agent \
       --out results.jsonl --benchmark benchmark.json             # Demo 2
python run_experiment.py             # Stand-up 3 defaults: graphrag, mcp_agent, hybrid -> results_su3.jsonl
python score.py                      # step 1: suggested labels -> scores.csv; review by hand
python score.py --final scores_reviewed.csv                       # step 2: tables and charts
```
`run_experiment.py` saves each answer as it arrives and resumes where it stopped. On the free Gemini tier, add `--pause 10` if you get 429 or 503 errors.

---

## Website components

- **`backend/sponsor_bills/`**: Flask API, `GET /bills/sponsor/<name>`, which returns a member's sponsored bills grouped by policy area from DynamoDB. Run it locally with `pip install flask flask-cors boto3 && python sponsor_bills.py` (port 5002); it needs AWS credentials with read access to the `Bills` table. Deploy it with the Serverless Framework: `npm install && npx serverless deploy --stage dev`.
- **`frontend/`**: the map and chatbot files from the iCitizen React app (staging branch). They include the co-sponsorship graph view of the 119th Senate (`senateGraph119.json`, exported from Neptune) and the AI chat panel on each member's card. Live on staging: <https://staging.icitizen.com/congress>. See `frontend/README.md` for how to run them inside the app.

## Code documentation

The Python code is documented with docstrings (Google style); every module, class and function has one. The frontend files have JSDoc comments. The generated HTML is in **`doc/`**: open `doc/index.html` for the Python code (pdoc; the Lambda version of the members ingestion is in `doc/lambda/`) and `doc/frontend/index.html` for the frontend (JSDoc).

To regenerate it, run this from the repository root:
```bash
pip install pdoc
pdoc --docformat google -o "$PWD/doc" src/*.py ingestion/*.py backend/sponsor_bills/sponsor_bills.py   # absolute path: mcp_server.py changes directory on import
npx jsdoc frontend/src/containers/CongressMap.js frontend/src/containers/congressMap/*.js -d doc/frontend
pdoc --docformat google -o "$PWD/doc/lambda" ingestion/current_reps_lambda/current_reps_ingestion.py
```

## Notes
- **Keys:** keys go in `.env`, which `.gitignore` excludes. Never commit keys. `.env.example` shows the variables that are needed.
- **Cost:** Neptune and the SageMaker notebook are billed by the hour. Stop them when you're not using them.
- **Data scope:** the graph holds Senate co-sponsorship only. It does not track votes, speeches, bill text or House members. Questions about those are control questions, and the systems are expected to decline them.
