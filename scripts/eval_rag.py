"""Offline RAG Evaluation Suite: Retrieval Accuracy & Feedback Groundedness.

Evaluates IndicatorRetriever across 36 labeled phishing scenario queries in
rag/eval_dataset.json (24 direct scenario queries + 12 paraphrased hard queries), comparing:
1. Uncontextualized baseline (tactic-only query, representing the pre-fix behavior)
2. BM25 lexical retrieval
3. Dense semantic retrieval (ChromaDB + all-MiniLM-L6-v2)
4. Hybrid RRF retrieval (Dense + BM25)

Also runs an automated groundedness check on post-round feedback generation.

Run:
    python scripts/eval_rag.py
"""

import argparse
import json
from pathlib import Path
import re
import sys
from typing import Any, Dict, List

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from llm.service import generate_feedback
from rag.retriever import IndicatorRetriever

EVAL_DATASET_PATH = ROOT_DIR / "rag" / "eval_dataset.json"
OUTPUT_PATH = ROOT_DIR / "results" / "rag_eval_summary.json"


def evaluate_retrieval_mode(
    retriever: IndicatorRetriever,
    dataset: List[Dict[str, Any]],
    mode: str,
    use_query: bool = True,
    k: int = 3,
) -> Dict[str, Any]:
    """Compute Hit Rate@1, Hit Rate@K, MRR@K, Precision@K, and tactic consistency."""
    hit_at_1 = 0
    hit_at_k = 0
    reciprocal_ranks: List[float] = []
    precisions: List[float] = []
    tactic_matches = 0
    total_retrieved = 0
    misses: List[Dict[str, Any]] = []

    for case in dataset:
        expected = set(case["expected_doc_ids"])
        query = case["query"] if use_query else None
        results = retriever.retrieve(case["tactic"], query=query, k=k, mode=mode)
        retrieved_ids = [r["id"] for r in results]

        if retrieved_ids and retrieved_ids[0] in expected:
            hit_at_1 += 1

        first_hit_rank = None
        relevant_in_k = 0
        for rank, doc_id in enumerate(retrieved_ids, start=1):
            if doc_id in expected:
                relevant_in_k += 1
                if first_hit_rank is None:
                    first_hit_rank = rank

        if first_hit_rank is not None:
            hit_at_k += 1
            reciprocal_ranks.append(1.0 / first_hit_rank)
        else:
            reciprocal_ranks.append(0.0)
            misses.append({
                "case_id": case["case_id"],
                "expected": list(expected),
                "got": retrieved_ids,
            })

        precisions.append(relevant_in_k / max(1, len(retrieved_ids)))
        for r in results:
            total_retrieved += 1
            if r.get("tactic") == case["tactic"]:
                tactic_matches += 1

    n = len(dataset)
    return {
        "queries": n,
        "k": k,
        "hit_rate_at_1": round(hit_at_1 / n, 4) if n else 0.0,
        f"hit_rate_at_{k}": round(hit_at_k / n, 4) if n else 0.0,
        f"mrr_at_{k}": round(sum(reciprocal_ranks) / n, 4) if n else 0.0,
        f"precision_at_{k}": round(sum(precisions) / n, 4) if n else 0.0,
        "tactic_consistency": round(tactic_matches / total_retrieved, 4) if total_retrieved else 0.0,
        "misses": misses,
    }


def evaluate_feedback_groundedness(
    retriever: IndicatorRetriever,
    dataset: List[Dict[str, Any]],
) -> Dict[str, Any]:
    """Verify post-round feedback cites retrieved context and contains no ungrounded URLs."""
    # Sample one scenario per tactic across report and click actions
    sample_cases = []
    seen_tactics = set()
    for case in dataset:
        if case["tactic"] not in seen_tactics:
            seen_tactics.add(case["tactic"])
            sample_cases.append(case)

    checks = []
    passed = 0
    for idx, case in enumerate(sample_cases):
        action = "report" if idx % 2 == 0 else "click"
        indicators = [p.strip() for p in case["query"].split("|")[1].split(";")] if "|" in case["query"] else []
        feedback_text, retrieved_docs = generate_feedback(
            tactic=case["tactic"],
            response=action,
            indicators=indicators,
            retriever=retriever,
            scenario_subject=case["subject"],
            scenario_body=case["query"],
        )

        has_context = len(retrieved_docs) > 0
        tactic_aligned = all(d.get("tactic") == case["tactic"] for d in retrieved_docs)
        top_title = retrieved_docs[0].get("title", "") if retrieved_docs else ""
        # Check groundedness: feedback cites top doc title or key words from retrieved text
        top_words = {
            w for w in re.findall(r"[a-z]{5,}", (retrieved_docs[0].get("text", "") if retrieved_docs else "").lower())
        }
        fb_words = set(re.findall(r"[a-z]{5,}", feedback_text.lower()))
        lexical_overlap = len(top_words & fb_words) >= 2 or (top_title.lower() in feedback_text.lower())
        no_ungrounded_urls = "http://" not in feedback_text and "https://" not in feedback_text

        is_ok = bool(feedback_text.strip()) and has_context and tactic_aligned and lexical_overlap and no_ungrounded_urls
        if is_ok:
            passed += 1

        checks.append({
            "case_id": case["case_id"],
            "action": action,
            "top_retrieved_id": retrieved_docs[0]["id"] if retrieved_docs else None,
            "expected_id": case["expected_doc_ids"][0],
            "has_context": has_context,
            "tactic_aligned": tactic_aligned,
            "grounded_overlap": lexical_overlap,
            "no_ungrounded_urls": no_ungrounded_urls,
            "passed": is_ok,
        })

    return {
        "samples_checked": len(checks),
        "samples_passed": passed,
        "pass_rate": round(passed / len(checks), 4) if checks else 0.0,
        "details": checks,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Evaluate SecureTrain RAG retrieval and groundedness.")
    parser.add_argument("--k", type=int, default=3, help="Retrieval cutoff K (default: 3).")
    args = parser.parse_args()

    dataset = json.loads(EVAL_DATASET_PATH.read_text(encoding="utf-8"))
    retriever = IndicatorRetriever()

    vector_ready = getattr(retriever, "_initialized", False)
    chunk_count = retriever.collection.count() if getattr(retriever, "collection", None) else len(retriever._chunks)

    modes = [
        ("uncontextualized_baseline", "dense" if vector_ready else "bm25", False),
        ("bm25_only", "bm25", True),
    ]
    if vector_ready:
        modes.extend([
            ("dense_semantic", "dense", True),
            ("hybrid_rrf", "hybrid", True),
        ])

    retrieval_results: Dict[str, Any] = {}
    for label, mode, use_query in modes:
        retrieval_results[label] = evaluate_retrieval_mode(
            retriever, dataset, mode=mode, use_query=use_query, k=args.k
        )

    groundedness = evaluate_feedback_groundedness(retriever, dataset)

    summary = {
        "vector_store_active": vector_ready,
        "embedding_model": "all-MiniLM-L6-v2" if vector_ready else "none (BM25 fallback)",
        "chunk_max_chars": retriever.max_chars,
        "chunk_overlap": retriever.overlap,
        "indexed_chunks": chunk_count,
        "indexed_documents": len(retriever._fallback_docs),
        "retrieval": retrieval_results,
        "feedback_groundedness": groundedness,
    }

    OUTPUT_PATH.parent.mkdir(parents=True, exist_ok=True)
    OUTPUT_PATH.write_text(json.dumps(summary, indent=2), encoding="utf-8")

    print(f"RAG Evaluation Summary (chunks={chunk_count}, docs={len(retriever._fallback_docs)}, vector_store={vector_ready})")
    print("-" * 78)
    print(f"{'Mode':<28} {'Hit@1':>8} {'Hit@' + str(args.k):>8} {'MRR@' + str(args.k):>8} {'Prec@' + str(args.k):>8} {'Tactic':>8}")
    print("-" * 78)
    for label, metrics in retrieval_results.items():
        print(
            f"{label:<28} "
            f"{metrics['hit_rate_at_1']:>8.1%} "
            f"{metrics[f'hit_rate_at_{args.k}']:>8.1%} "
            f"{metrics[f'mrr_at_{args.k}']:>8.3f} "
            f"{metrics[f'precision_at_{args.k}']:>8.3f} "
            f"{metrics['tactic_consistency']:>8.1%}"
        )
    print("-" * 78)
    print(f"Feedback Groundedness Check: {groundedness['samples_passed']}/{groundedness['samples_checked']} passed ({groundedness['pass_rate']:.1%})")
    print(f"Saved full report to: {OUTPUT_PATH}")


if __name__ == "__main__":
    main()
