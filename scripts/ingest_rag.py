"""Build or rebuild the local Chroma index from rag/indicators markdown files."""

import argparse
from pathlib import Path
import sys

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from rag.retriever import get_retriever


def main() -> None:
    parser = argparse.ArgumentParser(description="Ingest phishing indicator docs into ChromaDB.")
    parser.add_argument(
        "--rebuild",
        action="store_true",
        help="Delete and recreate the Chroma collection before indexing.",
    )
    args = parser.parse_args()

    retriever = get_retriever(force_reload=True)
    if args.rebuild and getattr(retriever, "collection", None) is not None:
        chunk_count = retriever.index_corpus(rebuild=True)
    elif getattr(retriever, "collection", None) is not None:
        chunk_count = retriever.collection.count()
    else:
        chunk_count = len(getattr(retriever, "_chunks", []))

    doc_count = len(getattr(retriever, "_fallback_docs", []))
    print(f"RAG knowledge base ready: {chunk_count} chunks across {doc_count} indicator documents.")


if __name__ == "__main__":
    main()
