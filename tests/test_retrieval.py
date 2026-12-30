import re

import numpy as np

from netops.retrieval import Embedder, KnowledgeBase, Passage, load_passages
from netops.simulator import GROUND_TRUTH, Network


def passage(source, text):
    return Passage(source=source, title="Doc", section="Fix", text=text)


def test_documents_load_with_unique_sections():
    passages = load_passages()
    keys = [(p.source, p.section) for p in passages]
    assert len(keys) == len(set(keys))
    assert all(re.fullmatch(r"(RB|INC)-\d+", p.source) and p.text for p in passages)


def test_documents_do_not_give_away_the_scenarios():
    text = " ".join(f"{p.title} {p.text}" for p in load_passages())
    network = Network()
    secrets = [*GROUND_TRUTH, *GROUND_TRUTH.values(), *network._devices]
    assert not [secret for secret in secrets if secret in text]


def test_keyword_search_ignores_documents_without_matches():
    docs = [passage("A", "optical power"), passage("B", "bgp digest"), passage("C", "fan speed")]
    found = KnowledgeBase(docs).search("digest", mode="keyword")
    assert [p.source for p in found] == ["B"]


def test_hybrid_rewards_agreement_between_both_rankings():
    docs = [passage("A", "alpha"), passage("B", "beta"), passage("C", "gamma")]
    vectors = np.array([[1.0, 0.0], [0.8, 0.6], [0.0, 1.0]])
    fake = Embedder(passages=lambda texts: vectors, query=lambda text: np.array([1.0, 0.0]))
    kb = KnowledgeBase(docs, embedder=lambda: fake)
    assert [p.source for p in kb.search("beta", mode="vector")] == ["A", "B", "C"]
    assert kb.search("beta")[0].source == "B"


def test_one_document_cannot_hide_the_others():
    docs = [passage("A", "mains power battery") for _ in range(5)] + [
        passage("B", "mains outage and many other unrelated words here"),
        *[passage(name, "nothing in common") for name in "CDEFGHIJKLMNOP"],
    ]
    found = KnowledgeBase(docs).search("mains power battery", mode="keyword")
    assert [p.source for p in found] == ["A", "A", "B"]
