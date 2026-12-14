"""Exercise actual document parsers and the boundary between sync and extraction."""
from io import BytesIO
from uuid import UUID

import pytest
from docx import Document
from pypdf import PdfWriter
from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject

from app.config import get_settings
from app.core.fact_extraction_models import FactExtractionRun
from app.core.fact_models import FactProposal, FactVersion
from app.modules.cwi.dependencies import embedding_provider, gmail_client, google_oauth_client, storage_backend
from app.modules.cwi.models import DocumentChunk
from app.modules.cwi.services.embedding import FakeEmbeddingProvider
from app.modules.cwi.services.gmail_client import FakeGmailClient
from app.modules.cwi.services.google_oauth import FakeGoogleOAuthClient
from app.modules.cwi.services.storage import LocalFilesystemStorage
from tests.test_cwi_document_routes import _upload
from tests.test_cwi_gmail_routes import _connect_gmail, _msg, _TEST_KEY
from tests.test_fact_deadline_workflow import count, detail
from tests.test_fact_extraction_workflow import workflow


STATEMENT = "UAT review is on 18 September 2026."


def document_fixture(extension):
    if extension == "txt":
        return STATEMENT.encode("utf-8"), "text/plain"
    output = BytesIO()
    if extension == "docx":
        document = Document()
        document.add_paragraph(STATEMENT)
        document.save(output)
        return output.getvalue(), "application/vnd.openxmlformats-officedocument.wordprocessingml.document"

    return pdf_fixture(STATEMENT), "application/pdf"


def pdf_fixture(*pages):
    font = DictionaryObject({
        NameObject("/Type"): NameObject("/Font"),
        NameObject("/Subtype"): NameObject("/Type1"),
        NameObject("/BaseFont"): NameObject("/Helvetica"),
    })
    pdf = PdfWriter()
    for text in pages:
        page = pdf.add_blank_page(width=400, height=200)
        if not text:
            continue
        page[NameObject("/Resources")] = DictionaryObject({
            NameObject("/Font"): DictionaryObject({NameObject("/F1"): font}),
        })
        content = DecodedStreamObject()
        content.set_data(f"BT /F1 12 Tf 20 150 Td ({text}) Tj ET".encode("ascii"))
        page.replace_contents(content)
    output = BytesIO()
    pdf.write(output)
    return output.getvalue()


@pytest.fixture()
def document_workflow(workflow, tmp_path, monkeypatch):
    overrides = workflow.client.app.dependency_overrides
    monkeypatch.setitem(overrides, storage_backend, lambda: LocalFilesystemStorage(tmp_path / "files"))
    monkeypatch.setitem(overrides, embedding_provider, lambda: FakeEmbeddingProvider(dimension=32))
    return workflow


def process_document(w, filename, raw, mime_type):
    uploaded = _upload(w.client, filename=filename, body=raw, content_type=mime_type)
    assert uploaded.status_code == 201, uploaded.text
    asset_id = uploaded.json()["id"]
    processed = w.client.post(f"/api/documents/{asset_id}/process")
    assert processed.status_code == 200 and processed.json()["processing_status"] == "INDEXED", processed.text
    return asset_id


@pytest.mark.parametrize("extension", ["pdf", "docx", "txt"])
def test_selected_file_uses_real_parsed_text_and_preserves_evidence_locator(document_workflow, extension):
    w = document_workflow
    raw, mime_type = document_fixture(extension)
    asset_id = process_document(w, f"uat.{extension}", raw, mime_type)
    assert count(w, FactExtractionRun) == 0
    w.provider.prepare_fact_bundle.assert_not_called()

    selected = w.request("file", asset_id)
    assert selected.status_code == 200, selected.text
    item, = selected.json()["fact_extraction"]["candidates"]
    assert item["value_date"] == "2026-09-18" and item["evidence_text"] == STATEMENT
    assert item["proposal_status"] == "PENDING" and count(w, FactVersion) == 0
    evidence = detail(w, item)["evidence"]
    assert evidence["source"]["source_kind"] == "file"
    location = evidence["locator_json"]
    chunk, = location["chunks"]
    assert chunk["page_number"] == (1 if extension == "pdf" else None)
    stored_chunk = w.db.get(DocumentChunk, UUID(chunk["chunk_id"]))
    assert stored_chunk.document_asset_id == UUID(asset_id)
    start, end = location["start"] - chunk["start"], location["end"] - chunk["start"]
    assert stored_chunk.text[start:end] == STATEMENT
    w.provider.prepare_fact_bundle.assert_called_once()


def test_pdf_evidence_retains_its_real_page_number_after_blank_page(document_workflow):
    w = document_workflow
    raw = pdf_fixture("Project notes.", "", STATEMENT)
    asset_id = process_document(w, "paged-uat.pdf", raw, "application/pdf")
    selected = w.request("file", asset_id)
    assert selected.status_code == 200, selected.text
    item, = selected.json()["fact_extraction"]["candidates"]
    location = detail(w, item)["evidence"]["locator_json"]
    assert [(chunk["chunk_index"], chunk["page_number"]) for chunk in location["chunks"]] == [(0, 1), (1, 3)]
    chunk = next(chunk for chunk in location["chunks"]
        if chunk["start"] <= location["start"] < location["end"] <= chunk["end"])
    assert chunk["page_number"] == 3
    assert item["evidence_text"] == STATEMENT and count(w, FactVersion) == 0


def test_gmail_sync_does_not_trigger_project_extraction(workflow, monkeypatch):
    w = workflow
    monkeypatch.setattr(get_settings(), "token_encryption_key", _TEST_KEY)
    fixture = FakeGmailClient([_msg("phase3-statement", subject="UAT review", body=STATEMENT)])
    overrides = w.client.app.dependency_overrides
    monkeypatch.setitem(overrides, gmail_client, lambda: fixture)
    monkeypatch.setitem(overrides, google_oauth_client, lambda: FakeGoogleOAuthClient())
    connection_id = _connect_gmail(w.client)

    synced = w.client.post(f"/api/gmail/{connection_id}/sync-now")
    assert synced.status_code == 200 and synced.json()["records_created"] == 1, synced.text
    assert count(w, FactExtractionRun) == count(w, FactProposal) == count(w, FactVersion) == 0
    w.provider.prepare_fact_bundle.assert_not_called()

    message, = w.client.get("/api/gmail/messages").json()
    selected = w.request("email", message["id"])
    assert selected.status_code == 200, selected.text
    item, = selected.json()["fact_extraction"]["candidates"]
    assert item["evidence_text"] == STATEMENT and item["proposal_status"] == "PENDING"
    assert count(w, FactExtractionRun) == count(w, FactProposal) == 1
    assert count(w, FactVersion) == 0
    w.provider.prepare_fact_bundle.assert_called_once()
