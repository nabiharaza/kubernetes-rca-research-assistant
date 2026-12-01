from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import chromadb
from chromadb.utils.embedding_functions import EmbeddingFunction
from langchain_text_splitters import RecursiveCharacterTextSplitter
from sentence_transformers import SentenceTransformer

from .models import RetrievedChunk

EMBEDDING_MODEL_NAME = "all-mpnet-base-v2"
_MODEL_CACHE: dict[str, SentenceTransformer] = {}


def _get_model(name: str = EMBEDDING_MODEL_NAME) -> SentenceTransformer:
    # Loading the model is the slow part (~1-2s); every retriever/memory
    # instance in a process shares one.
    if name not in _MODEL_CACHE:
        _MODEL_CACHE[name] = SentenceTransformer(name)
    return _MODEL_CACHE[name]


class SentenceTransformerEmbeddingFunction(EmbeddingFunction):
    """The 'open-source equivalent' embedding model named in Checkpoint 3.1
    (committed example: `text-embedding-3-small`). Runs fully offline after
    the one-time model download, with no API key."""

    def __init__(self, model_name: str = EMBEDDING_MODEL_NAME):
        self._model = _get_model(model_name)

    def __call__(self, input: list[str]) -> list[list[float]]:
        return self._model.encode(list(input)).tolist()


def chunk_document(title: str, text: str, chunk_size: int = 500, chunk_overlap: int = 50) -> list[str]:
    """Recursive character splitter over token counts (Checkpoint 3.1: 500-token
    chunks, 50-token overlap), keeping code/YAML/header structure intact by
    preferring paragraph/line breaks over mid-word splits."""
    splitter = RecursiveCharacterTextSplitter.from_tiktoken_encoder(
        encoding_name="cl100k_base",
        chunk_size=chunk_size,
        chunk_overlap=chunk_overlap,
        separators=["\n\n", "\n", ". ", " ", ""],
    )
    return splitter.split_text(f"{title}\n\n{text}")


class LocalRetriever:
    """RAG over anonymized runbooks: Chroma + sentence-transformer embeddings,
    a 0.75 cosine-similarity floor, and `service`/`version`/`environment`
    metadata filtering (Checkpoint 3.1 and 6.1).

    An ephemeral in-memory Chroma collection is enough here: the runbook
    corpus is small and rebuilding it from `runbooks.json` on startup is
    cheap and always consistent with the source file.
    """

    def __init__(
        self,
        path: str | Path,
        similarity_threshold: float = 0.75,
        chunk_size: int = 500,
        chunk_overlap: int = 50,
        collection_name: str = "runbooks",
    ):
        self.similarity_threshold = similarity_threshold
        documents = json.loads(Path(path).read_text())

        client = chromadb.Client()
        try:
            client.delete_collection(collection_name)
        except Exception:
            pass
        self._collection = client.create_collection(
            collection_name,
            embedding_function=SentenceTransformerEmbeddingFunction(),
            metadata={"hnsw:space": "cosine"},
        )

        ids, texts, metadatas = [], [], []
        for doc in documents:
            chunks = chunk_document(doc["title"], doc["text"], chunk_size, chunk_overlap)
            for i, chunk in enumerate(chunks):
                ids.append(f"{doc['document_id']}::chunk-{i}")
                texts.append(chunk)
                metadatas.append({**doc["metadata"], "document_id": doc["document_id"], "title": doc["title"]})
        if ids:
            self._collection.add(ids=ids, documents=texts, metadatas=metadatas)

    def search(self, query: str, k: int = 4, metadata: dict[str, Any] | None = None) -> list[RetrievedChunk]:
        where = {key: value for key, value in (metadata or {}).items() if value is not None} or None
        results = self._collection.query(query_texts=[query], n_results=max(k, 1), where=where)
        chunks: list[RetrievedChunk] = []
        ids = results.get("ids", [[]])[0]
        docs = results.get("documents", [[]])[0]
        metas = results.get("metadatas", [[]])[0]
        dists = results.get("distances", [[]])[0]
        for chunk_id, text, meta, distance in zip(ids, docs, metas, dists):
            similarity = 1.0 - distance
            if similarity < self.similarity_threshold:
                continue
            chunks.append(
                RetrievedChunk(
                    document_id=meta.get("document_id", chunk_id),
                    title=meta.get("title", ""),
                    text=text,
                    score=round(similarity, 3),
                    metadata=meta,
                )
            )
        return sorted(chunks, key=lambda c: c.score, reverse=True)[:k]


class LongTermMemory:
    """Persistent, cross-session vector store of past resolutions (Checkpoint
    2.1): "a vector database... [to] cross-reference new failures against
    past incidents... recall that a similar issue was resolved."

    Unlike the runbook RAG store, this is intentionally persisted to disk
    (`var/memory/` by default) so a resolution recorded in one process run is
    recallable in a later one.
    """

    def __init__(self, persist_dir: str | Path, collection_name: str = "resolutions"):
        Path(persist_dir).mkdir(parents=True, exist_ok=True)
        client = chromadb.PersistentClient(path=str(persist_dir))
        self._collection = client.get_or_create_collection(
            collection_name,
            embedding_function=SentenceTransformerEmbeddingFunction(),
            metadata={"hnsw:space": "cosine"},
        )

    def record_resolution(
        self,
        incident_id: str,
        evidence_signature: str,
        hypothesis_name: str,
        statement: str,
        confidence: float,
        citations: list[str],
    ) -> None:
        self._collection.upsert(
            ids=[incident_id],
            documents=[evidence_signature],
            metadatas=[
                {
                    "incident_id": incident_id,
                    "hypothesis": hypothesis_name,
                    "statement": statement,
                    "confidence": confidence,
                    "citations": ",".join(citations),
                }
            ],
        )

    def find_similar(self, evidence_signature: str, k: int = 3, similarity_threshold: float = 0.6) -> list[dict[str, Any]]:
        if self._collection.count() == 0:
            return []
        results = self._collection.query(query_texts=[evidence_signature], n_results=min(k, self._collection.count()))
        matches = []
        for meta, distance in zip(results["metadatas"][0], results["distances"][0]):
            similarity = 1.0 - distance
            if similarity >= similarity_threshold:
                matches.append({**meta, "similarity": round(similarity, 3)})
        return matches
