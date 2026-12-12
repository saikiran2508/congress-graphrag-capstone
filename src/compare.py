"""Demo 2 vs Stand-up 3: one before/after table per system, plus every answer whose label changed.

Usage (after both runs are scored and reviewed):
    %run compare.py --before demo2_backup/scores_reviewed.csv --after su3_scores/scores_reviewed.csv

Reads the two reviewed score files (final_label where you changed it, otherwise the suggestion).
Control questions (X1-X3) are re-labelled with the current score.py rules on BOTH sides, so
"declined" vs "declined_helped" is judged the same way for Demo 2 and Stand-up 3.

Writes (into the --after folder):
    compare.csv          - metric, system, Demo 2, Stand-up 3, change
    label_changes.csv    - questions answered by both runs whose label changed (same system)
"""
import argparse
import csv
import os
from collections import Counter, defaultdict

import score

MAIN = score.MAIN_TIERS
GROUNDED = ("graphrag", "mcp_agent", "hybrid")


def load(path):
    """Read a reviewed scores CSV and resolve each answer's final label.

    Args:
        path: Path to a scores_reviewed.csv file.

    Returns:
        List of rows with a resolved ``label``.
    """
    rows = []
    with open(path, encoding="utf-8-sig") as f:
        raw = list(csv.DictReader(f))
    score.resolve_hybrid_labels(raw)
    for r in raw:
        label = (r.get("final_label") or "").strip().lower() or r["suggested_label"]
        if r["tier"] == "control" and not (r.get("final_label") or "").strip():
            # same control rules for both runs (unless you set the label by hand)
            q = {"id": r["id"], "tier": "control", "question": r["question"]}
            label = score.score(q, {}, {"answer": r["answer"]}, None, None)[0]
        cond = r["system"].split(" / ")[-1]
        rows.append({**r, "label": label, "condition": cond})
    return rows


def metrics(rows):
    """Compute per-condition metrics (% of each label, controls declined/helped, robust % correct).

    Args:
        rows: Rows from ``load``.

    Returns:
        Dict mapping condition to its metrics.
    """
    by = defaultdict(list)
    for r in rows:
        by[r["condition"]].append(r)
    out = {}
    for cond, rs in by.items():
        main = [r for r in rs if r["tier"] in MAIN]
        ctrl = [r for r in rs if r["tier"] == "control"]
        robust = [r for r in rs if r["tier"] == "robust"]
        c = Counter(r["label"] for r in main)
        pct = lambda n, d: round(100 * n / d, 1) if d else None
        m = {f"{l} % (30 questions)": pct(c[l], len(main)) for l in score.LABELS}
        m["controls declined"] = f"{sum(r['label'] in ('declined', 'declined_helped') for r in ctrl)}/{len(ctrl)}" \
            if ctrl else None
        m["controls declined + helped"] = f"{sum(r['label'] == 'declined_helped' for r in ctrl)}/{len(ctrl)}" \
            if ctrl else None
        if cond in GROUNDED:
            states = [r for r in rs if r["label"] in score.STATES_FACTS]
            m["cited answers %"] = pct(sum(bool(score.CITATION_RE.search(r["answer"])) for r in states), len(states))
        m["rephrased correct %"] = pct(sum(r["label"] == "correct" for r in robust), len(robust)) if robust else None
        calls = [float(r["llm_calls"]) for r in rs if str(r.get("llm_calls", "")).strip() not in ("", "None")]
        m["avg model calls"] = round(sum(calls) / len(calls), 1) if calls else None
        out[cond] = m
    return out


def change(a, b):
    """Format the change between two metric values as "+1.5" (or "+1" for "n/3" counts); "" if not numeric.
    """
    try:
        if isinstance(a, str) and "/" in a:
            a, b = int(a.split("/")[0]), int(b.split("/")[0])
            return f"{b - a:+d}"
        return f"{float(b) - float(a):+.1f}"
    except (TypeError, ValueError):
        return ""


def main():
    """Command-line entry point: compare two runs and write compare.csv and label_changes.csv."""
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--before", default="demo2_backup/scores_reviewed.csv")
    ap.add_argument("--after", default="su3_scores/scores_reviewed.csv")
    args = ap.parse_args()
    before, after = load(args.before), load(args.after)
    mb, ma = metrics(before), metrics(after)
    outdir = os.path.dirname(args.after) or "."

    order = ["baseline", "baseline_open", "graphrag", "mcp_agent", "hybrid"]
    conds = [c for c in order if c in mb or c in ma] + sorted((set(mb) | set(ma)) - set(order))
    names = list(dict.fromkeys(k for m in list(mb.values()) + list(ma.values()) for k in m))
    table = []
    for cond in conds:
        for name in names:
            a = (mb.get(cond) or {}).get(name)
            b = (ma.get(cond) or {}).get(name)
            if a is None and b is None:
                continue
            table.append({"system": cond, "metric": name, "Demo 2": "" if a is None else a,
                          "Stand-up 3": "" if b is None else b,
                          "change": change(a, b) if a is not None and b is not None else ""})
    with open(os.path.join(outdir, "compare.csv"), "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=list(table[0]))
        w.writeheader()
        w.writerows(table)

    # questions answered by the same system in both runs whose label changed
    key = lambda r: (r["condition"], r["id"])
    old = {key(r): r for r in before}
    changes = [{"system": r["condition"], "id": r["id"], "question": r["question"],
                "Demo 2": old[key(r)]["label"], "Stand-up 3": r["label"],
                "Demo 2 answer": old[key(r)]["answer"], "Stand-up 3 answer": r["answer"]}
               for r in after if key(r) in old and old[key(r)]["label"] != r["label"]]
    with open(os.path.join(outdir, "label_changes.csv"), "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=["system", "id", "question", "Demo 2", "Stand-up 3",
                                          "Demo 2 answer", "Stand-up 3 answer"])
        w.writeheader()
        w.writerows(changes)

    cur = None
    for t in table:
        if t["system"] != cur:
            cur = t["system"]
            print(f"\n{cur}")
        print(f"  {t['metric']:<30} {str(t['Demo 2']):>8} -> {str(t['Stand-up 3']):<8} {t['change']}")
    print(f"\n{len(changes)} answers changed label between the runs (see label_changes.csv):")
    for c in changes:
        print(f"  {c['system']:<10} {c['id']:<4} {c['Demo 2']} -> {c['Stand-up 3']}")
    print(f"\nwrote {outdir}/compare.csv and {outdir}/label_changes.csv")


if __name__ == "__main__":
    main()