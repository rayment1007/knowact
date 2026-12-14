"""Offline, controlled vectors exercise the real index, ranking and consumer routes."""
from uuid import uuid4


from sqlalchemy import func, select

from app.config import get_settings
from app.core.models import ClassificationResult, KnowledgeItem, SourceItem, User
from app.core.services import fact_extraction_service
from app.core.services.semantic_search import SemanticSearch
from app.modules.cwi.dependencies import embedding_provider
from app.modules.cwi.models import CalendarSource, DocumentAsset, DocumentChunk, WorkspaceSearchVector
from tests.test_fact_memory_service import _approve, memory
from tests.test_copilot_fact_memory import ask, ready
from tests.test_cwi_copilot_routes import cwi_client


class ConceptEmbeddings:
    dimension = 3

    def __init__(self):
        self.requests = []

    def embed(self, texts):
        self.requests.append(list(texts))
        return [[1.0, 0.0, 0.0] if any(w in s.lower() for w in ("rail", "locomotive", "train", "uat"))
                else [0.0, 1.0, 0.0] for s in texts]


def index(m, embeddings):
    return SemanticSearch(m.db, m.user.organization_id, m.user.id, embeddings, get_settings())


def test_cross_source_ranking_live_privacy_project_and_refresh(memory):
    m, embed = memory, ConceptEmbeddings()
    org, owner = m.user.organization_id, m.user.id
    proposal, email_source, email = m.proposal("UAT review is on 17 September 2026.")
    _approve(m, proposal)
    note = SourceItem(organization_id=org, created_by=owner, source_type="MANUAL", title="Route details",
        content="." * 3650 + " rail")
    event = CalendarSource(organization_id=org, integration_connection_id=m.connection.id, google_event_id="s1",
        title="Railyard departure", description="Catch this service", starts_at="2026-10-01")
    fact = KnowledgeItem(organization_id=org, workspace_owner_id=owner, business_entity_id=m.project.id,
        status="CONFIRMED", summary="Purchase a rail pass", evidence_text="The operator recommends it.", knowledge_type="CONTEXT")
    doc = DocumentAsset(organization_id=org, uploaded_by=owner, processing_status="INDEXED", filename="Schedule.txt",
        mime_type="text/plain", checksum=uuid4().hex * 2, storage_key=uuid4().hex)
    peer = User(organization_id=org, email=f"{uuid4().hex}@example.test", full_name="Peer", password_hash="test", role="MEMBER")
    m.db.add_all([note,event,fact,doc,peer]); m.db.flush()
    other = SourceItem(organization_id=org, created_by=peer.id, source_type="MANUAL",title="Private",
        content="Other owner's rail file")
    secret = SourceItem(organization_id=org, created_by=owner, source_type="MANUAL",title="Secret",
        content="Classified rail record")
    m.db.add_all([other,secret, DocumentChunk(organization_id=org, document_asset_id=doc.id, chunk_index=0,
        text="Locomotive platform access", metadata_json={"business_entity_id": str(m.project.id)})]); m.db.flush()
    m.db.add(ClassificationResult(source_item_id=secret.id, relevance="WORK_RELATED", business_category="OTHER",
        sensitivity="HIGHLY_SENSITIVE", confidence=1, reasons=[], evidence_spans=[], status="CONFIRMED")); m.db.flush()
    service = index(m, embed)
    assert service.search("train") == [] and not embed.requests
    assert service.refresh(2) == {"indexed": 2, "has_more": True}
    while service.refresh(2)["has_more"]:
        pass
    assert service.refresh() == {"indexed": 0, "has_more": False}
    assert not any("Classified" in text or "Other owner's" in text for batch in embed.requests for text in batch)
    hits = service.search("train")
    assert {x["kind"] for x in hits} == {"email", "note", "calendar", "file", "knowledge", "fact"}
    assert len(hits) == 6 and next(x for x in hits if x["kind"] == "file")["path"].endswith("#chunk-0")
    scoped = service.search("train", project=m.project.id)
    assert {x["kind"] for x in scoped} == {"email","knowledge","file","fact"}
    assert service.search("train", project=uuid4()) == []
    assert service.search("train", kinds={"note"})[0]["id"] == str(note.id)
    note.content = "routine ledger"; doc.sensitivity = "HIGHLY_SENSITIVE"
    m.db.delete(event); m.db.flush()
    assert {x["kind"] for x in service.search("train")} == {"email","fact","knowledge"}
    assert service.refresh()["indexed"] == 1
    assert len(service.search("ledger", kinds={"note"})) == 1
    assert m.db.scalar(select(func.count()).select_from(WorkspaceSearchVector)) == 4


def test_routes_and_copilot_semantic_fact_version(ready, monkeypatch):
    client, m = ready
    monkeypatch.setattr(fact_extraction_service, "enabled", lambda *args: True)
    embed = ConceptEmbeddings()
    client.app.dependency_overrides[embedding_provider] = lambda: embed
    proposal, _, _ = m.proposal("UAT review is on 17 September 2026.")
    _approve(m, proposal)
    assert client.get("/api/workspace/search?q=train").json()["total"] == 0
    assert client.post("/api/workspace/search-index/refresh").json()["indexed"] == 2
    related = client.get("/api/workspace/search/related?q=train&kind=fact").json()
    assert [(x["id"], x["status"]) for x in related] == [(str(proposal.result_version_id), "CURRENT")]
    response = ask(client, "When is the train date?", business_entity_id=str(m.project.id))
    assert [x["fact_version_id"] for x in response["citations"]] == [str(proposal.result_version_id)]
    assert response["citations"][0]["evidence_id"] == str(proposal.evidence_id)
