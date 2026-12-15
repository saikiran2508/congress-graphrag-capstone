"""Check that the Congress map shows exactly the same co-sponsorship data as the graph (RQ3).

Author: Aditi Reddy Doma

The website does not query Neptune directly; it reads ``senateGraph119.json``, which is
exported from Neptune by ``export_senate_graph.py``. This script compares that file with
the graph export in ``data/senate_graph.json`` and reports:

* senator and link counts,
* whether every link has the same shared-bill count and weight,
* the party split shown by the map's party filter,
* spot checks used in the paper: Klobuchar's top partners (by tie weight and by shared
  bills) and the Cramer-Hoeven pair in both directions.

Runs offline. From the repository root::

    python src/verify_map_vs_graph.py
    python src/verify_map_vs_graph.py --map path/to/senateGraph119.json --graph data/senate_graph.json
"""
import argparse
import json
import os
import sys
from collections import Counter

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DEFAULT_MAP = os.path.join(ROOT, "frontend", "src", "containers", "congressMap", "senateGraph119.json")
DEFAULT_GRAPH = os.path.join(ROOT, "data", "senate_graph.json")


def load_map(path):
    """Load the map file and return ``(senators, links)``.

    Args:
        path: Path to ``senateGraph119.json`` (compact ``s``/``e`` format).

    Returns:
        ``senators``: dict bioguideId -> {name, party, state, bills};
        ``links``: dict frozenset({idA, idB}) -> (shared, weight).
    """
    with open(path) as fh:
        d = json.load(fh)
    ids = [row[0] for row in d["s"]]
    senators = {r[0]: {"name": r[1], "party": r[2], "state": r[3], "bills": r[4]} for r in d["s"]}
    links = {frozenset((ids[a], ids[b])): (shared, round(w, 4)) for a, b, shared, w in d["e"]}
    return senators, links


def load_graph(path):
    """Load the graph export and return ``(senators, links)`` in the same shape as :func:`load_map`.

    Args:
        path: Path to ``data/senate_graph.json`` (``senators``/``edges`` format).
    """
    with open(path) as fh:
        d = json.load(fh)
    senators = {s["id"]: {k: s[k] for k in ("name", "party", "state", "bills")} for s in d["senators"]}
    links = {frozenset((e["a"], e["b"])): (e["shared"], round(e["weight"], 4)) for e in d["edges"]}
    return senators, links


def _find(senators, name_part):
    """Return the bioguide ID of the first senator whose name contains ``name_part``, or ``None``."""
    return next((i for i, s in senators.items() if name_part.lower() in s["name"].lower()), None)


def top_partners(senators, links, name_part, n=3, by="shared"):
    """Return a senator's ``n`` strongest partners.

    Args:
        senators: Senator dict from :func:`load_map` or :func:`load_graph`.
        links: Link dict from the same loader.
        name_part: Case-insensitive part of the senator's name, e.g. ``"Klobuchar"``.
        n: Number of partners to return.
        by: ``"shared"`` ranks by shared bills (as the map's partner list does);
            ``"weight"`` ranks by the normalised tie weight.

    Returns:
        List of ``(partner_name, shared)``, strongest first, or ``None`` if no senator
        matches ``name_part``.
    """
    sid = _find(senators, name_part)
    if sid is None:
        return None
    col = 0 if by == "shared" else 1
    rows = [(senators[next(iter(k - {sid}))]["name"], v[0], v[col]) for k, v in links.items() if sid in k]
    return [(name, shared) for name, shared, _ in sorted(rows, key=lambda r: -r[2])[:n]]


def shared_between(senators, links, name_a, name_b):
    """Return the number of bills two senators share, looked up in both directions.

    Returns:
        Tuple ``(a_to_b, b_to_a)``; the two values must be equal. ``None`` if either
        senator is not found.
    """
    a, b = _find(senators, name_a), _find(senators, name_b)
    if a is None or b is None:
        return None
    key = frozenset((a, b))
    forward = links.get(key, (0, 0))[0]
    backward = links.get(frozenset((b, a)), (0, 0))[0]
    return forward, backward


def compare(map_path=DEFAULT_MAP, graph_path=DEFAULT_GRAPH):
    """Compare the map file with the graph export.

    Returns:
        Dict of check name -> ``(passed, detail)``.
    """
    ms, ml = load_map(map_path)
    gs, gl = load_graph(graph_path)
    checks = {}
    checks["senator count"] = (len(ms) == len(gs), f"map {len(ms)}, graph {len(gs)}")
    checks["link count"] = (len(ml) == len(gl), f"map {len(ml)}, graph {len(gl)}")
    diff = [k for k in gl if ml.get(k) != gl[k]] + [k for k in ml if k not in gl]
    checks["every link identical"] = (not diff, f"{len(diff)} links differ")
    total_bills = sum(s["bills"] for s in ms.values()) == sum(s["bills"] for s in gs.values())
    checks["bill counts per senator"] = (total_bills and all(ms[i]["bills"] == gs[i]["bills"] for i in gs if i in ms),
                                         "per-senator bill totals")
    mp, gp = Counter(s["party"] for s in ms.values()), Counter(s["party"] for s in gs.values())
    checks["party split"] = (mp == gp, " / ".join(f"{p} {mp[p]}" for p in sorted(mp)))
    for by in ("weight", "shared"):
        mk, gk = top_partners(ms, ml, "Klobuchar", by=by), top_partners(gs, gl, "Klobuchar", by=by)
        if mk is not None:
            checks[f"Klobuchar top 3 by {by}"] = (mk == gk, ", ".join(f"{n} {c}" for n, c in mk))
    pair = shared_between(ms, ml, "Cramer", "Hoeven")
    if pair is not None:
        fwd, back = pair
        checks["Cramer-Hoeven both directions"] = (fwd == back and fwd > 0, f"{fwd} and {back}")
    return checks


def main(argv=None):
    """Command-line entry point. Exits with status 1 if any check fails."""
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--map", default=DEFAULT_MAP, help="map file (senateGraph119.json)")
    ap.add_argument("--graph", default=DEFAULT_GRAPH, help="graph export (data/senate_graph.json)")
    args = ap.parse_args(argv)
    checks = compare(args.map, args.graph)
    for name, (ok, detail) in checks.items():
        print(f"{'PASS' if ok else 'FAIL'}  {name:32s} {detail}")
    failed = [n for n, (ok, _) in checks.items() if not ok]
    print("All checks passed: the map matches the graph." if not failed else f"{len(failed)} check(s) failed.")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
