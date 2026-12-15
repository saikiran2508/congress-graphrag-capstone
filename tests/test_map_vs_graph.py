"""Tests for the map export and the map-versus-graph check (RQ3). Offline, no Neptune needed.

Author: Aditi Reddy Doma
"""
import json

import export_senate_graph as exp
import verify_map_vs_graph as vm

SENATORS = [
    {"id": "A1", "name": "Ann Alpha", "party": "D", "state": "MN", "bills": 10},
    {"id": "B2", "name": "Bob Beta", "party": "R", "state": "ND", "bills": 8},
    {"id": "C3", "name": "Cal Gamma", "party": "I", "state": "ME", "bills": 4},
]
EDGES = [
    {"a": "A1", "b": "B2", "shared": 5, "weight": 0.559},
    {"a": "A1", "b": "C3", "shared": 3, "weight": 0.4743},
]


def _write(tmp_path, map_payload, graph_payload):
    mp, gp = tmp_path / "map.json", tmp_path / "graph.json"
    mp.write_text(json.dumps(map_payload))
    gp.write_text(json.dumps(graph_payload))
    return str(mp), str(gp)


def test_to_map_format_uses_indexes():
    out = exp.to_map_format(SENATORS, EDGES, source="test")
    assert out["source"] == "test"
    assert out["s"][0] == ["A1", "Ann Alpha", "D", "MN", 10]
    assert out["e"] == [[0, 1, 5, 0.559], [0, 2, 3, 0.4743]]


def test_matching_files_pass(tmp_path):
    m, g = _write(tmp_path, exp.to_map_format(SENATORS, EDGES), {"senators": SENATORS, "edges": EDGES})
    checks = vm.compare(m, g)
    assert all(ok for ok, _ in checks.values()), checks
    assert "Cramer-Hoeven both directions" not in checks  # spot checks skipped on toy data


def test_changed_link_is_detected(tmp_path):
    bad = exp.to_map_format(SENATORS, EDGES)
    bad["e"][0][2] = 99
    m, g = _write(tmp_path, bad, {"senators": SENATORS, "edges": EDGES})
    ok, detail = vm.compare(m, g)["every link identical"]
    assert not ok and detail.startswith("1 ")


def test_top_partners_by_shared_and_weight():
    senators = {x["id"]: {k: x[k] for k in ("name", "party", "state", "bills")} for x in SENATORS}
    links = {frozenset((e["a"], e["b"])): (e["shared"], e["weight"]) for e in EDGES}
    assert vm.top_partners(senators, links, "alpha", n=1, by="shared") == [("Bob Beta", 5)]
    assert vm.top_partners(senators, links, "alpha", n=2, by="weight")[1] == ("Cal Gamma", 3)


def test_real_map_matches_graph():
    checks = vm.compare()
    assert all(ok for ok, _ in checks.values()), checks
    assert checks["link count"][1] == "map 5345, graph 5345"
