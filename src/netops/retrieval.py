"""Hybrid search over runbooks and past incidents, running fully on the local machine.

BM25 finds exact terms such as "MD5" or "CRC". Embeddings find the same idea in other
words. Reciprocal rank fusion merges both rankings without having to tune score scales.
"""

import re
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass
from functools import cached_property
from pathlib import Path
from typing import Literal

import numpy as np
from fastembed import TextEmbedding
from pydantic import BaseModel
from rank_bm25 import BM25Okapi

KNOWLEDGE_DIR = Path(__file__).parent / "knowledge"
MODEL_CACHE = Path.home() / ".cache" / "netops-copilot"
EMBEDDING_MODEL = "BAAI/bge-small-en-v1.5"
RRF_K = 60  # The usual constant: keeps one first place from outweighing broad agreement.

MAX_PER_SOURCE = 2  # Stops one long document from hiding every other match.

Mode = Literal["hybrid", "keyword", "vector"]


class Passage(BaseModel):
    source: str
    title: str
    section: str
    text: str


@dataclass(frozen=True)
class Embedder:
    passages: Callable[[list[str]], np.ndarray]
    query: Callable[[str], np.ndarray]


def local_embedder() -> Embedder:
    """Downloads the model on first use, then works offline."""
    model = TextEmbedding(EMBEDDING_MODEL, cache_dir=str(MODEL_CACHE))
    return Embedder(
        passages=lambda texts: np.array(list(model.passage_embed(texts))),
        query=lambda text: next(iter(model.query_embed(text))),
    )


def load_passages(directory: Path = KNOWLEDGE_DIR) -> list[Passage]:
    """Split each document by section. The title travels with every passage."""
    passages = []
    for path in sorted(directory.glob("*.md")):
        head, *sections = path.read_text(encoding="utf-8").split("\n## ")
        source, title = head.removeprefix("# ").strip().split(": ", 1)
        for block in sections:
            section, text = block.split("\n", 1)
            passages.append(Passage(source=source, title=title, section=section, text=text.strip()))
    return passages


def tokenize(text: str) -> list[str]:
    return re.findall(r"[a-z0-9]+", text.lower())


class KnowledgeBase:
    def __init__(
        self,
        passages: list[Passage] | None = None,
        embedder: Callable[[], Embedder] = local_embedder,
    ) -> None:
        self.passages = load_passages() if passages is None else passages
        self._texts = [f"{p.title}. {p.section}. {p.text}" for p in self.passages]
        self._bm25 = BM25Okapi([tokenize(text) for text in self._texts])
        self._make_embedder = embedder

    @cached_property
    def _embedder(self) -> Embedder:
        return self._make_embedder()

    @cached_property
    def _vectors(self) -> np.ndarray:
        return _unit(self._embedder.passages(self._texts))

    def search(self, query: str, limit: int = 4, mode: Mode = "hybrid") -> list[Passage]:
        rankings = []
        if mode != "vector":
            scores = self._bm25.get_scores(tokenize(query))
            rankings.append([i for i in np.argsort(-scores, kind="stable") if scores[i] > 0])
        if mode != "keyword":
            similarity = self._vectors @ _unit(self._embedder.query(query))
            rankings.append(list(np.argsort(-similarity, kind="stable")))

        fused: dict[int, float] = {}
        for ranking in rankings:
            for rank, index in enumerate(ranking):
                fused[int(index)] = fused.get(int(index), 0) + 1 / (RRF_K + rank + 1)

        best: list[Passage] = []
        used = Counter()
        for index in sorted(fused, key=lambda index: -fused[index]):
            passage = self.passages[index]
            if used[passage.source] < MAX_PER_SOURCE:
                used[passage.source] += 1
                best.append(passage)
        return best[:limit]


def _unit(vectors: np.ndarray) -> np.ndarray:
    return vectors / np.linalg.norm(vectors, axis=-1, keepdims=True)
