"""Results verification: the offline scoring reproduces the tables reported in the README.

Runs ``score.py`` exactly as Part A of the README does (from the ``data/`` folder) and checks
the summary tables against the saved copies in ``results/`` and against the headline numbers.
"""
import csv
import os
import subprocess
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA = os.path.join(ROOT, "data")
SCORE = os.path.join(ROOT, "src", "score.py")
COMPARE = os.path.join(ROOT, "src", "compare.py")
MAIN_COLS = ["correct_%", "partial_%", "hallucinated_%", "abstained_%", "vague_%", "controls_declined"]


def run_score(*args):
    """Run score.py from data/ and fail the test with its output if it errors."""
    proc = subprocess.run([sys.executable, SCORE, *args], cwd=DATA, capture_output=True, text=True)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    return proc.stdout


def read_summary(path):
    """Read summary_by_system.csv into {system: row}."""
    with open(path, encoding="utf-8") as f:
        return {r["system"]: r for r in csv.DictReader(f)}


@pytest.fixture(scope="module")
def demo2(tmp_path_factory):
    """Demo 2 summary rebuilt from the saved scores."""
    out = tmp_path_factory.mktemp("demo2")
    run_score("--final", os.path.join(ROOT, "results", "demo2", "scores.csv"), "--outdir", str(out))
    return out


@pytest.fixture(scope="module")
def standup3(tmp_path_factory):
    """Stand-up 3 summary rebuilt from the saved answers and reviewed labels."""
    out = tmp_path_factory.mktemp("su3")
    run_score("--results", "results_su3.jsonl", "--benchmark", "benchmark.json,benchmark_robust.json",
              "--final", os.path.join(ROOT, "results", "standup3", "scores_reviewed.csv"),
              "--outdir", str(out))
    return out


def test_demo2_matches_saved_tables(demo2):
    got = read_summary(demo2 / "summary_by_system.csv")
    saved = read_summary(os.path.join(ROOT, "results", "demo2", "summary_by_system.csv"))
    assert set(got) == set(saved)
    for system, row in saved.items():
        assert [got[system][c] for c in MAIN_COLS] == [row[c] for c in MAIN_COLS], system


def test_demo2_headline_numbers(demo2):
    got = read_summary(demo2 / "summary_by_system.csv")
    graphrag = got["gemini-3.5-flash-lite / graphrag"]
    mcp = got["gemini-3.5-flash-lite / mcp_agent"]
    open_baseline = got["gemini-3.5-flash-lite / baseline_open"]
    assert (graphrag["correct_%"], graphrag["hallucinated_%"]) == ("100.0", "0.0")
    assert (mcp["correct_%"], mcp["hallucinated_%"]) == ("90.0", "0.0")
    assert open_baseline["hallucinated_%"] == "26.7"
    assert all(r["questions"] == "30" for r in got.values())


def test_demo2_writes_charts(demo2):
    for name in ("chart_labels.png", "chart_tiers.png", "summary_by_tier.csv", "claims_by_system.csv"):
        assert (demo2 / name).stat().st_size > 0, name


def test_standup3_identical_to_saved(standup3):
    for name in ("summary_by_system.csv", "summary_by_tier.csv", "claims_by_system.csv"):
        with open(standup3 / name, encoding="utf-8") as a, \
                open(os.path.join(ROOT, "results", "standup3", name), encoding="utf-8") as b:
            assert a.read() == b.read(), name


def test_standup3_hybrid_and_rephrased(standup3):
    got = read_summary(standup3 / "summary_by_system.csv")
    hybrid = got["gemini-3.5-flash-lite / hybrid"]
    graphrag = got["gemini-3.5-flash-lite / graphrag"]
    assert (hybrid["correct_%"], hybrid["hallucinated_%"], hybrid["robust_correct_%"]) == ("100.0", "0.0", "90.0")
    assert graphrag["robust_correct_%"] == "0.0"     # why the hybrid routes rephrased questions to MCP


def test_compare_reports_label_changes(tmp_path):
    before = os.path.join(ROOT, "results", "demo2", "scores_reviewed.csv")
    after_dir = tmp_path / "after"
    after_dir.mkdir()
    after = after_dir / "scores_reviewed.csv"
    with open(os.path.join(ROOT, "results", "standup3", "scores_reviewed.csv"), encoding="utf-8") as f:
        after.write_text(f.read(), encoding="utf-8")
    proc = subprocess.run([sys.executable, COMPARE, "--before", before, "--after", str(after)],
                          cwd=DATA, capture_output=True, text=True)
    assert proc.returncode == 0, proc.stderr
    assert (after_dir / "compare.csv").exists() and (after_dir / "label_changes.csv").exists()
    assert "declined -> declined_helped" in proc.stdout
