"""Full-chain and 0018 round-trip against a NEW, isolated pgvector database.

No .env is read. This script cannot target the browser acceptance database,
cannot drop a database, and refuses to reuse an existing database. Run once:
  .venv\\Scripts\\python.exe scripts\\m1_dev_migration_check.py
"""
from __future__ import annotations

import json
import os
from pathlib import Path
import secrets
import sys
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[2]
BACKEND = ROOT / "backend"
DATABASE = "knowact_m1_migrations_20261109"
PASSWORD = "m1-dev-runtime-only"  # Synthetic local Docker credential only.
URL = f"postgresql+psycopg://knowact_test:{PASSWORD}@127.0.0.1:55440/{DATABASE}"
sys.path.insert(0, str(BACKEND))


def validate_target(url: str):
    from sqlalchemy.engine import make_url
    target = make_url(url)
    if (target.drivername != "postgresql+psycopg" or target.host != "127.0.0.1"
            or target.port != 55440 or target.database != DATABASE
            or target.username != "knowact_test" or target.password != PASSWORD or target.query):
        raise RuntimeError("Refusing any database except the separate M1 migration-check target.")
    return target


def main():
    validate_target(URL)
    import app.config as config
    for name in list(os.environ):
        if name.casefold() in config.Settings.model_fields or name.startswith("OPENAI_"):
            os.environ.pop(name, None)
    settings = config.Settings(_env_file=None, database_url=URL, mode="DEVELOPMENT",
        ai_provider="mock", embedding_provider="mock", llm_api_key=None,
        openai_api_key=None, google_oauth_client_id=None, google_oauth_client_secret=None,
        jwt_secret=secrets.token_urlsafe(40), fact_memory_enabled=True)
    config.get_settings = lambda: settings

    import psycopg
    from psycopg import sql
    from alembic import command
    from alembic.config import Config
    from sqlalchemy import create_engine, inspect, text

    with psycopg.connect(host="127.0.0.1", port=55440, user="knowact_test",
                          password=PASSWORD, dbname="postgres", autocommit=True) as admin:
        major = int(admin.execute("SHOW server_version_num").fetchone()[0]) // 10000
        vector = admin.execute("SELECT default_version FROM pg_available_extensions WHERE name='vector'").fetchone()
        if major != 18 or not vector:
            raise RuntimeError("Expected PostgreSQL 18 with real pgvector; no migration attempted.")
        if admin.execute("SELECT 1 FROM pg_database WHERE datname=%s", (DATABASE,)).fetchone():
            raise RuntimeError("Migration-check database already exists; refusing to erase or silently reuse it.")
        admin.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(DATABASE)))

    cfg = Config(str(BACKEND / "alembic.ini"))
    cfg.set_main_option("script_location", str(BACKEND / "alembic"))
    command.upgrade(cfg, "head")
    engine = create_engine(URL)
    org_id, user_id, answer_id, old_answer_id = (uuid4() for _ in range(4))
    with engine.begin() as connection:
        assert connection.scalar(text("SELECT current_database()")) == DATABASE
        head = connection.scalar(text("SELECT version_num FROM alembic_version"))
        assert head == "0025_source_removal_org_index"
        tables = set(inspect(connection).get_table_names())
        assert {"manual_note_revisions", "external_operations", "source_removals"}.issubset(tables)
        for table in ("source_proposals", "action_items", "email_drafts", "calendar_event_links"):
            column = next(c for c in inspect(connection).get_columns(table) if c["name"] == "dependency_manifest")
            assert column["nullable"]
        indexed_type = connection.scalar(text("SELECT format_type(atttypid, atttypmod) FROM pg_attribute "
            "WHERE attrelid='workspace_search_vectors'::regclass AND attname='embedding'"))
        assert indexed_type == "vector(1536)"
        assert "is_recurring_instance" in {c["name"] for c in inspect(connection).get_columns("calendar_sources")}
        extension = connection.scalar(text("SELECT extversion FROM pg_extension WHERE extname='vector'"))
        assert extension
        vector_type = connection.scalar(text("SELECT format_type(atttypid, atttypmod) FROM pg_attribute "
            "WHERE attrelid='document_chunks'::regclass AND attname='embedding'"))
        assert vector_type == "vector(1536)"
        connection.execute(text("INSERT INTO organizations (id,name) VALUES (:id,'Synthetic migration sentinel')"), {"id": org_id})
        connection.execute(text("INSERT INTO users (id,organization_id,email,full_name,password_hash,role) "
            "VALUES (:id,:org,'migration@example.test','Migration sentinel','not-a-login-hash','MEMBER')"),
            {"id": user_id, "org": org_id})
        connection.execute(text("INSERT INTO copilot_answer_logs (id,organization_id,user_id,question,answer,intent) "
            "VALUES (:id,:org,:user,'Synthetic question','Preserve this historical answer.','ASK')"),
            {"id": answer_id, "org": org_id, "user": user_id})
    command.downgrade(cfg, "0017_fact_resolution")
    with engine.begin() as connection:
        assert connection.scalar(text("SELECT version_num FROM alembic_version")) == "0017_fact_resolution"
        assert "workspace_search_vectors" not in inspect(connection).get_table_names()
        assert "dependency_manifest" not in {c["name"] for c in inspect(connection).get_columns("action_items")}
        assert "copilot_artifacts" not in inspect(connection).get_table_names()
        assert "memory_context_json" not in {column["name"] for column in inspect(connection).get_columns("copilot_answer_logs")}
        assert connection.scalar(text("SELECT answer FROM copilot_answer_logs WHERE id=:id"), {"id": answer_id}) == "Preserve this historical answer."
        # A true pre-0018 row, inserted while the added column does not exist.
        connection.execute(text("INSERT INTO copilot_answer_logs (id,organization_id,user_id,question,answer,intent) "
            "VALUES (:id,:org,:user,'Pre-0018 question','Old schema answer survives.','ASK')"),
            {"id": old_answer_id, "org": org_id, "user": user_id})
    command.upgrade(cfg, "head")
    with engine.connect() as connection:
        assert connection.scalar(text("SELECT version_num FROM alembic_version")) == head
        assert connection.scalar(text("SELECT count(*) FROM users")) == 1
        assert connection.scalar(text("SELECT count(*) FROM copilot_artifacts")) == 0
        answers = connection.execute(text("SELECT answer,memory_context_json FROM copilot_answer_logs ORDER BY answer")).all()
        assert answers == [("Old schema answer survives.", {}), ("Preserve this historical answer.", {})]
        assert connection.scalar(text("SELECT extversion FROM pg_extension WHERE extname='vector'")) == extension
        tables = set(inspect(connection).get_table_names())
        assert {"fact_identities", "fact_versions", "fact_proposals", "copilot_artifacts"} <= tables
    engine.dispose()
    result = {"database": DATABASE, "postgres_major": 18, "pgvector": extension,
        "embedding_type": vector_type, "full_base_to_head": head,
        "roundtrip": [head, "0017_fact_resolution", head], "preserved_answers": 2,
        "acceptance_database_touched": False, "live_ai_calls": 0, "passed": True}
    artifact = ROOT / ".codex-build" / "m1-dev-20261109" / "migration-roundtrip.json"
    artifact.parent.mkdir(parents=True, exist_ok=True)
    artifact.write_text(json.dumps(result, indent=2), encoding="utf-8")
    print(json.dumps(result))


if __name__ == "__main__":
    main()
