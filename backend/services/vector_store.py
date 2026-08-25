from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Any

import faiss
import numpy as np

from services.embeddings import EmbeddingService
from services.ingestion import DocumentChunk, DocumentIngestionPipeline

logger = logging.getLogger("vector_store")


class VectorStore:
    def __init__(self, kb_path: str, embedding_service: EmbeddingService) -> None:
        self.kb_path = Path(kb_path)
        self.data_dir = self.kb_path.parent
        self.embedding_service = embedding_service
        self.documents: list[dict[str, Any]] = []
        self.index: faiss.IndexFlatL2 | None = None
        self._load_and_index()

    def _load_and_index(self) -> None:
        index_file = self.data_dir / "faiss.index"
        chunks_file = self.data_dir / "faiss_chunks.json"

        pipeline = DocumentIngestionPipeline(self.data_dir)
        chunks = pipeline.load_documents()

        if not chunks:
            logger.warning("No document chunks loaded during ingestion.")
            return

        self.documents = [c.to_dict() for c in chunks]

        # Check if saved index exists and matches chunk count for fast loading
        if index_file.exists() and chunks_file.exists():
            try:
                with chunks_file.open("r", encoding="utf-8") as f:
                    saved_docs = json.load(f)
                if len(saved_docs) == len(self.documents):
                    # Check if saved doc hashes match current
                    saved_hashes = [d.get("content_hash") for d in saved_docs]
                    current_hashes = [d.get("content_hash") for d in self.documents]
                    if saved_hashes == current_hashes:
                        logger.info("Loading existing FAISS index and metadata from disk.")
                        self.index = faiss.read_index(str(index_file))
                        self.documents = saved_docs
                        return
            except Exception as e:
                logger.warning(f"Could not load persisted FAISS index: {e}. Re-indexing...")

        logger.info(f"Indexing {len(self.documents)} document chunks into FAISS...")
        corpus = [f"{doc['title']} {doc['text']}" for doc in self.documents]
        embeddings = self.embedding_service.embed_texts(corpus)
        faiss.normalize_L2(embeddings)

        dimension = embeddings.shape[1]
        self.index = faiss.IndexFlatL2(dimension)
        self.index.add(embeddings)

        # Persist index and chunks metadata to disk
        try:
            faiss.write_index(self.index, str(index_file))
            with chunks_file.open("w", encoding="utf-8") as f:
                json.dump(self.documents, f, indent=2)
            logger.info("Successfully persisted FAISS index and chunk metadata.")
        except Exception as e:
            logger.error(f"Failed to persist FAISS index: {e}")

    @staticmethod
    def _l2_to_similarity(distance: float) -> float:
        similarity = 1.0 - (distance / 4.0)
        return float(max(0.0, min(1.0, similarity)))

    def search(self, query: str, top_k: int = 3) -> list[dict[str, Any]]:
        if self.index is None or not self.documents:
            return []

        query_embedding = self.embedding_service.embed_query(query)
        faiss.normalize_L2(query_embedding)
        distances, indices = self.index.search(query_embedding, top_k)

        results: list[dict[str, Any]] = []
        for distance, idx in zip(distances[0], indices[0]):
            if idx == -1 or idx >= len(self.documents):
                continue
            doc = self.documents[int(idx)]
            results.append(
                {
                    "id": doc.get("chunk_id", doc.get("id")),
                    "doc_id": doc.get("doc_id"),
                    "title": doc.get("title", doc.get("id")),
                    "text": doc.get("text", ""),
                    "type": doc.get("type", "unknown"),
                    "source_file": doc.get("source_file"),
                    "page": doc.get("page"),
                    "section": doc.get("section"),
                    "similarity": self._l2_to_similarity(float(distance)),
                }
            )
        return results
