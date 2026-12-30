"""The Claude Code runner, tested without starting it."""

import json

import pytest

from netops import claude_code
from netops.agent import AgentError
from netops.proposals import ProposalStore

ANSWER = {
    "root_cause": "layer2_loop",
    "faulty_device_id": "sw-1",
    "explanation": "",
    "evidence": [],
    "recommended_action": "",
    "sources": ["RB-03", "RB-99"],
    "needs_site_visit": False,
}


def events(answer=ANSWER, tools=("mcp__netops__search_knowledge",), **result):
    call = {
        "type": "tool_use",
        "id": "t1",
        "name": "mcp__netops__search_knowledge",
        "input": {"query": "loop"},
    }
    found = {"type": "tool_result", "tool_use_id": "t1"}
    found["content"] = [{"type": "text", "text": '{"source": "RB-03", "text": "see RB-99"}'}]
    return [
        json.dumps(event)
        for event in [
            {"type": "system", "subtype": "init", "tools": list(tools)},
            {"type": "assistant", "message": {"content": [call]}},
            {"type": "user", "message": {"content": [found]}},
            {"type": "result", "is_error": False, "structured_output": answer} | result,
        ]
    ]


@pytest.fixture
def store(tmp_path):
    return ProposalStore(tmp_path / "s.db")


def test_reads_the_diagnosis_and_flags_sources_never_retrieved(store):
    result = claude_code.read(events(), store)
    assert result.diagnosis.root_cause == "layer2_loop"
    assert result.usage.tool_calls == 1
    assert result.unverified_sources == ["RB-99"]
    assert result.usage.cost_usd is None


@pytest.mark.parametrize(
    "stream",
    [
        events(is_error=True, result="usage limit reached"),
        events(tools=()),
        events(answer={"root_cause": "gremlins"}),
        [],
    ],
)
def test_a_run_without_a_usable_answer_is_an_error(store, stream):
    with pytest.raises(AgentError):
        claude_code.read(stream, store)


@pytest.mark.parametrize(
    "content",
    [
        '{"result": [{"source": "RB-01"}, {"source": "RB-02"}]}',
        '{"source":"RB-01"}\n{"source":"RB-02"}',
    ],
)
def test_reads_sources_from_both_result_shapes(content):
    assert claude_code.sources(content) == {"RB-01", "RB-02"}
