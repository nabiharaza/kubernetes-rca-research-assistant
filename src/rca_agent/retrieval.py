from __future__ import annotations

import json
import math
import re
from collections import Counter
from pathlib import Path

from .models import RetrievedChunk


TOKEN_RE = re.compile(r"[a-z0-9_]+")

# Generic English function words. A 3-document toy corpus gives these almost
# the same idf as real signal terms, which would otherwise dominate the
# cosine denominator and bury the lexical overlap that actually matters.
STOPWORDS = {
    "a", "after", "an", "and", "any", "are", "as", "at", "be", "by", "can",
    "do", "does", "for", "from", "has", "have", "if", "in", "into", "is",
    "it", "its", "may", "not", "of", "on", "only", "or", "should", "set",
    "that", "the", "this", "to", "was", "were", "when", "will", "with",
}


CAMEL_BOUNDARY_RE = re.compile(r"(?<=[a-z])(?=[A-Z])")


def tokenize(text: str) -> list[str]:
    # Kubernetes condition/reason strings are camelCase (MemoryPressure,
    # OOMKilled); split them into words before lowercasing so they match the
    # corresponding prose in runbooks.
    spaced = CAMEL_BOUNDARY_RE.sub(" ", text)
    return [t for t in TOKEN_RE.findall(spaced.lower()) if t not in STOPWORDS]


class LocalRetriever:
    """Small deterministic lexical retriever used as an offline RAG stand-in.

    Production replacement: embed the same chunks and query a vector database.
    The interface intentionally remains the same so the workflow does not need
    to change when the retrieval backend changes.
    """

    def __init__(
        self,
        path: str | Path,
        similarity_threshold: float = 0.75,
        cosine_weight: float = 0.65,
        coverage_weight: float = 0.35,
    ):
        self.similarity_threshold = similarity_threshold
        self.cosine_weight = cosine_weight
        self.coverage_weight = coverage_weight
        self.documents = json.loads(Path(path).read_text())
        document_tokens = [
            set(tokenize(doc["title"] + " " + doc["text"])) for doc in self.documents
        ]
        document_frequency = Counter(token for tokens in document_tokens for token in tokens)
        self.idf = {
            token: math.log((1 + len(self.documents)) / (1 + frequency)) + 1
            for token, frequency in document_frequency.items()
        }

    def _score(self, query_tokens: list[str], doc_tokens: set[str]) -> float:
        if not query_tokens or not doc_tokens:
            return 0.0
        query_counts = Counter(query_tokens)
        numerator = sum(
            query_counts[token] * self.idf.get(token, 1.0)
            for token in query_counts
            if token in doc_tokens
        )
        query_norm = math.sqrt(
            sum((count * self.idf.get(token, 1.0)) ** 2 for token, count in query_counts.items())
        )
        doc_norm = math.sqrt(sum(self.idf.get(token, 1.0) ** 2 for token in doc_tokens))
        cosine = numerator / (query_norm * doc_norm) if query_norm and doc_norm else 0.0
        coverage = len(set(query_tokens) & doc_tokens) / len(set(query_tokens))
        raw = self.cosine_weight * cosine + self.coverage_weight * coverage
        if raw == 0.0:
            return 0.0
        # Normalize non-zero lexical similarity into a relevance-like score.
        # This keeps the demo's 0.75 gate meaningful while remaining fully
        # deterministic and easy to replace with embedding similarity later.
        return min(1.0, 0.5 + 0.5 * raw)

    def search(self, query: str, k: int = 4, metadata: dict | None = None) -> list[RetrievedChunk]:
        query_tokens = tokenize(query)
        scored: list[RetrievedChunk] = []
        for doc in self.documents:
            if metadata and any(doc["metadata"].get(key) not in (None, value) for key, value in metadata.items()):
                continue
            doc_tokens = set(tokenize(doc["title"] + " " + doc["text"]))
            score = self._score(query_tokens, doc_tokens)
            if score >= self.similarity_threshold:
                scored.append(
                    RetrievedChunk(
                        document_id=doc["document_id"],
                        title=doc["title"],
                        text=doc["text"],
                        score=round(score, 3),
                        metadata=doc["metadata"],
                    )
                )
        return sorted(scored, key=lambda chunk: chunk.score, reverse=True)[:k]
