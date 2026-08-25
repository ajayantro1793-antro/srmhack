from __future__ import annotations

import hashlib
import json
import logging
import re
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

logger = logging.getLogger("ingestion")
logging.basicConfig(level=logging.INFO)


@dataclass
class DocumentChunk:
    chunk_id: str
    doc_id: str
    source_file: str
    title: str
    text: str
    type: str
    page: int | None = None
    section: str | None = None
    content_hash: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def clean_text(text: str) -> str:
    """Cleans whitespace while preserving medical terms, numbers, and symbols."""
    if not text:
        return ""
    # Normalize multiple whitespace characters to single space
    text = re.sub(r"\s+", " ", text)
    # Strip leading and trailing whitespace
    return text.strip()


def chunk_text(
    text: str, chunk_size: int = 400, chunk_overlap: int = 50, min_chunk_size: int = 30
) -> list[str]:
    """Recursively chunks text into manageable windows using sentences/words boundary splitting."""
    text = clean_text(text)
    if not text:
        return []

    if len(text) <= chunk_size:
        return [text]

    chunks: list[str] = []
    # Split text into sentences using simple regex punctuation splitter
    sentences = re.split(r"(?<=[.!?])\s+", text)

    current_chunk = ""
    for sentence in sentences:
        if not sentence:
            continue
        if len(current_chunk) + len(sentence) + 1 <= chunk_size:
            current_chunk = f"{current_chunk} {sentence}".strip()
        else:
            if len(current_chunk) >= min_chunk_size:
                chunks.append(current_chunk)
            # Start new chunk with overlap if current_chunk is long enough
            if chunk_overlap > 0 and len(current_chunk) > chunk_overlap:
                overlap_text = current_chunk[-chunk_overlap:]
                current_chunk = f"{overlap_text} {sentence}".strip()
            else:
                current_chunk = sentence.strip()

    if current_chunk and len(current_chunk) >= min_chunk_size:
        chunks.append(current_chunk)

    # Fallback if sentences splitting failed to generate chunks or produced single huge chunk
    if not chunks:
        start = 0
        while start < len(text):
            end = start + chunk_size
            chunk = text[start:end].strip()
            if len(chunk) >= min_chunk_size:
                chunks.append(chunk)
            start += chunk_size - chunk_overlap

    return chunks


class DocumentIngestionPipeline:
    def __init__(self, data_dir: str | Path) -> None:
        self.data_dir = Path(data_dir)

    def load_documents(self) -> list[DocumentChunk]:
        """Loads and processes all supported files in data_dir into deduplicated DocumentChunks."""
        chunks: list[DocumentChunk] = []
        seen_hashes: set[str] = set()

        if not self.data_dir.exists():
            logger.warning(f"Data directory {self.data_dir} does not exist.")
            return chunks

        # Process JSON files (e.g., knowledge_base.json)
        for json_file in self.data_dir.glob("*.json"):
            if json_file.name.endswith(".index.json") or json_file.name.endswith("_chunks.json"):
                continue
            logger.info(f"Loading JSON document: {json_file}")
            file_chunks = self._load_json_file(json_file, seen_hashes)
            chunks.extend(file_chunks)

        # Process TXT files
        for txt_file in self.data_dir.glob("*.txt"):
            logger.info(f"Loading TXT document: {txt_file}")
            file_chunks = self._load_txt_file(txt_file, seen_hashes)
            chunks.extend(file_chunks)

        # Process Markdown files
        for md_file in self.data_dir.glob("*.md"):
            logger.info(f"Loading Markdown document: {md_file}")
            file_chunks = self._load_md_file(md_file, seen_hashes)
            chunks.extend(file_chunks)

        # Process PDF files if pypdf is installed
        for pdf_file in self.data_dir.glob("*.pdf"):
            logger.info(f"Loading PDF document: {pdf_file}")
            file_chunks = self._load_pdf_file(pdf_file, seen_hashes)
            chunks.extend(file_chunks)

        logger.info(f"Total unique chunks extracted: {len(chunks)}")
        return chunks

    def _create_chunk(
        self,
        doc_id: str,
        source_file: str,
        title: str,
        text: str,
        doc_type: str,
        page: int | None = None,
        section: str | None = None,
        chunk_idx: int = 0,
        seen_hashes: set[str] | None = None,
    ) -> DocumentChunk | None:
        cleaned = clean_text(text)
        if not cleaned:
            return None

        content_hash = hashlib.sha256(cleaned.encode("utf-8")).hexdigest()
        if seen_hashes is not None:
            if content_hash in seen_hashes:
                logger.debug(f"Skipping duplicate chunk content hash: {content_hash[:8]}")
                return None
            seen_hashes.add(content_hash)

        chunk_id = f"{doc_id}_c{chunk_idx}" if chunk_idx > 0 else doc_id
        return DocumentChunk(
            chunk_id=chunk_id,
            doc_id=doc_id,
            source_file=source_file,
            title=title,
            text=cleaned,
            type=doc_type,
            page=page,
            section=section,
            content_hash=content_hash,
        )

    def _load_json_file(self, path: Path, seen_hashes: set[str]) -> list[DocumentChunk]:
        chunks: list[DocumentChunk] = []
        try:
            with path.open("r", encoding="utf-8") as f:
                data = json.load(f)

            if isinstance(data, list):
                for idx, item in enumerate(data):
                    if not isinstance(item, dict):
                        continue
                    doc_id = item.get("id", f"{path.stem}_{idx}")
                    title = item.get("title", item.get("id", path.stem))
                    raw_text = item.get("text", "")
                    doc_type = item.get("type", "faq")

                    sub_texts = chunk_text(raw_text)
                    for c_idx, sub_t in enumerate(sub_texts):
                        chunk = self._create_chunk(
                            doc_id=doc_id,
                            source_file=path.name,
                            title=title,
                            text=sub_t,
                            doc_type=doc_type,
                            chunk_idx=c_idx,
                            seen_hashes=seen_hashes,
                        )
                        if chunk:
                            chunks.append(chunk)
        except Exception as e:
            logger.error(f"Error loading JSON file {path}: {e}")
        return chunks

    def _load_txt_file(self, path: Path, seen_hashes: set[str]) -> list[DocumentChunk]:
        chunks: list[DocumentChunk] = []
        try:
            content = path.read_text(encoding="utf-8")
            title = path.stem.replace("_", " ").title()
            sub_texts = chunk_text(content)
            for c_idx, sub_t in enumerate(sub_texts):
                chunk = self._create_chunk(
                    doc_id=path.stem,
                    source_file=path.name,
                    title=title,
                    text=sub_t,
                    doc_type="txt_document",
                    chunk_idx=c_idx,
                    seen_hashes=seen_hashes,
                )
                if chunk:
                    chunks.append(chunk)
        except Exception as e:
            logger.error(f"Error loading TXT file {path}: {e}")
        return chunks

    def _load_md_file(self, path: Path, seen_hashes: set[str]) -> list[DocumentChunk]:
        chunks: list[DocumentChunk] = []
        try:
            content = path.read_text(encoding="utf-8")
            title = path.stem.replace("_", " ").title()

            # Split markdown by headers (e.g. # or ##)
            sections = re.split(r"\n(?=#+\s+)", content)
            for s_idx, sec in enumerate(sections):
                header_match = re.match(r"^#+\s+(.+)", sec.strip())
                section_title = header_match.group(1) if header_match else f"Section {s_idx+1}"
                sub_texts = chunk_text(sec)
                for c_idx, sub_t in enumerate(sub_texts):
                    chunk = self._create_chunk(
                        doc_id=f"{path.stem}_s{s_idx}",
                        source_file=path.name,
                        title=f"{title} - {section_title}",
                        text=sub_t,
                        doc_type="md_document",
                        section=section_title,
                        chunk_idx=c_idx,
                        seen_hashes=seen_hashes,
                    )
                    if chunk:
                        chunks.append(chunk)
        except Exception as e:
            logger.error(f"Error loading Markdown file {path}: {e}")
        return chunks

    def _load_pdf_file(self, path: Path, seen_hashes: set[str]) -> list[DocumentChunk]:
        chunks: list[DocumentChunk] = []
        try:
            import pypdf

            reader = pypdf.PdfReader(str(path))
            title = path.stem.replace("_", " ").title()

            for page_idx, page in enumerate(reader.pages, start=1):
                raw_text = page.extract_text() or ""
                sub_texts = chunk_text(raw_text)
                for c_idx, sub_t in enumerate(sub_texts):
                    chunk = self._create_chunk(
                        doc_id=f"{path.stem}_p{page_idx}",
                        source_file=path.name,
                        title=title,
                        text=sub_t,
                        doc_type="pdf_document",
                        page=page_idx,
                        chunk_idx=c_idx,
                        seen_hashes=seen_hashes,
                    )
                    if chunk:
                        chunks.append(chunk)
        except ImportError:
            logger.warning(f"pypdf not installed. Skipping PDF file: {path}")
        except Exception as e:
            logger.error(f"Error loading PDF file {path}: {e}")
        return chunks
