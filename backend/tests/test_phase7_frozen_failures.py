"""Replay the two failure rows from the versioned Phase 7 corpus."""

import json
from datetime import datetime
from pathlib import Path

import pytest
from sqlalchemy import select

from app.core.fact_extraction_models import FactExtractionRun
from app.core.fact_models import FactProposal, FactReview, FactVersion
from app.core.services.ai_provider import AIProviderError
from app.modules.cwi.models import DocumentAsset, DocumentChunk, SourceProposal
from tests.test_fact_extraction_workflow import workflow
from tests.test_fact_resolution_workflow import review
from tests.test_fact_status_workflow import entries, match, status_candidate


CORPUS = Path(__file__).resolve().parents[1] / "evaluation" / "phase7"


@pytest.mark.parametrize(("split", "case_id", "failure"), [
    ("development", "dev-brook-dock", "unindexed_document"),
    ("holdout", "hold-mist-radio", "provider_timeout"),
], ids=["brook-unindexed-document", "mist-provider-timeout"])
def test_frozen_failure_preserves_accepted_status(workflow, split, case_id, failure):
    w = workflow
    rows = (json.loads(line) for line in (CORPUS / f"{split}-v1.jsonl").read_text(encoding="utf8").splitlines())
    row, = (item for item in rows if item["id"] == case_id)
    assert row["failure_kind"] == failure and row["review"] == "NO_REVIEW"
    w.project.name = row["reference_project"]
    scope = row["reference_identity"]
    original = {"IN_PROGRESS": "in progress", "BLOCKED": "blocked"}[row["accepted_before"]]
    accepted_text = f"The {scope} is {original}."
    prior_raw, prior_email = w.email(accepted_text)
    prior_raw.title = prior_email.subject = scope
    prior_raw.received_at = prior_email.received_at = datetime.fromisoformat(row["accepted_source_time"])
    w.db.flush()
    w.provider.prepare_fact_bundle.return_value = {
        "summary": accepted_text, "evidence_text": accepted_text, "key_points": [],
        "facts": [status_candidate(accepted_text, subject=scope, value=row["accepted_before"], original=original)],
    }
    first = w.request("email", prior_email.id)
    assert first.status_code == 200, first.text
    candidate, = entries(first.json())
    proposal = match(w, candidate, canonical_key=scope)
    accepted = review(w, proposal)
    assert accepted.status_code == 200, accepted.text
    before = {model: set(w.db.scalars(select(model.id))) for model in (FactProposal, FactReview, SourceProposal)}
    head, = w.db.scalars(select(FactVersion)).all()
    head_id = head.id
    assert head.value_json == {"status": row["accepted_before"]}
    w.provider.prepare_fact_bundle.reset_mock()

    if failure == "unindexed_document":
        assert row["source_kind"] == "file" and row["text"] == ""
        document = DocumentAsset(organization_id=w.user.organization_id, uploaded_by=w.user.id,
            filename=row["title"], mime_type="text/plain", storage_key=case_id,
            checksum="0" * 64, processing_status="FAILED", failure_reason="Synthetic parser failure")
        w.db.add(document)
        w.db.flush()
        result = w.request("file", document.id)
        assert result.status_code == 409, result.text
        w.provider.prepare_fact_bundle.assert_not_called()
        w.db.refresh(document)
        assert document.processing_status == "FAILED" and document.storage_key == case_id
        assert w.db.scalar(select(DocumentChunk.id).where(DocumentChunk.document_asset_id == document.id)) is None
        assert w.db.scalar(select(FactExtractionRun.id).where(FactExtractionRun.source_id == document.id)) is None
    else:
        assert row["source_kind"] == "email"
        raw, email = w.email(row["text"])
        raw.title = email.subject = row["title"]
        raw.received_at = email.received_at = datetime.fromisoformat(row["source_time"])
        w.db.flush()

        def timed_out(*args):
            raise AIProviderError("Synthetic provider timeout") from TimeoutError("Synthetic request deadline")

        w.provider.prepare_fact_bundle.side_effect = timed_out
        result = w.request("email", email.id)
        assert result.status_code == 503, result.text
        w.provider.prepare_fact_bundle.assert_called_once()
        w.db.refresh(raw)
        assert raw.content == row["text"]
        receipt = w.db.scalars(select(FactExtractionRun).where(FactExtractionRun.source_id == email.id)).one()
        assert (receipt.status, receipt.error_code) == ("FAILED", "AI_UNAVAILABLE")
        assert receipt.output_json is None and receipt.proposal_ids == []

    w.db.expire_all()
    current, = w.db.scalars(select(FactVersion)).all()
    assert (current.id, current.status, current.value_json) == (head_id, "CURRENT", {"status": row["accepted_after"]})
    assert prior_raw.content == accepted_text
    for model, original_ids in before.items():
        assert set(w.db.scalars(select(model.id))) == original_ids
