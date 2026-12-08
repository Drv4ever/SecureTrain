from pathlib import Path

import llm.service as llm_service
from llm.service import build_feedback_query, generate_feedback
from rag.retriever import IndicatorRetriever, chunk_text, parse_frontmatter


def test_parse_frontmatter_and_structure_aware_chunking():
    sample = (
        "---\n"
        "id: sample_01\n"
        "tactic: urgency\n"
        "title: Sample Indicator\n"
        "source: NIST\n"
        "technique: Time Pressure\n"
        "---\n"
        "First sentence explains the lure mechanism in clear detail for staff. "
        "Second sentence describes why attackers compress the response window. "
        "Third sentence outlines the verification steps employees should take out of band. "
        "Fourth sentence summarizes enterprise portal policies and warning cues."
    )
    meta, body = parse_frontmatter(sample)
    assert meta["id"] == "sample_01"
    assert meta["tactic"] == "urgency"

    chunks = chunk_text(body, max_chars=180, overlap=50)
    assert len(chunks) >= 2
    assert all(len(chunk) <= 180 for chunk in chunks)
    # Overlap preserves context across adjacent chunks
    assert any(word in chunks[1] for word in chunks[0].split()[-5:])


def test_bm25_fallback_differentiates_scenarios_within_same_tactic():
    retriever = IndicatorRetriever(enable_vector_store=False)
    assert len(retriever._fallback_docs) == 24

    cicd_hits = retriever.retrieve(
        "urgency",
        query="Deployment Token Rotation Required | CI/CD build pipeline blockage GitHub OAuth",
        k=3,
    )
    hr_hits = retriever.retrieve(
        "urgency",
        query="Annual Benefits Enrollment Closes at 5:00 PM | healthcare coverage HR deadline",
        k=3,
    )

    assert len(cicd_hits) == 3
    assert len(hr_hits) == 3
    assert cicd_hits[0]["id"] == "urgency_04"
    assert hr_hits[0]["id"] == "urgency_03"
    assert all(hit["tactic"] == "urgency" for hit in cicd_hits + hr_hits)
    assert len({hit["id"] for hit in cicd_hits}) == 3


def test_hybrid_chroma_retriever_with_temp_store(tmp_path: Path):
    retriever = IndicatorRetriever(chroma_path=tmp_path / "chroma_test")
    hits = retriever.retrieve(
        "invoice",
        query="Updated Wire Instructions for PO-9014 | fraudulent vendor ACH bank redirection",
        k=3,
        mode="hybrid",
    )
    assert len(hits) == 3
    assert hits[0]["id"] == "invoice_01"
    assert all(hit["tactic"] == "invoice" for hit in hits)


def test_generate_feedback_passes_contextual_scenario_query(monkeypatch):
    monkeypatch.setattr(llm_service, "GROQ_API_KEY", "")
    captured = {}

    class SpyRetriever:
        def retrieve(self, tactic, query=None, k=3):
            captured["tactic"] = tactic
            captured["query"] = query
            captured["k"] = k
            return [
                {
                    "id": "urgency_04",
                    "tactic": tactic,
                    "title": "Immediate CI/CD and Pipeline Blockage",
                    "source": "MITRE ATT&CK T1566",
                    "text": "Critical infrastructure credentials should never be re-authenticated via email alerts.",
                    "snippet": "Critical infrastructure credentials should never be re-authenticated via email alerts.",
                }
            ]

    feedback_text, docs = generate_feedback(
        tactic="urgency",
        response="report",
        indicators=["artificial 30-minute deadline", "unverified OAuth link"],
        retriever=SpyRetriever(),
        scenario_subject="[CRITICAL] Deployment Token Rotation Required Within 30 Minutes",
        scenario_body="Developer keys will expire and freeze CI/CD pipeline runners.",
    )

    query_str = build_feedback_query(
        "urgency",
        ["artificial 30-minute deadline", "unverified OAuth link"],
        "[CRITICAL] Deployment Token Rotation Required Within 30 Minutes",
        "Developer keys will expire and freeze CI/CD pipeline runners.",
    )
    assert captured["tactic"] == "urgency"
    assert captured["query"] == query_str
    assert "Deployment Token Rotation" in captured["query"]
    assert len(docs) == 1
    assert "Immediate CI/CD and Pipeline Blockage" in feedback_text
