"""GraphRAG tests: entity linking, fact prompts, and the answer checks, using a fake graph.

The fake graph answers only the two queries the linker runs at start-up, so these tests
need no Neptune connection and no LLM key.
"""
import pytest

import graphrag as gr

SENATORS = [
    {"id": "K000367", "name": "Amy Klobuchar", "party": "D", "state": "MN"},
    {"id": "H001061", "name": "John Hoeven", "party": "R", "state": "ND"},
    {"id": "S001203", "name": "Tina Smith", "party": "D", "state": "MN"},
    {"id": "S001217", "name": "Rick Scott", "party": "R", "state": "FL"},
    {"id": "S001184", "name": "Tim Scott", "party": "R", "state": "SC"},
    {"id": "Y000064", "name": "Todd Young", "party": "R", "state": "IN"},
]
AREAS = ["Agriculture and Food", "Health", "Taxation", "Congress", "Economics and Public Finance"]


class FakeGraph:
    """Stands in for gr.Graph: returns the senator and policy-area lists."""

    def __init__(self):
        self.queries = []

    def run(self, cypher, **params):
        self.queries.append(cypher)
        if "PolicyArea" in cypher:
            return [{"name": a} for a in AREAS]
        if "Senator" in cypher:
            return [dict(s) for s in SENATORS]
        return []


@pytest.fixture
def linker():
    return gr.Linker(FakeGraph())


def names(found):
    return [s["name"] for s in found]


def test_links_full_name_and_last_name(linker):
    assert names(linker.senators_in("Who does Klobuchar work with?")) == ["Amy Klobuchar"]
    assert names(linker.senators_in("Compare John Hoeven and Amy Klobuchar")) == ["John Hoeven", "Amy Klobuchar"]


def test_ambiguous_last_name_needs_first_name(linker):
    assert linker.senators_in("What has Scott sponsored?") == []          # two Scotts
    assert names(linker.senators_in("What has Tim Scott sponsored?")) == ["Tim Scott"]


def test_common_word_names_need_a_title(linker):
    assert linker.senators_in("Which young senators work on health?") == []
    assert names(linker.senators_in("What does Senator Young focus on?")) == ["Todd Young"]


def test_policy_areas_by_name_and_keyword(linker):
    assert linker.areas_in("bipartisan farm bill work") == ["Agriculture and Food"]
    assert linker.areas_in("Who leads on Health?") == ["Health"]
    assert linker.areas_in("bills in the 119th Congress") == []          # too generic to link
    assert linker.areas_in("Who works on the budget?") == ["Economics and Public Finance"]


def test_bill_numbers(linker):
    assert linker.bills_in("What happened to S. 1021 and S.Res. 229?") == ["119-S-1021", "119-SRES-229"]
    assert linker.bills_in("S.J.Res. 7") == ["119-SJRES-7"]


def test_intents(linker):
    assert linker.intents("most bipartisan and influential senators") == {"bipartisan", "central"}
    assert linker.intents("Which blocs exist?") == {"community"}


def test_build_prompt_numbers_facts():
    facts = [{"id": "F1", "text": "A fact."}, {"id": "F2", "text": "Another."}]
    prompt = gr.build_prompt("Q?", facts)
    assert "[F1] A fact." in prompt and "[F2] Another." in prompt and prompt.endswith("Question: Q?")
    assert "(no facts retrieved)" in gr.build_prompt("Q?", [])


def test_helpers():
    assert gr.split_list("a; b ;c") == ["a", "b", "c"] and gr.split_list(None) == []
    assert gr.mix('{"D": 28, "R": 1}') == "28 D, 1 R"
    assert gr.is_cross("R", "D") and not gr.is_cross("D", "I")
    assert gr.pct(0.5) == "50.0%" and gr.pct(None) == "n/a"


FACTS = [{"id": "F1", "text": "Klobuchar co-sponsored 40 agriculture bills."}]


def test_needs_help_only_for_uncited_declines():
    assert gr.needs_help("The graph does not track votes.", FACTS)
    assert not gr.needs_help("The graph does not track votes, but [F1] shows ...", FACTS)
    assert not gr.needs_help("The graph does not track votes.", [])


def test_help_repair_keeps_only_safe_rewrites():
    decline = "The graph does not track votes."
    good = "The graph does not track votes. Related: Klobuchar co-sponsored 40 agriculture bills [F1]."
    bad = "The graph does not track votes, but she voted yes [F1]."
    assert gr.help_repair(lambda s, p: good, "How did she vote?", FACTS, decline) == (good, True)
    assert gr.help_repair(lambda s, p: bad, "How did she vote?", FACTS, decline) == (decline, False)


def test_not_found_message_matches_its_regex():
    assert gr.NOT_FOUND_RE.search(gr.NOT_FOUND)
