import json
from pathlib import Path
from services.embeddings import EmbeddingService
from services.ingestion import DocumentIngestionPipeline, clean_text, chunk_text
from services.vector_store import VectorStore


def test_clean_text():
    raw = "   Patient presents   with fever\n and   cough.  "
    cleaned = clean_text(raw)
    assert cleaned == "Patient presents with fever and cough."


def test_chunk_text():
    text = "Fever is high. Cough is severe. Patient should rest. Drink plenty of fluids. Contact emergency if shortness of breath occurs."
    chunks = chunk_text(text, chunk_size=60, chunk_overlap=15)
    assert len(chunks) >= 2
    for chunk in chunks:
        assert len(chunk) <= 75


def test_ingestion_pipeline_and_vector_store(tmp_path: Path):
    data_dir = tmp_path / "data"
    data_dir.mkdir()

    # Create dummy JSON doc
    json_doc = [
        {
            "id": "doc_001",
            "title": "Fever Guidance",
            "text": "For persistent fever lasting more than 3 days, consult a physician.",
            "type": "medical_guidance",
        }
    ]
    (data_dir / "knowledge_base.json").write_text(json.dumps(json_doc), encoding="utf-8")

    # Create dummy TXT doc
    (data_dir / "hospital_policy.txt").write_text(
        "Visiting hours are 10 AM to 7 PM daily. Pass required at entry.", encoding="utf-8"
    )

    # Create dummy MD doc
    (data_dir / "billing.md").write_text(
        "# Billing FAQ\nPayment modes include credit card, debit card, and cash.", encoding="utf-8"
    )

    pipeline = DocumentIngestionPipeline(data_dir)
    chunks = pipeline.load_documents()

    assert len(chunks) == 3
    source_files = {c.source_file for c in chunks}
    assert source_files == {"knowledge_base.json", "hospital_policy.txt", "billing.md"}

    # Test deduplication when loading again
    chunks_dup = pipeline.load_documents()
    assert len(chunks_dup) == 3

    # Test VectorStore indexing
    emb_service = EmbeddingService("all-MiniLM-L6-v2")
    kb_path = data_dir / "knowledge_base.json"
    vector_store = VectorStore(str(kb_path), emb_service)

    results = vector_store.search("What are the visiting hours?", top_k=1)
    assert len(results) == 1
    assert "visiting hours" in results[0]["text"].lower()
    assert results[0]["source_file"] == "hospital_policy.txt"
