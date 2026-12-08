"""RAG (Retrieval-Augmented Generation) indicator retriever.

Indexes curated markdown phishing indicators from rag/indicators/ using
structure-aware sentence-boundary chunking, SentenceTransformer ('all-MiniLM-L6-v2')
dense embeddings in ChromaDB, and Okapi BM25 lexical scoring fused via
Reciprocal Rank Fusion (RRF).
"""

from collections import Counter
import math
from pathlib import Path
import re
from typing import Any, Dict, List, Optional, Tuple

BASE_DIR = Path(__file__).resolve().parent.parent
DOCS_PATH = BASE_DIR / "rag" / "indicators"
CHROMA_PATH = BASE_DIR / "data" / "chroma_store"
COLLECTION_NAME = "phishing_indicators"
DEFAULT_MAX_CHARS = 450
DEFAULT_OVERLAP = 80


def parse_frontmatter(content: str) -> Tuple[Dict[str, str], str]:
    """Extract YAML-style metadata frontmatter and body from markdown."""
    metadata: Dict[str, str] = {}
    body = content.strip()
    if content.startswith("---"):
        parts = content.split("---", 2)
        if len(parts) >= 3:
            raw_meta, body = parts[1].strip(), parts[2].strip()
            for line in raw_meta.splitlines():
                if ":" in line:
                    k, v = line.split(":", 1)
                    metadata[k.strip()] = v.strip()
    return metadata, body


def _split_long_unit(unit: str, max_chars: int, overlap: int) -> List[str]:
    """Split an oversized text unit at word boundaries with sliding overlap."""
    words = unit.split()
    if not words:
        return []
    chunks: List[str] = []
    start = 0
    while start < len(words):
        current: List[str] = []
        length = 0
        idx = start
        while idx < len(words):
            word = words[idx]
            added = len(word) + (1 if current else 0)
            if current and length + added > max_chars:
                break
            current.append(word)
            length += added
            idx += 1
        chunks.append(" ".join(current))
        if idx >= len(words):
            break
        # Walk backwards from idx to retain ~overlap characters in next chunk
        back_len = 0
        next_start = idx
        while next_start > start + 1 and back_len < overlap:
            next_start -= 1
            back_len += len(words[next_start]) + 1
        start = max(start + 1, next_start)
    return chunks


def chunk_text(
    text: str,
    max_chars: int = DEFAULT_MAX_CHARS,
    overlap: int = DEFAULT_OVERLAP,
) -> List[str]:
    """Split markdown body into structure-aware, sentence-aligned overlapping chunks."""
    cleaned = text.strip()
    if not cleaned:
        return []
    if len(cleaned) <= max_chars:
        return [cleaned]

    paragraphs = [p.strip() for p in re.split(r"\n\s*\n+", cleaned) if p.strip()]
    sentences: List[str] = []
    for para in paragraphs:
        if para.startswith("#"):
            sentences.append(para)
        else:
            parts = [s.strip() for s in re.split(r"(?<=[.!?])\s+", para) if s.strip()]
            sentences.extend(parts)

    chunks: List[str] = []
    current_sents: List[str] = []

    for sent in sentences:
        if len(sent) > max_chars:
            if current_sents:
                chunks.append(" ".join(current_sents))
                current_sents = []
            chunks.extend(_split_long_unit(sent, max_chars, overlap))
            continue

        candidate = " ".join(current_sents + [sent]) if current_sents else sent
        if len(candidate) <= max_chars:
            current_sents.append(sent)
            continue

        if current_sents:
            chunks.append(" ".join(current_sents))
            # Retain trailing sentences fitting within overlap budget
            overlap_sents: List[str] = []
            overlap_len = 0
            for prev_sent in reversed(current_sents):
                added = len(prev_sent) + (1 if overlap_sents else 0)
                if overlap_sents and overlap_len + added > overlap:
                    break
                if len(prev_sent) <= max(overlap, int(max_chars * 0.45)):
                    overlap_sents.insert(0, prev_sent)
                    overlap_len += added
                else:
                    break
            current_sents = overlap_sents + [sent]
            # Guarantee bounded size even after overlap carryover
            while len(" ".join(current_sents)) > max_chars and len(current_sents) > 1:
                current_sents.pop(0)
        else:
            current_sents = [sent]

    if current_sents:
        final_chunk = " ".join(current_sents)
        if not chunks or not chunks[-1].endswith(final_chunk):
            chunks.append(final_chunk)

    return chunks


def tokenize(text: str) -> List[str]:
    """Tokenize text while preserving and decomposing slashed/hyphenated security terms."""
    raw_tokens = re.findall(r"[a-z0-9]+(?:[/-][a-z0-9]+)*", text.lower())
    tokens: List[str] = []
    for tok in raw_tokens:
        tokens.append(tok)
        if "/" in tok or "-" in tok:
            sub = [part for part in re.split(r"[/-]+", tok) if part]
            if len(sub) > 1:
                tokens.extend(sub)
    return tokens


class BM25Scorer:
    """Zero-dependency Okapi BM25 lexical scorer over indexed indicator chunks."""

    def __init__(self, documents: List[str], k1: float = 1.5, b: float = 0.75):
        self.k1 = k1
        self.b = b
        self.doc_tokens: List[List[str]] = [tokenize(doc) for doc in documents]
        self.doc_freqs: List[Counter] = [Counter(toks) for toks in self.doc_tokens]
        self.doc_lengths: List[int] = [len(toks) for toks in self.doc_tokens]
        self.num_docs = len(documents)
        self.avg_dl = (sum(self.doc_lengths) / self.num_docs) if self.num_docs else 1.0

        df: Counter = Counter()
        for freqs in self.doc_freqs:
            df.update(freqs.keys())

        self.idf: Dict[str, float] = {
            term: math.log(1.0 + (self.num_docs - freq + 0.5) / (freq + 0.5))
            for term, freq in df.items()
        }

    def score_subset(self, query: str, indices: Optional[List[int]] = None) -> List[Tuple[int, float]]:
        """Score a subset of corpus indices for a query, sorted by score descending."""
        q_tokens = tokenize(query)
        target_indices = indices if indices is not None else list(range(self.num_docs))
        results: List[Tuple[int, float]] = []

        for idx in target_indices:
            freqs = self.doc_freqs[idx]
            dl = self.doc_lengths[idx]
            score = 0.0
            for term in q_tokens:
                tf = freqs.get(term, 0)
                if tf == 0:
                    continue
                idf = self.idf.get(term, 0.0)
                denom = tf + self.k1 * (1.0 - self.b + self.b * (dl / self.avg_dl))
                score += idf * (tf * (self.k1 + 1.0)) / denom
            results.append((idx, score))

        results.sort(key=lambda item: item[1], reverse=True)
        return results


def reciprocal_rank_fusion(ranked_lists: List[List[str]], k_rrf: int = 60) -> Dict[str, float]:
    """Combine multiple ranked chunk ID lists using Reciprocal Rank Fusion."""
    scores: Dict[str, float] = {}
    for ranked in ranked_lists:
        for rank, item_id in enumerate(ranked, start=1):
            scores[item_id] = scores.get(item_id, 0.0) + 1.0 / (k_rrf + rank)
    return scores


class IndicatorRetriever:
    """Retrieves grounded phishing indicator documents filtered by attack tactic."""

    def __init__(
        self,
        docs_path: Path = DOCS_PATH,
        chroma_path: Path = CHROMA_PATH,
        max_chars: int = DEFAULT_MAX_CHARS,
        overlap: int = DEFAULT_OVERLAP,
        enable_vector_store: bool = True,
    ):
        self.docs_path = Path(docs_path)
        self.chroma_path = Path(chroma_path)
        self.max_chars = max_chars
        self.overlap = overlap
        self._initialized = False
        self.collection = None
        self._chunks: List[Dict[str, Any]] = []
        self._chunk_by_id: Dict[str, Dict[str, Any]] = {}
        self._fallback_docs: List[Dict[str, Any]] = []
        self._bm25: Optional[BM25Scorer] = None

        self._load_corpus_chunks()

        if enable_vector_store:
            try:
                import chromadb
                from sentence_transformers import SentenceTransformer

                self.chroma_path.mkdir(parents=True, exist_ok=True)
                self.encoder = SentenceTransformer("all-MiniLM-L6-v2")
                self.client = chromadb.PersistentClient(path=str(self.chroma_path))
                self.collection = self.client.get_or_create_collection(COLLECTION_NAME)
                self._ensure_indexed()
                self._initialized = True
            except Exception as exc:
                print(
                    f"[RAG Warning] Vector store init failed ({exc}); "
                    "using in-memory BM25 markdown retriever."
                )

    def _load_corpus_chunks(self) -> None:
        """Load markdown indicator docs, split into structure-aware chunks, and build BM25 index."""
        self._chunks = []
        self._chunk_by_id = {}
        self._fallback_docs = []

        if not self.docs_path.exists():
            print(f"[RAG Warning] Indicator docs directory {self.docs_path} not found.")
            self._bm25 = BM25Scorer([])
            return

        for md_file in sorted(self.docs_path.glob("*.md")):
            try:
                content = md_file.read_text(encoding="utf-8")
                meta, body = parse_frontmatter(content)
                doc_id = meta.get("id", md_file.stem)
                tactic = meta.get("tactic", "general").lower().strip()
                title = meta.get("title", md_file.stem.replace("_", " ").title())
                source = meta.get("source", "Cybersecurity Reference Guidelines")
                technique = meta.get("technique", "Phishing Pattern")

                self._fallback_docs.append({
                    "id": doc_id,
                    "tactic": tactic,
                    "title": title,
                    "source": source,
                    "technique": technique,
                    "text": body,
                    "snippet": body[:220] + ("..." if len(body) > 220 else ""),
                })

                doc_chunks = chunk_text(body, max_chars=self.max_chars, overlap=self.overlap)
                total_chunks = len(doc_chunks)
                for chunk_idx, c_text in enumerate(doc_chunks):
                    chunk_id = f"{doc_id}__chunk_{chunk_idx}"
                    record = {
                        "chunk_id": chunk_id,
                        "doc_id": doc_id,
                        "tactic": tactic,
                        "title": title,
                        "source": source,
                        "technique": technique,
                        "chunk_index": chunk_idx,
                        "total_chunks": total_chunks,
                        "chunk_text": c_text,
                        "body": body,
                        "search_text": f"{title}\n{technique}\n{c_text}",
                    }
                    self._chunks.append(record)
                    self._chunk_by_id[chunk_id] = record
            except Exception as exc:
                print(f"[RAG Warning] Could not read {md_file}: {exc}")

        self._bm25 = BM25Scorer([c["search_text"] for c in self._chunks])

    def index_corpus(self, rebuild: bool = False) -> int:
        """Embed and upsert all indicator chunks into ChromaDB."""
        if not self.collection:
            return len(self._chunks)

        if rebuild:
            try:
                self.client.delete_collection(COLLECTION_NAME)
            except Exception:
                pass
            self.collection = self.client.get_or_create_collection(COLLECTION_NAME)

        if not self._chunks:
            return 0

        ids = [c["chunk_id"] for c in self._chunks]
        docs = [c["search_text"] for c in self._chunks]
        metas = [
            {
                "doc_id": c["doc_id"],
                "tactic": c["tactic"],
                "title": c["title"],
                "source": c["source"],
                "technique": c["technique"],
                "chunk_index": c["chunk_index"],
                "total_chunks": c["total_chunks"],
                "chunk_text": c["chunk_text"],
                "body": c["body"],
            }
            for c in self._chunks
        ]
        embeddings = self.encoder.encode(docs).tolist()
        self.collection.upsert(
            ids=ids,
            documents=docs,
            embeddings=embeddings,
            metadatas=metas,
        )
        print(
            f"[RAG] Indexed {len(docs)} chunks across {len(self._fallback_docs)} "
            "phishing indicator documents into ChromaDB."
        )
        return len(docs)

    def _ensure_indexed(self) -> None:
        """Ensure ChromaDB matches the current chunked indicator corpus."""
        count = self.collection.count()
        if count == 0:
            self.index_corpus(rebuild=False)
            return

        # Auto-migrate if an older unchunked or stale index is present on disk
        sample = self.collection.peek(limit=1)
        sample_metas = sample.get("metadatas") or []
        has_chunk_schema = bool(sample_metas and "doc_id" in sample_metas[0])
        if not has_chunk_schema or count != len(self._chunks):
            self.index_corpus(rebuild=True)

    def _format_result(
        self,
        meta: Dict[str, Any],
        score: float,
        retrieval_mode: str,
    ) -> Dict[str, Any]:
        """Build a standardized indicator payload from chunk metadata."""
        body = meta.get("body", "")
        matched_chunk = meta.get("chunk_text", body)
        snippet_source = matched_chunk or body
        return {
            "id": meta.get("doc_id") or meta.get("id"),
            "tactic": meta.get("tactic"),
            "title": meta.get("title"),
            "source": meta.get("source"),
            "technique": meta.get("technique"),
            "text": body,
            "snippet": snippet_source[:220] + ("..." if len(snippet_source) > 220 else ""),
            "matched_chunk": matched_chunk,
            "chunk_index": meta.get("chunk_index", 0),
            "score": round(float(score), 4),
            "retrieval_mode": retrieval_mode,
        }

    def _bm25_candidates(self, tactic: str, search_query: str) -> List[Tuple[str, float]]:
        """Rank chunks within a tactic using BM25."""
        if not self._bm25 or not self._chunks:
            return []
        indices = [i for i, c in enumerate(self._chunks) if c["tactic"] == tactic]
        if not indices:
            indices = list(range(len(self._chunks)))
        scored = self._bm25.score_subset(search_query, indices=indices)
        return [(self._chunks[idx]["chunk_id"], score) for idx, score in scored]

    def _dense_candidates(self, tactic: str, search_query: str, n_results: int) -> List[Tuple[str, Dict[str, Any], float]]:
        """Query ChromaDB for dense semantic chunk candidates."""
        if not self._initialized or not self.collection:
            return []
        query_embedding = self.encoder.encode([search_query]).tolist()
        has_tactic = any(c["tactic"] == tactic for c in self._chunks)
        query_kwargs: Dict[str, Any] = {
            "query_embeddings": query_embedding,
            "n_results": n_results,
        }
        if has_tactic:
            query_kwargs["where"] = {"tactic": tactic}

        results = self.collection.query(**query_kwargs)
        ids_list = (results.get("ids") or [[]])[0]
        metas_list = (results.get("metadatas") or [[]])[0]
        dists_list = (results.get("distances") or [[]])[0]

        candidates: List[Tuple[str, Dict[str, Any], float]] = []
        for idx, meta in enumerate(metas_list):
            chunk_id = ids_list[idx] if idx < len(ids_list) else meta.get("doc_id", str(idx))
            dist = dists_list[idx] if idx < len(dists_list) else 0.0
            sim_score = 1.0 / (1.0 + max(0.0, float(dist)))
            candidates.append((chunk_id, meta, sim_score))
        return candidates

    def retrieve(
        self,
        tactic: str,
        query: Optional[str] = None,
        k: int = 3,
        mode: str = "hybrid",
    ) -> List[Dict[str, Any]]:
        """Retrieve top-k deduplicated indicator documents for a tactic and query."""
        tactic = tactic.lower().strip()
        search_query = (
            query.strip()
            if query and query.strip()
            else f"phishing indicators for {tactic} attacks and exploitation patterns"
        )
        requested_mode = mode.lower().strip()
        if requested_mode not in {"hybrid", "dense", "bm25"}:
            requested_mode = "hybrid"

        if not self._chunks:
            return []

        bm25_ranked = self._bm25_candidates(tactic, search_query)
        dense_ranked: List[Tuple[str, Dict[str, Any], float]] = []
        if requested_mode in {"hybrid", "dense"} and self._initialized:
            try:
                dense_ranked = self._dense_candidates(tactic, search_query, n_results=max(k * 4, 8))
            except Exception as exc:
                print(f"[RAG Warning] Chroma query failed ({exc}); using BM25 fallback.")

        if requested_mode == "dense" and dense_ranked:
            return self._deduplicate_docs(
                [(cid, meta, score) for cid, meta, score in dense_ranked],
                k=k,
                retrieval_mode="dense",
            )

        if requested_mode == "hybrid" and dense_ranked:
            dense_ids = [cid for cid, _, _ in dense_ranked]
            bm25_positive_ids = [cid for cid, score in bm25_ranked if score > 0.0]
            ranked_inputs = [dense_ids] + ([bm25_positive_ids] if bm25_positive_ids else [])
            rrf_scores = reciprocal_rank_fusion(ranked_inputs)
            meta_lookup = {cid: meta for cid, meta, _ in dense_ranked}
            for cid in rrf_scores:
                if cid not in meta_lookup and cid in self._chunk_by_id:
                    meta_lookup[cid] = self._chunk_by_id[cid]

            fused_ordered = sorted(rrf_scores.items(), key=lambda item: item[1], reverse=True)
            candidates = [
                (cid, meta_lookup[cid], score)
                for cid, score in fused_ordered
                if cid in meta_lookup
            ]
            return self._deduplicate_docs(candidates, k=k, retrieval_mode="hybrid")

        # BM25-only mode or automatic fallback when ChromaDB is unavailable
        fallback_mode = "bm25" if requested_mode == "bm25" else "bm25_fallback"
        candidates = [
            (cid, self._chunk_by_id[cid], score)
            for cid, score in bm25_ranked
            if cid in self._chunk_by_id
        ]
        return self._deduplicate_docs(candidates, k=k, retrieval_mode=fallback_mode)

    def _deduplicate_docs(
        self,
        candidates: List[Tuple[str, Dict[str, Any], float]],
        k: int,
        retrieval_mode: str,
    ) -> List[Dict[str, Any]]:
        """Keep the highest-scoring chunk per parent document up to k documents."""
        seen_docs = set()
        results: List[Dict[str, Any]] = []
        for _, meta, score in candidates:
            doc_id = meta.get("doc_id") or meta.get("id")
            if not doc_id or doc_id in seen_docs:
                continue
            seen_docs.add(doc_id)
            results.append(self._format_result(meta, score=score, retrieval_mode=retrieval_mode))
            if len(results) >= k:
                break
        return results


_retriever_instance: Optional[IndicatorRetriever] = None


def get_retriever(force_reload: bool = False) -> IndicatorRetriever:
    """Return the cached singleton IndicatorRetriever instance."""
    global _retriever_instance
    if _retriever_instance is None or force_reload:
        _retriever_instance = IndicatorRetriever()
    return _retriever_instance
