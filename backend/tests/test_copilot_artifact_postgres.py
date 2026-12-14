"""0018 and duplicate-confirm concurrency on the explicit local test cluster."""
from concurrent.futures import ThreadPoolExecutor
import importlib.util
from pathlib import Path
import re
from threading import Barrier
from types import SimpleNamespace
from uuid import uuid4

from alembic.migration import MigrationContext
from alembic.operations import Operations
import pytest
import sqlalchemy as sa
from sqlalchemy.orm import Session

from app.database import Base
from app.core.models import ActionItem, AuditLog, Organization, User
from app.modules.cwi.models import CopilotAnswerLog, CopilotArtifact
from app.modules.cwi.services.copilot_artifact_service import CopilotArtifactService
from tests.test_fact_memory_postgres import _local_test_engine


@pytest.fixture
def artifact_pg():
    engine = _local_test_engine()
    schema = "phase5artifact_" + uuid4().hex
    assert re.fullmatch(r"phase5artifact_[0-9a-f]{32}", schema)
    names = {"organizations", "users", "business_entities", "source_items", "knowledge_items",
        "action_items", "audit_logs", "copilot_artifacts", "copilot_answer_logs"}
    try:
        with engine.begin() as connection:
            connection.execute(sa.text(f'CREATE SCHEMA "{schema}"'))
            connection.execute(sa.text(f'SET LOCAL search_path TO "{schema}"'))
            Base.metadata.create_all(connection, tables=[Base.metadata.tables[name] for name in names])

        def session():
            db = Session(engine, expire_on_commit=False)
            db.execute(sa.text(f'SET search_path TO "{schema}"'))
            db.execute(sa.text("SET lock_timeout = '10s'"))
            db.execute(sa.text("SET statement_timeout = '20s'"))
            return db

        with session() as db:
            org = Organization(name="Synthetic artifact workspace")
            db.add(org); db.flush()
            user = User(organization_id=org.id, email=f"{uuid4().hex}@example.test",
                full_name="Synthetic owner", password_hash="synthetic", role="MEMBER")
            db.add(user); db.commit()
            yield SimpleNamespace(engine=engine, schema=schema, session=session, org_id=org.id, user_id=user.id)
    finally:
        with engine.begin() as connection:
            connection.execute(sa.text(f'DROP SCHEMA IF EXISTS "{schema}" CASCADE'))
        engine.dispose()


def migration(db):
    path = Path(__file__).resolve().parents[1] / "alembic/versions/0018_copilot_artifacts.py"
    spec = importlib.util.spec_from_file_location("phase5_copilot_artifact_migration", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    module.op = Operations(MigrationContext.configure(db))
    return module


def test_0018_roundtrip_and_scope_constraints(artifact_pg):
    pg = artifact_pg
    with pg.session() as db:
        old_log = CopilotAnswerLog(organization_id=pg.org_id, user_id=pg.user_id,
            question="Synthetic historical question", answer="Historical answer remains.",
            intent="ASK", insufficient_evidence=False, citations_json=[], evidence_json=[])
        db.add(old_log); db.flush()
        old_log_id = old_log.id
        # Reconstruct the pre-0018 boundary without touching any live schema.
        db.execute(sa.text("ALTER TABLE copilot_answer_logs DROP COLUMN memory_context_json"))
        CopilotArtifact.__table__.drop(db.connection())
        migration(db.connection()).upgrade()
        assert "copilot_artifacts" in sa.inspect(db.connection()).get_table_names(schema=pg.schema)
        db.expire(old_log)
        assert old_log.memory_context_json == {} and old_log.answer == "Historical answer remains."
        row = CopilotArtifactService(db).create(pg.org_id, pg.user_id,
            {"kind": "ACTION_ITEM", "title": "Synthetic action"}, {})
        assert row.status == "SUGGESTED"
        other = Organization(name="Other synthetic org")
        db.add(other); db.flush()
        with pytest.raises(sa.exc.IntegrityError):
            with db.begin_nested():
                db.add(CopilotArtifact(organization_id=other.id, user_id=pg.user_id,
                    payload_json={}, manifest_json={}, status="SUGGESTED"))
                db.flush()
        with pytest.raises(sa.exc.IntegrityError):
            with db.begin_nested():
                db.add(CopilotArtifact(organization_id=pg.org_id, user_id=pg.user_id,
                    payload_json={}, manifest_json={}, status="CONFIRMED"))
                db.flush()
        migration(db.connection()).downgrade()
        assert "copilot_artifacts" not in sa.inspect(db.connection()).get_table_names(schema=pg.schema)
        assert "memory_context_json" not in {column["name"] for column in sa.inspect(db.connection()).get_columns("copilot_answer_logs", schema=pg.schema)}
        assert db.scalar(sa.text("SELECT answer FROM copilot_answer_logs WHERE id=:id"), {"id": old_log_id}) == "Historical answer remains."
        assert db.scalar(sa.select(sa.func.count()).select_from(User)) == 1
        migration(db.connection()).upgrade()
        assert db.scalar(sa.select(sa.func.count()).select_from(CopilotArtifact)) == 0
        assert db.scalar(sa.text("SELECT memory_context_json FROM copilot_answer_logs WHERE id=:id"), {"id": old_log_id}) == {}
        db.commit()


def test_concurrent_confirm_creates_one_action_and_one_audit(artifact_pg):
    pg = artifact_pg
    with pg.session() as db:
        row = CopilotArtifactService(db).create(pg.org_id, pg.user_id,
            {"kind": "ACTION_ITEM", "title": "Synthetic action"}, {})
        artifact_id = row.id
        db.commit()
    barrier = Barrier(2)

    def confirm():
        with pg.session() as db:
            barrier.wait(timeout=10)
            result = CopilotArtifactService(db).confirm(pg.org_id, pg.user_id, artifact_id, 1)
            db.commit()
            return result.id

    with ThreadPoolExecutor(max_workers=2) as executor:
        results = list(executor.map(lambda _: confirm(), range(2)))
    assert results[0] == results[1]
    with pg.session() as db:
        assert db.scalar(sa.select(sa.func.count()).select_from(ActionItem)) == 1
        assert db.scalar(sa.select(sa.func.count()).select_from(AuditLog)) == 1
        row = db.get(CopilotArtifact, artifact_id)
        assert row.status == "CONFIRMED" and row.result_id == results[0]
