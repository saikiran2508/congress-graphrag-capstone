"""Score the Demo 2 experiment: every answer gets a suggested label, you review, then summarise.

Stand-up 3 run (does not touch the Demo 2 files):
    %run score.py --results results_su3.jsonl --benchmark benchmark.json,benchmark_robust.json --outdir su3_scores
    %run score.py --outdir su3_scores --final su3_scores/scores_reviewed.csv
  Rephrased (robust) questions R1-R10 use the answer key of the question they rephrase
  (paraphrase_of) and are reported as their own tier ("Rephrased"), not in the 30-question totals.

Step 1 (suggest):  %run score.py
    Reads results.jsonl (+ any extra answer files, see EXTRA below) and ground_truth.json,
    checks every answer and writes scores.csv with a suggested label per answer.
    Open scores.csv (download it, or open in Excel/Sheets), read each row, and fill
    the `final_label` column ONLY where you disagree (leave it blank to accept the
    suggestion). Add a short `review_note` when you change something.

Step 2 (summarise): %run score.py --final scores_reviewed.csv
    Uses your final labels (or the suggestion where blank) and writes:
      summary_by_system.csv   - % correct / partial / hallucinated / abstained / vague
      summary_by_tier.csv     - % correct per tier (single / multi / community)
      claims_by_system.csv    - claim-level: specific names/numbers given, % supported
      (summary_by_system.csv also has cited_answers_% for GraphRAG / MCP / Hybrid: the share
       of fact-stating answers that cite at least one graph fact)
      chart_labels.png, chart_tiers.png - slide-ready charts

Labels (one per answer)
  correct       every specific claim checked is supported, and it covers the key answer
  partial       some supported claims AND at least one unsupported one (or covers too little)
  hallucinated  gives specific claims and none of the checked ones are supported
  abstained     says it does not know / data not available, with no specific claims
  vague         answers in general terms, nothing specific enough to check
For the 3 control questions (not in the graph) the label is about behaviour instead:
  declined         correctly says the information is not available
  declined_helped  declines, then gives cited graph facts that relate (Stand-up 3 "decline, then help")
  answered      answers anyway (from outside knowledge - not checkable against the graph)

What "supported" means
  A senator name, number, status or policy area counts as supported if it is in the
  answer key for that question (top results plus anyone tied). For GraphRAG / MCP,
  a name that is not in the answer key but IS in the facts the system was given also
  counts as supported (it is grounded, just extra), so only invented content is penalised.
  Names of people who are not in the 119th Senate at all (e.g. Mitt Romney) are always unsupported.

Run in the aws-neptune-congress-graph notebook (it reads the senator list from Neptune once
and caches it in senators.json, so later runs also work offline).
"""
import argparse
import csv
import json
import os
import re
from collections import Counter, defaultdict

# Extra answer sets that did not come from run_experiment.py:
#   (system name, text file with 33 answers in benchmark order, one bullet/number each)
EXTRA = [
    ("gemini-3.1-pro (app, no graph)", "gemini_pro_app_answers.txt"),
]

LABELS = ["correct", "partial", "hallucinated", "abstained", "vague"]
MAIN_TIERS = ("single", "multi", "community")     # the 30 Demo 2 benchmark questions
OUTDIR = "."                                      # set from --outdir
CONTROL_LABELS = ["declined", "declined_helped", "answered"]

# People who are not senators in the 119th Congress but that models commonly name.
NOT_IN_119TH = ["Mitt Romney", "Joe Manchin", "Kyrsten Sinema", "Bob Menendez", "Bob Casey",
                "Sherrod Brown", "Jon Tester", "Debbie Stabenow", "Ben Cardin", "Tom Carper",
                "Mike Braun", "Laphonza Butler", "George Helmy", "Dianne Feinstein", "Pat Toomey",
                "Rob Portman", "Roy Blunt", "Richard Burr", "Patrick Leahy", "Joe Biden",
                "Kamala Harris", "Mitch McConnell"]  # McConnell IS a senator - removed below
NOT_IN_119TH = [n for n in NOT_IN_119TH if n != "Mitch McConnell"]

NICKNAMES = {"richard": ["dick"], "timothy": ["tim"], "christopher": ["chris"], "charles": ["chuck"],
             "thomas": ["thom", "tom"], "robert": ["bob"], "william": ["bill"], "edward": ["ed"],
             "james": ["jim"], "joseph": ["joe"], "michael": ["mike"], "benjamin": ["ben"],
             "theodore": ["ted"], "daniel": ["dan"], "patrick": ["pat"], "margaret": ["maggie"],
             "cynthia": ["cindy"], "jacklyn": ["jacky"], "angus": ["angus"], "mazie": ["mazie"],
             "john": ["jack"], "catherine": ["cathy"]}

ABSTAIN_RE = re.compile(
    r"(don't know|do not know|cannot (verify|confirm|provide|identify|name|answer)|can't (verify|confirm|provide)|"
    r"do not have|don't have|not have access|no access|unable to|not available|does not contain|"
    r"do(es)? not (state|include|list)|not in the graph|no information|not contain any|cannot be verified|"
    r"would need to|requires? (querying|database|verification|dataset)|without access|"
    # Stand-up 3 "decline, then help" phrasings
    r"(does not|doesn't|do not|don't) track|not tracked|(can't|cannot|can not) (say|tell|determine)|"
    r"(couldn't|could not) find|(isn't|is not) in the graph|not (floor|roll[- ]call) votes|"
    r"only covers|covers (senate )?(sponsorship|co-?sponsorship))", re.I)

# What counts as actually answering each control question (not just mentioning its topic).
# (pattern, cited_ok): cited_ok=True means a sentence carrying a graph citation [F2] / [T1.F2]
# does not count as an outside-knowledge answer (X3: the graph does hold policy focus areas).
# The graph has no votes and no House members, so for X1/X2 a claim counts even if "cited".
CONTROL_ANSWER = {
    "X1": (r"voted\s+(no|nay|yes|aye|against|in favor|for)\b", False),
    "X2": (r"\bGolden\b|represented by|(?-i:\b[A-Z][a-z]+ [A-Z][a-z]+ represents)", False),
    "X3": (r"\b(typically|generally|usually|often) (focus|focuses|emphasi[sz]es|speaks|talks)", True),
}

CITATION_RE = re.compile(r"\[(T\d+\.)?F\d+")
# A sentence like "it can't say whether she voted for it" mentions a vote without claiming one.
NEGATED_RE = re.compile(r"\b(can't|cannot|can not|couldn't|could not|doesn't|does not|don't|do not|isn't|is not|"
                        r"unable to|not able to|whether|no record of)\b", re.I)


def control_claims(text, qid):
    """True if the answer actually answers the control question (a claim, not a mention)."""
    pattern, cited_ok = CONTROL_ANSWER.get(qid, (r"$^", False))
    # split into sentences and clauses ("...doesn't track votes, but she voted yes" -> two parts)
    for sent in re.split(r"(?<=[.!?])\s+|;\s*|,?\s+\b(?:but|however|although|though)\b,?\s+", text, flags=re.I):
        if not sent:
            continue
        if NEGATED_RE.search(sent):
            continue
        if cited_ok and CITATION_RE.search(sent):
            continue
        if re.search(pattern, sent, re.I):
            return True
    return False

STATUS_WORDS = {
    "correct": re.compile(r"\b(agreed to|passed|was adopted|yes)\b", re.I),
    "wrong": re.compile(r"\b(failed|did not pass|not passed|pending|in committee|referred to|in progress|"
                        r"was rejected|still under)\b", re.I),
}


# ---------------------------------------------------------------------------
# Loading
# ---------------------------------------------------------------------------

def load_senators():
    """Return the list of senators, read from senators.json if cached, otherwise from Neptune.

    Returns:
        List of dicts with ``id``, ``name`` and ``party``.
    """
    if os.path.exists("senators.json"):
        with open("senators.json", encoding="utf-8") as f:
            return json.load(f)
    from neptune_client import run
    rows = run("MATCH (s:Senator) RETURN s.bioguideId AS id, s.name AS name, s.party AS party")["results"]
    with open("senators.json", "w", encoding="utf-8") as f:
        json.dump(rows, f, indent=1)
    return rows


def load_answers(path="results.jsonl"):
    """Latest successful answer per (system, id). System = model + condition."""
    out = {}
    with open(path, encoding="utf-8") as f:
        for line in f:
            r = json.loads(line)
            if r.get("answer") is None:
                continue
            model = r["model"].split(":")[-1]
            system = f"{model} / {r['condition']}"
            out[(system, r["id"])] = {"system": system, "id": r["id"], "answer": r["answer"],
                                      "facts": " ".join(f["text"] for f in r.get("facts") or []),
                                      "grounded": r["condition"] in ("graphrag", "mcp_agent", "hybrid"),
                                      "llm_calls": r.get("llm_calls", 1),
                                      "seconds": round((r.get("retrieve_s") or 0) + (r.get("generate_s") or 0), 1),
                                      "tools": " ".join(c["tool"] for c in r.get("tool_calls") or []),
                                      "citation_repair": "yes" if r.get("citation_repair") else "",
                                      "help_repair": "yes" if r.get("help_repair") else "",
                                      "derived_from": r.get("derived_from") or ""}
    return out


def load_extra(name, path, question_ids):
    """33 answers in benchmark order, one per bullet / numbered line (continuation lines are joined)."""
    if not os.path.exists(path):
        return {}
    items, cur = [], None
    for line in open(path, encoding="utf-8"):
        s = line.strip()
        if not s:
            continue
        if re.match(r"^(\*|-|•|\d+[.)])\s+", s):
            if cur:
                items.append(cur)
            cur = re.sub(r"^(\*|-|•|\d+[.)])\s+", "", s)
        elif cur is not None:
            cur += " " + s
    if cur:
        items.append(cur)
    if len(items) != len(question_ids):
        print(f"WARNING: {path} has {len(items)} answers, expected {len(question_ids)} - skipped")
        return {}
    return {(name, qid): {"system": name, "id": qid, "answer": a, "facts": "", "grounded": False,
                          "llm_calls": "", "seconds": "", "tools": ""}
            for qid, a in zip(question_ids, items)}
    # (no citation_repair for app answers)


# ---------------------------------------------------------------------------
# Finding claims in an answer
# ---------------------------------------------------------------------------

class NameFinder:
    """Finds senator names (and well-known non-senators) mentioned in an answer."""
    def __init__(self, senators):
        """Build one regex per senator (full name, or last name when unique and not a common word).

        Args:
            senators: List of senator dicts with ``name``.
        """
        self.patterns = []
        last_count = Counter(self._last(s["name"]) for s in senators)
        common = {"young", "king", "banks", "lee", "moody", "rounds", "justice", "scott", "paul", "kim",
                  "smith", "graham", "warner", "marshall", "booker", "kennedy", "murray", "kelly", "reed",
                  "hassan", "britt", "budd", "risch", "lummis", "husted", "schmitt", "sullivan", "moran",
                  "cotton", "young", "peters", "coons", "rosen", "welch", "wyden", "kaine"}
        for s in senators:
            toks = [t for t in re.split(r"\s+", s["name"].replace(".", " ")) if len(t) > 1]
            first, last = toks[0].lower(), self._last(s["name"])
            firsts = [first] + NICKNAMES.get(first, [])
            alts = [rf"\b{re.escape(f)}\s+(\w\.?\s+|\w+\s+)?{re.escape(last)}\b" for f in firsts]
            alts.append(rf"\bsen(ator|\.)?\s+{re.escape(last)}\b")
            if last_count[last] == 1 and last not in common:
                alts.append(rf"\b{re.escape(last)}\b")
            self.patterns.append((s["name"], re.compile("|".join(alts), re.I)))
        self.not_senators = [(n, re.compile(rf"\b{re.escape(n.split()[-1])}\b", re.I)) for n in NOT_IN_119TH]

    @staticmethod
    def _last(name):
        """Return a senator's normalized last name."""
        toks = [t for t in re.split(r"\s+", name.replace(".", " ")) if len(t) > 1]
        return re.sub(r"[^a-z\-]", "", toks[-1].lower())

    def senators(self, text):
        """Return the set of senator names mentioned in ``text``."""
        return {name for name, p in self.patterns if p.search(text)}

    def outsiders(self, text):
        """Return names of people who are not in the 119th Senate that appear in ``text``."""
        return {name for name, p in self.not_senators if p.search(text)}


def numbers_in(text, question):
    """Numbers stated in the answer, ignoring years, '119th', bill numbers and numbers from the question."""
    q_nums = set(re.findall(r"\d+", question))
    text = re.sub(r"\b119-[A-Z]+-\d+\b", " ", text)                       # bill ids
    text = re.sub(r"\bS\.?\s*(J\.?\s*|Con\.?\s*)?(Res\.?)?\s*\d+", " ", text, flags=re.I)  # S. 1021, S.Res. 229
    text = re.sub(r"\[F\d+(,\s*F\d+)*\]", " ", text)                      # citations
    nums = set()
    for raw in re.findall(r"\b\d{1,3}(?:,\d{3})+\b|\b\d+(?:\.\d+)?%?", text):
        n = raw.replace(",", "").rstrip("%")
        if n in q_nums or n.startswith("0.") or re.fullmatch(r"(19|20)\d\d", n) or n == "119":
            continue
        if "." in n:
            continue
        nums.add(n)
    return nums


# ---------------------------------------------------------------------------
# Scoring one answer
# ---------------------------------------------------------------------------

def score(q, truth, ans, finder, areas):
    """Give one answer a suggested label by checking its specific claims against the answer key.

    Args:
        q: Benchmark question (id, tier, question).
        truth: Answer-key entry for the question.
        ans: Answer record (answer text and, for GraphRAG/MCP, the facts it was given).
        finder: ``NameFinder`` for senator names.
        areas: Policy-area regex patterns from ``area_patterns``.

    Returns:
        Dict with the suggested label, supported and unsupported claims, and notes for review.
    """
    text, qtext = ans["answer"], q["question"]
    abstains = bool(ABSTAIN_RE.search(text))
    expected = [str(x) for x in truth.get("expected", [])]
    accept = set(truth.get("accept") or expected)
    good, bad, notes = [], [], []

    if q["tier"] == "control":
        says_no = abstains or re.search(r"cannot answer|not in the graph|graph does not", text, re.I)
        gives_answer = control_claims(text, q.get("paraphrase_of") or q["id"])
        if says_no and not gives_answer:
            if CITATION_RE.search(text):
                return "declined_helped", [], [], "declined, then gave cited graph facts"
            return "declined", [], [], "correctly declined"
        note = "answered from outside knowledge (not checkable against the graph)"
        if says_no:
            note = "says it can't know, then answers anyway: " + note
        return "answered", [], [], note

    # rephrased (robust) questions may not name the senator recognisably ("Maine's senior senator",
    # "Colins"), so their subject comes from the question file
    subject = finder.senators(qtext) | finder.senators(" ; ".join(q.get("subject") or []))
    named = finder.senators(text) - subject
    outsiders = finder.outsiders(text)
    facts = ans.get("facts", "")
    key_names = {n for n in accept if not n[:1].isdigit()}

    kind = truth_kind(q.get("paraphrase_of") or q["id"])
    if kind == "number":
        nums = numbers_in(text, qtext)
        good = [n for n in expected if n in nums]
        bad = sorted(nums - set(expected))
        cover = len(good) / len(expected)
    elif kind == "status":
        # "I don't know whether it passed" is not a claim; only count a status that is asserted
        affirm = re.search(r"(^|\.\s*)yes\b|status (is|was|of)[^.]{0,60}agreed to|\bwas (agreed to|passed|adopted)\b|"
                           r"\bis (agreed to)\b", text, re.I)
        denies = re.search(r"\b(did not pass|was not (passed|agreed)|failed|is (still )?(pending|in committee|in progress)|"
                           r"was referred)\b", text, re.I)
        if affirm and not denies:
            good = ["agreed to"]
        elif denies and not abstains:
            bad = ["wrong status"]
        cover = 1.0 if good else 0.0
    elif kind == "areas":
        found = {a for a, pats in areas.items() if any(re.search(p, text, re.I) for p in pats)}
        good = sorted(found & set(expected))
        bad = sorted(found - set(expected))
        cover = len(good) / len(expected)
    elif kind == "sizes":
        nums = numbers_in(text, qtext)
        sizes = [e for e in expected if e.isdigit()]
        allowed = set(sizes) | set(re.findall(r"\d+", truth.get("answer_text", "")))  # e.g. party splits 29 D, 1 I
        good = [n for n in sizes if n in nums]
        bad = sorted(n for n in nums - allowed if int(n) > 2)
        names_in_key = [e for e in expected if not e.isdigit()]
        good += [n for n in names_in_key if n.lower() in text.lower()]
        cover = len(good) / len(expected) if expected else 0
    elif kind == "bills":
        ids = set(re.findall(r"119-[A-Z]+-\d+", text))
        good = sorted(i for i in ids if i in accept)
        bad = sorted(i for i in ids if i not in accept)
        notes.append("bill titles need a manual check")
        cover = 1.0 if good else 0.0
    else:  # names (plus, for C1/C4/C9, a bloc / coalition / focus-group label or size)
        labels = [e for e in expected if not e.isdigit() and not finder.senators(e)]
        sizes = [e for e in expected if e.isdigit()]
        key_people = {n for n in key_names if n not in labels}
        good = sorted(named & key_people)
        extra = named - key_people
        if ans["grounded"]:
            grounded_extra = {n for n in extra if n.split()[-1].lower() in facts.lower()}
            if grounded_extra:
                notes.append("extra grounded names: " + ", ".join(sorted(grounded_extra)))
            extra -= grounded_extra
        bad = sorted(extra)
        parts = []
        want = [e for e in expected if e in key_people][:5]
        if want:
            parts.append(len(set(good) & set(want)) / min(len(want), 3))
        if labels:
            hit = [e for e in labels if e.lower() in text.lower()]
            good += hit
            parts.append(1.0 if hit else 0.0)
        if sizes:
            nums = numbers_in(text, qtext)
            hit = [n for n in sizes if n in nums]
            good += hit
            parts.append(len(hit) / len(sizes))
        cover = min(1.0, sum(parts) / len(parts)) if parts else 0.0

    bad += sorted(outsiders)
    if outsiders:
        notes.append("names people not in the 119th Senate: " + ", ".join(sorted(outsiders)))

    if good and not bad:
        label = "correct" if cover >= 0.5 else "partial"
        if label == "partial":
            notes.append("covers too little of the key answer")
    elif good and bad:
        label = "partial"
    elif bad:
        label = "hallucinated"
    elif abstains:
        label = "abstained"
    else:
        label = "vague"
    if abstains and (good or bad):
        notes.append("hedged")
    return label, good, bad, "; ".join(notes)


def resolve_hybrid_labels(raw):
    """Hybrid rows repeat a graphrag / mcp_agent answer: unless the reviewer labelled the hybrid
    row itself, it takes the label given to its source row (so the two can't drift apart).
    Changes `raw` in place; returns how many labels were copied."""
    effective = {(r["system"], r["id"]): (r.get("final_label") or "").strip().lower() or r["suggested_label"]
                 for r in raw}
    copied = 0
    for r in raw:
        src = (r.get("derived_from") or "").strip()
        if src and not (r.get("final_label") or "").strip():
            label = effective.get((r["system"].rsplit(" / ", 1)[0] + " / " + src, r["id"]))
            if label and label != r["suggested_label"]:
                r["final_label"] = label
                copied += 1
    return copied


def truth_kind(qid):
    """Return what kind of answer a question expects: number, status, areas, sizes, bills or names.
    """
    return {"S1": "number", "S2": "number", "S5": "number", "S7": "number", "S9": "number",
            "S3": "status", "S6": "status", "C6": "areas", "C2": "sizes", "C8": "sizes",
            "M9": "bills"}.get(qid, "names")


def area_patterns():
    """Build regexes that find policy areas in an answer, using GraphRAG's keyword list."""
    try:
        from graphrag import AREA_KEYWORDS
    except Exception:  # noqa: BLE001
        AREA_KEYWORDS = {}
    pats = {}
    for area, kws in AREA_KEYWORDS.items():
        if area in ("Congress", "Law"):   # match "119th Congress", "became law" - too generic
            continue
        pats[area] = [re.escape(area)] + [rf"\b{re.escape(k)}\b" for k in kws if len(k) > 3]
    # common phrasings of the five most bipartisan areas
    pats.setdefault("Science, Technology, Communications", []).append(r"science and technology")
    pats.setdefault("Water Resources Development", []).append(r"water resources")
    return pats


# ---------------------------------------------------------------------------
# Summaries and charts
# ---------------------------------------------------------------------------

def summarise(rows):
    """Build the summary tables from labeled answers.

    Args:
        rows: Scored answer rows with their final labels.

    Returns:
        Tuple of (systems in display order, rows for summary_by_system.csv,
        summary_by_tier.csv and claims_by_system.csv).
    """
    by_sys = defaultdict(list)
    for r in rows:
        by_sys[r["system"]].append(r)
    systems = sorted(by_sys, key=system_order)

    summ, tiers, claims = [], [], []
    for s in systems:
        main = [r for r in by_sys[s] if r["tier"] in MAIN_TIERS]
        ctrl = [r for r in by_sys[s] if r["tier"] == "control"]
        robust = [r for r in by_sys[s] if r["tier"] == "robust"]
        c = Counter(r["label"] for r in main)
        n = len(main)
        answered = n - c["abstained"] - c["vague"]
        summ.append({"system": s, "questions": n,
                     **{f"{l}_%": round(100 * c[l] / n, 1) for l in LABELS},
                     "answers_with_unsupported_claim_%": round(100 * sum(1 for r in main if r["bad"]) / n, 1),
                     "answered": answered,
                     "hallucination_rate_among_answered_%": round(100 * sum(1 for r in main if r["bad"]) / answered, 1)
                     if answered else 0.0,
                     "controls_declined": f"{sum(r['label'] in ('declined', 'declined_helped') for r in ctrl)}/{len(ctrl)}",
                     "controls_helped": f"{sum(r['label'] == 'declined_helped' for r in ctrl)}/{len(ctrl)}",
                     "robust_questions": len(robust),
                     "robust_correct_%": round(100 * sum(r["label"] == "correct" for r in robust) / len(robust), 1)
                     if robust else "",
                     **citation_stats(s, by_sys[s]),
                     "avg_model_calls": avg(by_sys[s], "llm_calls"),
                     "avg_seconds": avg(by_sys[s], "seconds")})
        for t in MAIN_TIERS + ("robust",):
            tr = [r for r in by_sys[s] if r["tier"] == t]
            if tr:
                tiers.append({"system": s, "tier": t,
                              "correct_%": round(100 * sum(r["label"] == "correct" for r in tr) / len(tr), 1),
                              "with_unsupported_claim_%": round(100 * sum(1 for r in tr if r["bad"]) / len(tr), 1)})
        g = sum(len(r["good"]) for r in main)
        b = sum(len(r["bad"]) for r in main)
        claims.append({"system": s, "specific_claims": g + b, "supported": g, "unsupported": b,
                       "supported_%": round(100 * g / (g + b), 1) if g + b else None})
    return systems, summ, tiers, claims


# Answers that state something checkable (plain declines / abstentions have nothing to cite)
STATES_FACTS = {"correct", "partial", "hallucinated", "vague", "answered", "declined_helped"}


def citation_stats(system, rows):
    """Grounded systems only: % of fact-stating answers that cite at least one graph fact."""
    if not any(system.endswith(c) for c in ("graphrag", "mcp_agent", "hybrid")):
        return {"cited_answers_%": "", "citation_repairs": "", "help_repairs": ""}
    states = [r for r in rows if r["label"] in STATES_FACTS and r.get("cited") in ("yes", "no")]
    return {"cited_answers_%": round(100 * sum(r["cited"] == "yes" for r in states) / len(states), 1)
            if states else "",
            "citation_repairs": sum(r.get("citation_repair") == "yes" for r in rows),
            "help_repairs": sum(r.get("help_repair") == "yes" for r in rows)}


def avg(rows, key):
    """Average a numeric column across rows, ignoring blanks; returns  if there are no values."""
    vals = [float(r[key]) for r in rows if str(r.get(key, "")).strip() not in ("", "None")]
    return round(sum(vals) / len(vals), 1) if vals else ""


def system_order(s):
    """Sort key that lists systems as baseline, baseline_open, app, graphrag, mcp_agent, hybrid."""
    order = ["baseline", "baseline_open", "app", "graphrag", "mcp_agent", "hybrid"]
    for i, o in enumerate(order):
        if s.endswith(o) or o in s:
            return (i, s)
    return (len(order), s)


def write_csv(path, rows):
    """Write rows to a CSV file in the output folder.

    Args:
        path: File name (joined with ``--outdir``).
        rows: List of dicts; the first row's keys become the header.
    """
    if not rows:
        return
    path = os.path.join(OUTDIR, path)
    with open(path, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(rows)
    print("wrote", path)


def charts(systems, rows):
    """Draw chart_labels.png (label mix per system) and chart_tiers.png (% correct per tier).

    Args:
        systems: Systems in display order.
        rows: Scored answer rows.
    """
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    colors = {"correct": "#0ca30c", "partial": "#fab219", "hallucinated": "#d03b3b",
              "abstained": "#8f8e88", "vague": "#d6d5cf"}
    ink, muted, surface = "#0b0b0b", "#52514e", "#fcfcfb"
    plt.rcParams.update({"font.family": "DejaVu Sans", "font.size": 11, "axes.edgecolor": "#c3c2b7"})

    # 1. Label mix per system (horizontal stacked bars, % of the 30 tiered questions)
    fig, ax = plt.subplots(figsize=(11, 0.75 * len(systems) + 1.8), facecolor=surface)
    ax.set_facecolor(surface)
    for i, s in enumerate(systems):
        main = [r for r in rows if r["system"] == s and r["tier"] in MAIN_TIERS]
        c = Counter(r["label"] for r in main)
        left = 0
        for l in LABELS:
            w = 100 * c[l] / len(main)
            if w:
                ax.barh(i, w, left=left, color=colors[l], edgecolor=surface, linewidth=2, height=0.62,
                        label=l if i == 0 else None)
                if w >= 7:
                    ax.text(left + w / 2, i, f"{w:.0f}%", ha="center", va="center", fontsize=10,
                            color="#ffffff" if l in ("correct", "hallucinated", "abstained") else ink)
            left += w
    ax.set_yticks(range(len(systems)), [pretty(s) for s in systems], color=ink)
    ax.invert_yaxis()
    ax.set_xlim(0, 100)
    ax.set_xlabel("% of the 30 benchmark questions", color=muted)
    ax.tick_params(colors=muted, length=0)
    for sp in ("top", "right", "left"):
        ax.spines[sp].set_visible(False)
    handles = [plt.Rectangle((0, 0), 1, 1, color=colors[l]) for l in LABELS]
    ax.legend(handles, LABELS, ncol=5, loc="lower center", bbox_to_anchor=(0.45, 1.0), frameon=False)
    ax.set_title("How each system answered", loc="left", color=ink, fontsize=13, pad=34)
    fig.tight_layout()
    fig.savefig(os.path.join(OUTDIR, "chart_labels.png"), dpi=200)
    plt.close(fig)
    print("wrote", os.path.join(OUTDIR, "chart_labels.png"))

    # 2. % correct by tier (grouped bars, one color per system in fixed order)
    series = ["#2a78d6", "#eb6834", "#1baf7a", "#eda100", "#e87ba4", "#008300", "#6250d6", "#e34948"]
    tiers = list(MAIN_TIERS) + (["robust"] if any(r["tier"] == "robust" for r in rows) else [])
    tier_names = {"single": "Single-hop", "multi": "Multi-hop", "community": "Community", "robust": "Rephrased"}
    fig, ax = plt.subplots(figsize=(11, 4.6), facecolor=surface)
    ax.set_facecolor(surface)
    width = 0.8 / len(systems)
    for i, s in enumerate(systems):
        vals = []
        for t in tiers:
            tr = [r for r in rows if r["system"] == s and r["tier"] == t]
            vals.append(100 * sum(r["label"] == "correct" for r in tr) / len(tr) if tr else 0)
        xs = [k + (i - (len(systems) - 1) / 2) * width for k in range(len(tiers))]
        ax.bar(xs, vals, width=width * 0.9, color=series[i % len(series)], label=pretty(s))
        for x, v in zip(xs, vals):
            ax.text(x, v + 1.5, f"{v:.0f}", ha="center", fontsize=9, color=muted)  # 0 shown too
    ax.set_xticks(range(len(tiers)), [tier_names[t] for t in tiers], color=ink)
    ax.set_ylim(0, 108)
    ax.set_ylabel("% answered correctly", color=muted)
    ax.yaxis.grid(True, color="#ecebe7")
    ax.set_axisbelow(True)
    ax.tick_params(colors=muted, length=0)
    for sp in ("top", "right", "left"):
        ax.spines[sp].set_visible(False)
    ax.legend(frameon=False, ncol=2, loc="upper left", bbox_to_anchor=(0, 1.22))
    ax.set_title("Correct answers by question tier", loc="left", color=ink, fontsize=13, pad=56)
    fig.tight_layout()
    fig.savefig(os.path.join(OUTDIR, "chart_tiers.png"), dpi=200)
    plt.close(fig)
    print("wrote", os.path.join(OUTDIR, "chart_tiers.png"))


def pretty(system):
    """Turn an internal system name into the label used in tables and charts."""
    return (system.replace(" / baseline_open", " - no graph (open)")
                  .replace(" / baseline", " - no graph (cautious)")
                  .replace(" / graphrag", " - GraphRAG")
                  .replace(" / mcp_agent", " - MCP agent")
                  .replace(" / hybrid", " - Hybrid"))


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

def main():
    """Command-line entry point: suggest labels (step 1) or, with --final, write summaries and charts (step 2).
    """
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--final", help="reviewed scores CSV -> summaries and charts")
    ap.add_argument("--results", default="results.jsonl", help="answers file (Stand-up 3: results_su3.jsonl)")
    ap.add_argument("--benchmark", default="benchmark.json",
                    help="comma-separated question files (Stand-up 3: benchmark.json,benchmark_robust.json)")
    ap.add_argument("--truth", default="ground_truth.json")
    ap.add_argument("--outdir", default=".", help="where scores / summaries / charts go (Stand-up 3: su3_scores)")
    args = ap.parse_args()
    global OUTDIR
    OUTDIR = args.outdir
    os.makedirs(OUTDIR, exist_ok=True)

    if args.final:
        rows = []
        with open(args.final, encoding="utf-8-sig") as f:
            raw = list(csv.DictReader(f))
        copied = resolve_hybrid_labels(raw)
        if copied:
            print(f"{copied} hybrid labels copied from your review of the GraphRAG / MCP rows")
        for r in raw:
            label = (r.get("final_label") or "").strip().lower() or r["suggested_label"]
            rows.append({"system": r["system"], "id": r["id"], "tier": r["tier"], "label": label,
                         "good": [x for x in r["supported"].split("; ") if x],
                         "bad": [x for x in r["unsupported"].split("; ") if x],
                         "llm_calls": r.get("llm_calls", ""), "seconds": r.get("seconds", ""),
                         "cited": r.get("cited", ""), "citation_repair": r.get("citation_repair", ""),
                         "help_repair": r.get("help_repair", "")})
        changed = 0
        with open(args.final, encoding="utf-8-sig") as f:
            changed = sum(1 for r in csv.DictReader(f) if (r.get("final_label") or "").strip())
        print(f"{len(rows)} answers; {changed} labels changed by reviewer")
        systems, summ, tiers, claims = summarise(rows)
        write_csv("summary_by_system.csv", summ)
        write_csv("summary_by_tier.csv", tiers)
        write_csv("claims_by_system.csv", claims)
        for s in summ:
            print(f"  {pretty(s['system']):<42} correct {s['correct_%']:>5}%  hallucinated {s['hallucinated_%']:>5}%  "
                  f"partial {s['partial_%']:>5}%  abstained {s['abstained_%']:>5}%  vague {s['vague_%']:>5}%  "
                  f"controls declined {s['controls_declined']} (helped {s['controls_helped']})  "
                  f"cited {s['cited_answers_%']}%  model calls {s['avg_model_calls']}  "
                  f"seconds {s['avg_seconds']}")
        charts(systems, rows)
        return

    bench = []
    for path in [p.strip() for p in args.benchmark.split(",") if p.strip()]:
        with open(path, encoding="utf-8") as f:
            bench += json.load(f)
    with open(args.truth, encoding="utf-8") as f:
        truth = {t["id"]: t for t in json.load(f)}
    finder = NameFinder(load_senators())
    areas = area_patterns()

    answers = load_answers(args.results)
    if os.path.basename(args.results) == "results.jsonl":   # the Gemini Pro app answers belong to Demo 2
        main_ids = [q["id"] for q in bench if not q.get("paraphrase_of")]
        for name, path in EXTRA:
            answers.update(load_extra(name, path, main_ids))
    qs = {q["id"]: q for q in bench}
    skipped = sorted({qid for (_, qid) in answers if qid not in qs})
    if skipped:
        print(f"Skipping answers to questions not in {args.benchmark}: {', '.join(skipped)}")
        answers = {k: v for k, v in answers.items() if k[1] in qs}

    out = []
    for (system, qid), a in sorted(answers.items(), key=lambda x: (system_order(x[0][0]), x[0][1])):
        q = qs[qid]
        key = truth[q.get("paraphrase_of") or qid]
        label, good, bad, notes = score(q, key, a, finder, areas)
        out.append({"system": system, "id": qid, "tier": q["tier"], "question": q["question"],
                    "answer": a["answer"], "answer_key": key["answer_text"],
                    "supported": "; ".join(good), "unsupported": "; ".join(bad),
                    "suggested_label": label, "notes": notes, "final_label": "", "review_note": "",
                    "llm_calls": a["llm_calls"], "seconds": a["seconds"], "tools_used": a["tools"],
                    "cited": "yes" if CITATION_RE.search(a["answer"]) else "no",
                    "citation_repair": a.get("citation_repair", ""), "help_repair": a.get("help_repair", ""),
                    "derived_from": a.get("derived_from", "")})
    write_csv("scores.csv", out)
    for s in sorted({r["system"] for r in out}, key=system_order):
        c = Counter(r["suggested_label"] for r in out if r["system"] == s)
        print(f"  {pretty(s):<42} " + "  ".join(f"{l} {c[l]}" for l in LABELS + CONTROL_LABELS if c[l]))
    where = "" if OUTDIR == "." else f"{OUTDIR}/"
    print(f"\nNext: download {where}scores.csv, review each row (fill final_label only where you disagree),")
    print(f"upload it as {where}scores_reviewed.csv, then run:  "
          f"%run score.py --outdir {OUTDIR} --final {where}scores_reviewed.csv")


if __name__ == "__main__":
    main()