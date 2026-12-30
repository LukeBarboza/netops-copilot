"""Compare keyword, vector and hybrid search on labelled questions.

Run with: python evals/retrieval.py
The set is small and was written by the same author as the documents, so use it to compare
modes and catch regressions, not as a claim about real-world quality.
"""

import time

from netops.retrieval import KnowledgeBase

# Question -> documents that answer it. Half use the documents' terms, half use other words.
CASES = [
    ("Invalid MD5 digest BGP neighbor Active", {"RB-01", "INC-101"}),
    ("MAC flapping broadcast storm ARP Input high CPU", {"RB-03", "INC-102"}),
    ("CRC errors interface flaps low Rx power dBm", {"RB-05", "INC-103"}),
    ("router ON BATTERY mains fail", {"RB-07", "INC-104"}),
    ("BGP resets when large updates are sent MTU", {"RB-02"}),
    ("late collisions copper port duplex", {"RB-06"}),
    (
        "peering between two routers dropped because the shared secret is different",
        {"RB-01", "INC-101"},
    ),
    (
        "someone connected a wire twice and the whole office network became slow",
        {"RB-03", "INC-102"},
    ),
    ("light level on the fibre is too weak", {"RB-05", "INC-103"}),
    ("antenna silent after the electricity went out", {"RB-07", "INC-104"}),
    ("tower offline but electricity is fine", {"RB-08"}),
    ("room is too hot and machines keep rebooting", {"RB-09"}),
    ("flood of outside traffic filling our internet connection", {"RB-04"}),
    ("should I restart the switch to stop the storm", {"RB-03", "INC-102"}),
]


def main() -> None:
    kb = KnowledgeBase()
    kb.search("warm up")
    print(f"{len(CASES)} questions, {len(kb.passages)} passages\n")
    print("mode      hit@1  hit@3  MRR    ms/query")
    for mode in ("keyword", "vector", "hybrid"):
        start, ranks = time.perf_counter(), []
        for question, relevant in CASES:
            found = [p.source for p in kb.search(question, limit=10, mode=mode)]
            ranks.append(next((i for i, s in enumerate(found, 1) if s in relevant), None))
        ms = (time.perf_counter() - start) * 1000 / len(CASES)
        hit = lambda k, ranks=ranks: sum(r is not None and r <= k for r in ranks) / len(ranks)  # noqa: E731
        mrr = sum(1 / r for r in ranks if r) / len(ranks)
        print(f"{mode:<9} {hit(1):.2f}   {hit(3):.2f}   {mrr:.2f}   {ms:.1f}")
        for (question, _), rank in zip(CASES, ranks, strict=True):
            if rank != 1:
                print(f"    rank {rank}: {question}")


if __name__ == "__main__":
    main()
