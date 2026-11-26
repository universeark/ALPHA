"""ALPHA Document RAG Service (PDF, DOCX, XLSX, Code & Notes -> ChromaDB)."""
import asyncio
import io
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional

from app.core.database import vector_store
from app.core.logging import get_logger
from app.services.laptop_service import laptop_service

logger = get_logger(__name__)

TEXT_EXTENSIONS = {
    ".txt", ".md", ".py", ".js", ".ts", ".tsx", ".jsx", ".json", ".yaml", ".yml",
    ".csv", ".log", ".html", ".css", ".sql", ".ps1", ".bat", ".sh", ".ini", ".toml",
}


def _chunk_text(text: str, chunk_size: int = 850, overlap: int = 120) -> List[str]:
    """Split text into overlapping character chunks respecting line/word boundaries."""
    clean = (text or "").strip()
    if not clean:
        return []
    chunks: List[str] = []
    start = 0
    n = len(clean)
    while start < n:
        end = min(n, start + chunk_size)
        if end < n:
            split_at = clean.rfind("\n", start + chunk_size // 2, end)
            if split_at == -1:
                split_at = clean.rfind(" ", start + chunk_size // 2, end)
            if split_at > start:
                end = split_at
        piece = clean[start:end].strip()
        if piece:
            chunks.append(piece)
        if end >= n:
            break
        start = max(end - overlap, start + 1)
    return chunks


def _extract_text_from_bytes(filename: str, data: bytes) -> str:
    """Extract readable text from PDF, DOCX, XLSX, or plain-text bytes."""
    ext = Path(filename).suffix.lower()
    if ext == ".pdf":
        from pypdf import PdfReader
        reader = PdfReader(io.BytesIO(data))
        pages = [page.extract_text() or "" for page in reader.pages]
        return "\n\n".join(p.strip() for p in pages if p.strip())

    if ext == ".docx":
        import docx
        doc = docx.Document(io.BytesIO(data))
        return "\n".join(p.text for p in doc.paragraphs if p.text.strip())

    if ext == ".xlsx":
        import openpyxl
        wb = openpyxl.load_workbook(io.BytesIO(data), read_only=True, data_only=True)
        lines: List[str] = []
        for sheet in wb.sheetnames[:8]:
            ws = wb[sheet]
            lines.append(f"## Sheet: {sheet}")
            for row in ws.iter_rows(values_only=True):
                vals = [str(c) for c in row if c is not None]
                if vals:
                    lines.append(" | ".join(vals))
        return "\n".join(lines)

    if ext in TEXT_EXTENSIONS or ext == "":
        return data.decode("utf-8", errors="replace")

    # Best-effort UTF-8 decode for unknown text files
    return data.decode("utf-8", errors="replace")


class RAGService:
    """Semantic document indexing and question-answering store."""

    COLLECTION_NAME = "alpha_documents"

    def __init__(self):
        self._collection = None

    async def _get_collection(self):
        if not vector_store._client:
            await vector_store.initialize()
        if not self._collection:
            self._collection = await asyncio.get_event_loop().run_in_executor(
                None,
                lambda: vector_store._client.get_or_create_collection(
                    name=self.COLLECTION_NAME,
                    metadata={"hnsw:space": "cosine"},
                ),
            )
        return self._collection

    async def ingest_bytes(self, filename: str, data: bytes, source_path: Optional[str] = None) -> Dict[str, Any]:
        """Extract text from uploaded/read bytes and index chunks into ChromaDB."""
        loop = asyncio.get_event_loop()
        text = await loop.run_in_executor(None, lambda: _extract_text_from_bytes(filename, data))
        chunks = _chunk_text(text)
        if not chunks:
            return {"success": False, "filename": filename, "error": "No readable text found in document."}

        col = await self._get_collection()
        source_name = Path(filename).name
        now = datetime.now().isoformat()
        ids = [f"doc_{uuid.uuid4().hex[:10]}_{i}" for i in range(len(chunks))]
        metadatas = [
            {
                "source": source_name,
                "path": source_path or source_name,
                "chunk_index": i,
                "total_chunks": len(chunks),
                "indexed_at": now,
            }
            for i in range(len(chunks))
        ]

        # Remove prior chunks for same source name before indexing fresh copy
        await self.delete_document(source_name)
        await loop.run_in_executor(
            None,
            lambda: col.add(documents=chunks, metadatas=metadatas, ids=ids),
        )
        logger.info("rag_document_indexed", source=source_name, chunks=len(chunks))
        return {
            "success": True,
            "source": source_name,
            "chunks_indexed": len(chunks),
            "characters": len(text),
        }

    async def ingest_path(self, path: str) -> Dict[str, Any]:
        """Index a local file or folder (up to 40 supported documents)."""
        target = laptop_service.resolve_laptop_path(path)
        if not target.exists():
            return {"success": False, "error": f"Path not found: {target}"}

        supported = TEXT_EXTENSIONS | {".pdf", ".docx", ".xlsx"}
        files: List[Path] = []
        if target.is_file():
            files = [target]
        else:
            for fp in target.rglob("*"):
                if fp.is_file() and fp.suffix.lower() in supported:
                    if not any(part.startswith(".") or part in ("node_modules", "__pycache__", "data") for part in fp.parts):
                        files.append(fp)
                if len(files) >= 40:
                    break

        if not files:
            return {"success": False, "error": f"No supported documents found in {target}"}

        indexed = []
        for fp in files:
            try:
                raw = fp.read_bytes()
                res = await self.ingest_bytes(fp.name, raw, source_path=str(fp))
                if res.get("success"):
                    indexed.append(res)
            except Exception as e:
                logger.warning("rag_file_skip", file=str(fp), error=str(e))

        return {
            "success": len(indexed) > 0,
            "files_indexed": len(indexed),
            "total_chunks": sum(i["chunks_indexed"] for i in indexed),
            "details": indexed[:15],
        }

    async def search(self, query: str, n_results: int = 5) -> List[Dict[str, Any]]:
        """Retrieve relevant document chunks for a query."""
        col = await self._get_collection()
        loop = asyncio.get_event_loop()
        count = await loop.run_in_executor(None, col.count)
        if count == 0:
            return []

        k = min(max(1, int(n_results or 5)), count)
        res = await loop.run_in_executor(None, lambda: col.query(query_texts=[query], n_results=k))
        docs = res.get("documents", [[]])[0]
        metas = res.get("metadatas", [[]])[0]
        dists = res.get("distances", [[]])[0]

        hits: List[Dict[str, Any]] = []
        for idx, doc in enumerate(docs):
            meta = metas[idx] if idx < len(metas) else {}
            dist = dists[idx] if idx < len(dists) else 1.0
            hits.append({
                "source": meta.get("source", "unknown"),
                "chunk_index": meta.get("chunk_index", 0),
                "relevance": round(max(0.0, 1.0 - float(dist)), 3),
                "excerpt": doc,
            })
        return hits

    async def list_documents(self) -> List[Dict[str, Any]]:
        """List unique indexed documents and their chunk counts."""
        col = await self._get_collection()
        data = await asyncio.get_event_loop().run_in_executor(None, lambda: col.get(include=["metadatas"]))
        metas = data.get("metadatas") or []
        grouped: Dict[str, Dict[str, Any]] = {}
        for m in metas:
            src = (m or {}).get("source", "unknown")
            if src not in grouped:
                grouped[src] = {
                    "source": src,
                    "path": (m or {}).get("path", src),
                    "chunks": 0,
                    "indexed_at": (m or {}).get("indexed_at", ""),
                }
            grouped[src]["chunks"] += 1
        return sorted(grouped.values(), key=lambda x: x.get("indexed_at", ""), reverse=True)

    async def delete_document(self, source_name: str) -> int:
        """Delete all indexed chunks for a document name."""
        col = await self._get_collection()
        loop = asyncio.get_event_loop()
        existing = await loop.run_in_executor(None, lambda: col.get(where={"source": source_name}))
        ids = existing.get("ids") or []
        if ids:
            await loop.run_in_executor(None, lambda: col.delete(ids=ids))
        return len(ids)


rag_service = RAGService()
