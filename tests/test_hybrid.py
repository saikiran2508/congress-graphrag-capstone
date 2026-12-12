"""Hybrid router tests: which questions go to GraphRAG and which go to the MCP agent."""
import graphrag as gr
import hybrid
from .test_graphrag import FakeGraph


def ents(q):
    return hybrid.linked_entities(gr.Linker(FakeGraph()), q)


def test_nothing_linked_goes_to_mcp():
    assert hybrid.pre_route("Who is Minnesota's senior senator?", ents("Who is Minnesota's senior senator?")) \
        == "mcp (nothing linked)"


def test_linked_question_tries_graphrag_first():
    q = "Who does Klobuchar work with on agriculture?"
    assert hybrid.pre_route(q, ents(q)) is None


def test_unlinked_topic_goes_to_mcp():
    q = "Who does Klobuchar work with on rural subsidies?"
    route = hybrid.pre_route(q, ents(q))
    assert route.startswith("mcp (topic not linked") and "rural" in route


def test_filler_words_after_on_are_not_topics():
    q = "How many bills has Klobuchar sponsored on average?"
    assert hybrid.unlinked_topic(q, ents(q)) is None


def test_final_route_retries_with_mcp_only_when_graphrag_found_nothing():
    assert hybrid.final_route(gr.NOT_FOUND + " Try rephrasing.") == "graphrag -> mcp (graphrag found nothing)"
    assert hybrid.final_route("Klobuchar works most with Hoeven [F2].") == "graphrag"
    assert hybrid.final_route(None) == "graphrag"
