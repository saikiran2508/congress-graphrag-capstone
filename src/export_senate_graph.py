"""Export the Neptune senator graph to the compact JSON file the Congress map reads.

Author: Aditi Reddy Doma

Writes ``senateGraph119.json`` in the format used by
``frontend/src/containers/congressMap/initCongressMap.js``::

    {"source": "...",
     "s": [[bioguideId, name, party, state, bills], ...],
     "e": [[indexA, indexB, shared, weight], ...]}

Senators are stored once in ``s`` and edges refer to them by list index, which keeps the
file small enough (about 100 KB) to ship inside the website bundle.

Usage (from inside the Neptune VPC, e.g. the SageMaker notebook)::

    python export_senate_graph.py [output_path]
"""
import json
import sys
from datetime import date

from neptune_client import run

SENATOR_QUERY = """
MATCH (s:Senator)
RETURN s.bioguideId AS id, s.name AS name, s.party AS party, s.state AS state, s.bills AS bills
"""
EDGE_QUERY = """
MATCH (a:Senator)-[r:CO_SPONSORS_WITH]->(b:Senator)
RETURN a.bioguideId AS a, b.bioguideId AS b, r.shared AS shared, r.weight AS weight
"""


def to_map_format(senators, edges, source=None):
    """Convert senator and edge records into the map's compact format.

    Args:
        senators: List of dicts with keys ``id``, ``name``, ``party``, ``state``, ``bills``.
        edges: List of dicts with keys ``a``, ``b`` (bioguide IDs), ``shared``, ``weight``.
        source: Optional description stored in the ``source`` field.

    Returns:
        Dict with ``source``, ``s`` (senator rows) and ``e`` (edge rows that use
        indexes into ``s``).

    Raises:
        KeyError: If an edge refers to a senator that is not in ``senators``.
    """
    index = {s["id"]: i for i, s in enumerate(senators)}
    return {
        "source": source or f"Amazon Neptune congress-graph, 119th Congress Senate, exported {date.today()}",
        "s": [[s["id"], s["name"], s["party"], s["state"], s["bills"]] for s in senators],
        "e": [[index[e["a"]], index[e["b"]], e["shared"], e["weight"]] for e in edges],
    }


def export(path="senateGraph119.json"):
    """Query Neptune and write the map file.

    Args:
        path: Output file path.

    Returns:
        The exported payload (same content as the file).
    """
    senators = run(SENATOR_QUERY)["results"]
    edges = run(EDGE_QUERY)["results"]
    payload = to_map_format(senators, edges)
    with open(path, "w") as fh:
        json.dump(payload, fh, separators=(",", ":"))
    print(f"{len(senators)} senators, {len(edges)} links -> {path}")
    return payload


if __name__ == "__main__":
    export(sys.argv[1] if len(sys.argv) > 1 else "senateGraph119.json")
