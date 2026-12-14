"""Workspace search preserves state, source provenance and personal boundaries."""
from datetime import datetime, timezone
from uuid import uuid4

from app.core.fact_models import FactEvidence, FactEvidenceLink, FactSourceSnapshot, FactVersion
from app.core.models import SourceItem, User
from app.core.services import fact_extraction_service
from tests.test_fact_memory_routes import facts_client, _graph
from tests.test_fact_workspace_views import _candidate, _lineage


def support(db, user, identity, proposal, version):
    row = FactEvidenceLink(organization_id=user.organization_id, workspace_owner_id=user.id,
        identity_id=identity.id, version_id=version.id, evidence_id=proposal.evidence_id,
        evidence_key=uuid4().hex * 2)
    db.add(row); db.flush()


def test_search_labels_current_history_and_unresolved_without_losing_raw_sources(facts_client, db_session, seeded_user, monkeypatch):
    db, user = db_session, seeded_user["user"]
    monkeypatch.setattr(fact_extraction_service, "enabled", lambda: True)
    project, identity, pending, old = _graph(db, user, "UAT 100% project")
    old.status = "SUPERSEDED"
    support(db, user, identity, pending, old)
    current = FactVersion(organization_id=user.organization_id, workspace_owner_id=user.id,
        identity_id=identity.id, version_number=2, value_json={"date": "2026-09-19", "precision": "DATE"},
        predecessor_id=old.id, approved_by=user.id)
    db.add(current); db.flush()
    support(db, user, identity, pending, current)
    pending.status, pending.relationship, pending.comparison_ready = "UNRESOLVED", "CONFLICT", True
    raw = SourceItem(organization_id=user.organization_id, created_by=user.id,
        source_type="MANUAL", title="Raw UAT message", content="The original UAT source remains searchable.")
    peer = User(organization_id=user.organization_id, email=f"{uuid4().hex}@private.test",
        full_name="Peer", password_hash="unused", role="MEMBER")
    db.add_all([raw, peer]); db.flush()
    _, hidden_identity, hidden_pending, hidden_version = _graph(db, peer, "Private UAT")
    support(db, peer, hidden_identity, hidden_pending, hidden_version)
    db.flush()

    data = facts_client.get("/api/workspace/search?q=UAT").json()
    assert data["fact_memory_enabled"] is True
    assert data["total"] == 4 and {row["kind"] for row in data["items"]} == {"fact", "note"}
    facts = {row["status"]: row for row in data["items"] if row["kind"] == "fact"}
    assert set(facts) == {"CURRENT", "SUPERSEDED", "UNRESOLVED"}
    for state, row in facts.items():
        assert row["project_name"] == project.name and row["identity_id"] == str(identity.id)
        assert row["source_fingerprint"] == "b" * 64 and row["evidence_id"] == str(pending.evidence_id)
        if state == "UNRESOLVED":
            assert row["proposal_id"] == str(pending.id) and row["version_id"] is None
            assert row["path"].endswith(f"memory=needs_review&fact=proposal:{pending.id}")
        else:
            expected = current if state == "CURRENT" else old
            view = "current" if state == "CURRENT" else "history"
            assert row["version_id"] == str(expected.id) and row["proposal_id"] is None
            assert row["path"].endswith(f"memory={view}&fact=version:{expected.id}")
    assert facts_client.get("/api/workspace/search?q=UAT&kind=fact").json()["total"] == 3
    assert facts_client.get("/api/workspace/search?q=Private").json()["total"] == 0
    assert facts_client.get("/api/workspace/search", params={"q": "%", "kind": "fact"}).json()["total"] == 3
    assert facts_client.get("/api/workspace/search", params={"q": "_", "kind": "fact"}).json()["total"] == 0
    first = facts_client.get("/api/workspace/search?q=UAT&limit=2").json()
    second = facts_client.get("/api/workspace/search?q=UAT&limit=2&offset=2").json()
    assert first["has_more"] and not second["has_more"]
    assert {row["id"] for row in first["items"]}.isdisjoint(row["id"] for row in second["items"])
    assert facts_client.get("/api/workspace/search?q=2026-09-19&kind=fact").json()["items"][0]["id"] == str(current.id)


def test_search_keeps_retained_evidence_label_and_excludes_purged_content(facts_client, db_session, seeded_user, monkeypatch):
    db, user = db_session, seeded_user["user"]
    monkeypatch.setattr(fact_extraction_service, "enabled", lambda: True)
    _, identity, pending, head = _graph(db, user, "Retained")
    support(db, user, identity, pending, head)
    evidence = db.get(FactEvidence, pending.evidence_id)
    snapshot = db.get(FactSourceSnapshot, evidence.snapshot_id)
    snapshot.available = False
    db.flush()
    data = facts_client.get("/api/workspace/search?q=Retained&kind=fact").json()
    assert data["total"] == 2
    assert all(row["source_available"] is False for row in data["items"])
    snapshot.purged_at, snapshot.source_title = datetime.now(timezone.utc), None
    evidence.redacted_at, evidence.excerpt = datetime.now(timezone.utc), None
    db.flush()
    assert facts_client.get("/api/workspace/search?q=Retained&kind=fact").json()["total"] == 0


def test_search_only_exposes_active_candidate_and_never_enables_fact_feature_implicitly(facts_client, db_session, seeded_user, monkeypatch):
    db, user = db_session, seeded_user["user"]
    monkeypatch.setattr(fact_extraction_service, "enabled", lambda: True)
    project, _, resolved, _ = _graph(db, user, "UAT")
    original = _candidate(db, user, project, resolved.evidence_id)
    lineage = _lineage(db, user, original, resolved)
    result = facts_client.get("/api/workspace/search?q=UAT&kind=fact").json()
    assert result["total"] == 1 and result["items"][0]["id"] == str(resolved.id)
    lineage.active = False
    db.flush()
    result = facts_client.get("/api/workspace/search?q=UAT&kind=fact").json()
    assert result["total"] == 1 and result["items"][0]["id"] == str(original.id)
    monkeypatch.setattr(fact_extraction_service, "enabled", lambda: False)
    result = facts_client.get("/api/workspace/search?q=UAT&kind=fact").json()
    assert result == {"items": [], "total": 0, "has_more": False, "fact_memory_enabled": False}


def test_search_finds_later_support_without_duplicating_the_version(facts_client, db_session, seeded_user, monkeypatch):
    db, user = db_session, seeded_user["user"]
    monkeypatch.setattr(fact_extraction_service, "enabled", lambda: True)
    _, identity, pending, head = _graph(db, user, "UAT")
    support(db, user, identity, pending, head)
    snapshot = FactSourceSnapshot(organization_id=user.organization_id, workspace_owner_id=user.id,
        source_kind="source", source_id=uuid4(), origin_key="d" * 64, source_fingerprint="e" * 64,
        source_title="Additional corroboration", available=True)
    db.add(snapshot); db.flush()
    evidence = FactEvidence(organization_id=user.organization_id, workspace_owner_id=user.id,
        snapshot_id=snapshot.id, excerpt="Unique corroboration marker", excerpt_hash="f" * 64)
    db.add(evidence); db.flush()
    db.add(FactEvidenceLink(organization_id=user.organization_id, workspace_owner_id=user.id,
        identity_id=identity.id, version_id=head.id, evidence_id=evidence.id, evidence_key="d" * 64))
    db.flush()
    data = facts_client.get("/api/workspace/search?q=corroboration&kind=fact").json()
    assert data["total"] == 1 and data["items"][0]["id"] == str(head.id)
    assert data["items"][0]["evidence_id"] == str(evidence.id)
    assert data["items"][0]["source_fingerprint"] == "e" * 64
    data = facts_client.get("/api/workspace/search?q=UAT&kind=fact").json()
    assert data["total"] == 2  # one accepted version and one pending proposal


def test_search_legacy_null_metadata_keeps_boolean_type_in_postgres_union(
    facts_client, db_session, seeded_user, monkeypatch,
):
    from sqlalchemy.dialects.postgresql import psycopg

    monkeypatch.setattr(fact_extraction_service, "enabled", lambda: True)
    user = seeded_user["user"]
    _, identity, proposal, version = _graph(db_session, user, "UAT")
    support(db_session, user, identity, proposal, version)
    statements = []
    original_scalar = db_session.scalar

    def capture_scalar(statement, *args, **kwargs):
        statements.append(str(statement.compile(
            dialect=psycopg.dialect(), compile_kwargs={"literal_binds": True},
        )))
        return original_scalar(statement, *args, **kwargs)

    monkeypatch.setattr(db_session, "scalar", capture_scalar)
    response = facts_client.get("/api/workspace/search?q=UAT")
    assert response.status_code == 200
    assert response.json()["total"] == 2
    count_sql = next(sql for sql in statements if "UNION ALL" in sql)
    # PostgreSQL resolves the earlier all-NULL UNION arms before reaching
    # the fact arm. A SQLAlchemy bind type alone leaves those NULLs unknown.
    assert count_sql.count("CAST(NULL AS BOOLEAN) AS source_available") == 7
