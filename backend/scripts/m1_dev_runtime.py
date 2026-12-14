"""Isolated, synthetic M1 acceptance runtime. Never uses the app database URL.

Commands (from backend):
  .venv\\Scripts\\python.exe scripts\\m1_dev_runtime.py prepare
  .venv\\Scripts\\python.exe scripts\\m1_dev_runtime.py serve
  .venv\\Scripts\\python.exe scripts\\m1_dev_runtime.py inspect

Start the dedicated pgvector PostgreSQL 18 container separately. This helper intentionally
cannot start/stop PostgreSQL or drop a database. Live AI is limited to ten
actual HTTP requests across restarts, logged without prompts or credentials.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import secrets
import sys
import threading
import time
from datetime import datetime, timezone

ROOT = Path(__file__).resolve().parents[2]
BACKEND = ROOT / "backend"
ARTIFACTS = ROOT / ".codex-build" / "m1-dev-20261109"
DATABASE = "knowact_m1_dev_20261109"
DB_PASSWORD = "m1-dev-runtime-only"  # Dedicated local container credential only.
DB_URL = f"postgresql+psycopg://knowact_test:{DB_PASSWORD}@127.0.0.1:55440/{DATABASE}"
MAX_REQUESTS = 10
EMAIL = "m1-reviewer@example.test"
PASSWORD = "M1-Synthetic-Only-20261109!"  # Disposable local fixture, never a real account.
sys.path.insert(0, str(BACKEND))


def configured_settings(*, live: bool = False):
    """Read only approved AI credentials; discard inherited app configuration."""
    from dotenv import dotenv_values
    import app.config as config

    values = dotenv_values(BACKEND / ".env")
    key = (os.environ.get("LLM_API_KEY") or values.get("LLM_API_KEY")
           or os.environ.get("OPENAI_API_KEY") or values.get("OPENAI_API_KEY"))
    model = os.environ.get("LLM_MODEL") or values.get("LLM_MODEL") or "gpt-4o-mini"
    # _env_file=None alone still reads OS environment variables. Clear all
    # Settings fields before constructing the known-safe test configuration.
    setting_names = {name.casefold() for name in config.Settings.model_fields}
    for name in list(os.environ):
        if name.casefold() in setting_names or name.startswith("OPENAI_"):
            os.environ.pop(name, None)
    if live and not key:
        raise RuntimeError("No existing AI key found; no request was made.")
    settings = config.Settings(
        _env_file=None, database_url=DB_URL, mode="DEVELOPMENT",
        fact_memory_enabled=True, app_name="KnowAct Synthetic M1 Development",
        jwt_secret=secrets.token_urlsafe(40),
        auth_cookie_name="knowact_m1_dev_20261109", auth_cookie_secure=False,
        auth_allowed_emails=[EMAIL, "m1-other@example.test"],
        cors_origins=["http://127.0.0.1:5175"],
        frontend_base_url="http://127.0.0.1:5175",
        google_oauth_client_id=None, google_oauth_client_secret=None,
        token_encryption_key=None, storage_root=str(ARTIFACTS / "storage"),
        ai_provider="llm" if live else "mock", llm_api_key=key if live else None,
        openai_api_key=None, embedding_provider="mock", llm_model=model,
        llm_base_url="https://api.openai.com/v1", llm_timeout_seconds=45,
        llm_max_output_tokens=2200,
    )
    validate_target(settings.database_url)
    config.get_settings = lambda: settings
    return settings


def validate_target(url: str):
    from sqlalchemy.engine import make_url
    target = make_url(url)
    if (target.drivername != "postgresql+psycopg" or target.host != "127.0.0.1"
            or target.port != 55440 or target.database != DATABASE
            or target.username != "knowact_test" or target.query or target.password != DB_PASSWORD):
        raise RuntimeError("Refusing any database except the exact isolated M1 target.")
    return target


def prepare():
    configured_settings()
    import psycopg
    from psycopg import sql
    from alembic import command
    from alembic.config import Config

    ARTIFACTS.mkdir(parents=True, exist_ok=True)
    with psycopg.connect(host="127.0.0.1", port=55440, user="knowact_test",
                         password=DB_PASSWORD, dbname="postgres", autocommit=True) as conn:
        version = int(conn.execute("SHOW server_version_num").fetchone()[0])
        if not 180000 <= version < 190000:
            raise RuntimeError("Expected the isolated PostgreSQL 18 container; refusing migrations.")
        vector = conn.execute("SELECT default_version FROM pg_available_extensions WHERE name='vector'").fetchone()
        if not vector:
            raise RuntimeError("Real pgvector is unavailable; no database creation or migration was attempted.")
        print(json.dumps({"postgres_major": 18, "pgvector_available": vector[0], "port": 55440}))
        exists = conn.execute("SELECT 1 FROM pg_database WHERE datname=%s", (DATABASE,)).fetchone()
        if not exists:
            conn.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(DATABASE)))
    cfg = Config(str(BACKEND / "alembic.ini"))
    cfg.set_main_option("script_location", str(BACKEND / "alembic"))
    command.upgrade(cfg, "head")
    seed()
    inspect_database()


def seed():
    from sqlalchemy import select
    from app.database import SessionLocal
    from app.core.models import Organization, User, BusinessEntity, SourceItem
    from app.modules.cwi.models import IntegrationConnection, EmailMessageRecord
    from app.security import hash_password

    fixtures = [
        ("original", "01 Original UAT date", 1,
         "For Project M1 UAT Demo, the release 1 UAT review is on 17 September 2026."),
        ("revision", "02 UAT date revision", 2,
         "For Project M1 UAT Demo, the release 1 UAT review was rescheduled from 17 September 2026 to 18 September 2026."),
        ("conflict", "03 Conflicting UAT date", 3,
         "For Project M1 UAT Demo, the release 1 UAT review is on 20 September 2026."),
        ("delayed", "04 Delayed old UAT revision", 1,
         "Delayed notification: For Project M1 UAT Demo, the release 1 UAT review was rescheduled from 17 September 2026 to 18 September 2026."),
        ("two_subjects", "05 Separate meetings in one email", 4,
         "For Project M1 UAT Demo, the release 1 UAT review is on 17 September 2026. "
         "The release 1 API design review is on 20 September 2026."),
    ]
    with SessionLocal.begin() as db:
        user = db.scalar(select(User).where(User.email == EMAIL))
        if user:
            print("Synthetic seed already exists; preserving review history.")
            return
        org = Organization(name="Synthetic M1 Development Only")
        db.add(org); db.flush()
        user = User(organization_id=org.id, email=EMAIL, full_name="M1 Test Reviewer",
                    role="ADMIN", password_hash=hash_password(PASSWORD))
        other = User(organization_id=org.id, email="m1-other@example.test", full_name="M1 Other Workspace",
                     role="MEMBER", password_hash=hash_password(PASSWORD))
        db.add_all([user, other]); db.flush()
        project = BusinessEntity(organization_id=org.id, workspace_owner_id=user.id,
                                 entity_type="PROJECT", name="M1 UAT Demo")
        other_project = BusinessEntity(organization_id=org.id, workspace_owner_id=other.id,
                                       entity_type="PROJECT", name="M1 UAT Demo")
        db.add_all([project, other_project])
        connection = IntegrationConnection(organization_id=org.id, user_id=user.id,
            provider="GOOGLE", service="GMAIL", external_account_id="synthetic-no-google-account",
            account_email=EMAIL, access_token_encrypted=b"synthetic-no-token",
            granted_scopes_json=[], status="REVOKED")
        db.add(connection); db.flush()
        sources = []
        for key, title, day, body in fixtures:
            stamp = datetime(2026, 9, day, 8, tzinfo=timezone.utc)
            source = SourceItem(organization_id=org.id, created_by=user.id,
                source_type="EMAIL", title=title, content=body, status="NEW", received_at=stamp)
            db.add(source); db.flush()
            email = EmailMessageRecord(organization_id=org.id, integration_connection_id=connection.id,
                source_item_id=source.id, gmail_message_id="synthetic-m1-" + key,
                gmail_thread_id="synthetic-m1-thread", sender="coordinator@example.test",
                recipients_json=[EMAIL], subject=title, received_at=stamp,
                content_hash=hashlib.sha256(body.encode()).hexdigest(), labels_json=["INBOX"])
            db.add(email); db.flush()
            sources.append({"fixture": key, "source_id": str(source.id), "email_id": str(email.id),
                            "title": title, "received_at": stamp.isoformat(), "body": body})
        manifest = {"database": DATABASE, "project_id": str(project.id), "owner_id": str(user.id),
                    "other_owner_id": str(other.id), "sources": sources}
        (ARTIFACTS / "fixtures.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    print("Seeded two synthetic workspaces, one revoked credential-free Gmail fixture and five emails.")


def inspect_database():
    from sqlalchemy import text
    from app.database import engine
    with engine.connect() as conn:
        info = {"database": conn.scalar(text("SELECT current_database()")),
                "migration": conn.scalar(text("SELECT version_num FROM alembic_version")),
                "pgvector": conn.scalar(text("SELECT extversion FROM pg_extension WHERE extname='vector'"))}
        for table in ("users", "source_items", "fact_proposals", "fact_versions", "fact_reviews"):
            info[table] = conn.scalar(text(f"SELECT count(*) FROM {table}"))
    print(json.dumps(info))


def serve():
    settings = configured_settings(live=True)
    ARTIFACTS.mkdir(parents=True, exist_ok=True)
    # Count actual HTTP attempts, not successful calls. The persisted counter
    # survives backend restarts and prevents SDK retries from evading the cap.
    ledger = ARTIFACTS / "live-ai-requests.jsonl"
    lock = threading.Lock()
    from app.core.services.ai_provider import LLMProvider
    import app.dependencies as dependencies
    import httpx
    from fastapi import HTTPException

    def append(record):
        with ledger.open("a", encoding="utf-8") as stream:
            stream.write(json.dumps(record) + "\n")

    def before(request):
        if request.url.host != "api.openai.com":
            raise RuntimeError("Only the official OpenAI host is permitted by this harness.")
        with lock:
            used = sum(json.loads(line).get("event") == "request" for line in ledger.read_text().splitlines()) if ledger.exists() else 0
            if used >= MAX_REQUESTS:
                raise HTTPException(503, "The controlled ten-request live AI budget is exhausted.")
            request.extensions["m1_started"] = time.perf_counter()
            request.extensions["m1_number"] = used + 1
            append({"event": "request", "number": used + 1, "model": settings.llm_model,
                    "at": datetime.now(timezone.utc).isoformat()})

    def after(response):
        response.read()
        try:
            body = response.json()
        except ValueError:
            body = {}
        # Preserve this synthetic fixture response before parsing/validation,
        # so invalid output can be replayed without another paid request.
        fixture = (
            "For Project M1 UAT Demo, the release 1 UAT review is on 17 September 2026. "
            "The release 1 API design review is on 20 September 2026."
        )
        request_body = json.loads(response.request.content)
        for message in request_body.get("messages", []):
            if message.get("role") != "user":
                continue
            try:
                source_data = json.loads(message.get("content", ""))
            except (ValueError, TypeError):
                continue
            if isinstance(source_data, dict) and source_data.get("source_text") == fixture:
                capture = {"fixture": "two_subjects", "source": fixture,
                           "number": response.request.extensions.get("m1_number"),
                           "response": body}
                (ARTIFACTS / "multi-subject-response.json").write_text(
                    json.dumps(capture, indent=2), encoding="utf-8")
                break
        record = {"event": "response", "number": response.request.extensions.get("m1_number"),
                  "status": response.status_code, "model": body.get("model", settings.llm_model),
                  "elapsed_ms": round((time.perf_counter() - response.request.extensions["m1_started"]) * 1000),
                  "usage": body.get("usage"), "request_id": response.headers.get("x-request-id")}
        if response.status_code >= 400:
            record["error_code"] = (body.get("error") or {}).get("code")
            record["error_type"] = (body.get("error") or {}).get("type")
        with lock:
            append(record)

    provider = LLMProvider(settings)
    from openai import OpenAI
    provider._client = OpenAI(api_key=settings.llm_api_key, max_retries=0, timeout=45,
        http_client=httpx.Client(timeout=45, event_hooks={"request": [before], "response": [after]}))
    provider._init_error = None
    dependencies.get_ai_provider = lambda _settings=None: provider

    def strict_call(primary, config, op):
        # No DEVELOPMENT mock fallback may count as a successful live run.
        return op(primary)
    dependencies.call_with_fallback = strict_call
    from app.main import app
    # No real Google credentials exist. Also reject external operations before
    # service entry so accidental UI clicks cannot attempt a provider write.
    from fastapi.responses import JSONResponse
    @app.middleware("http")
    async def synthetic_only(request, call_next):
        path = request.url.path
        if request.method not in {"GET", "HEAD", "OPTIONS"} and any(
            word in path for word in ("/google/", "/integrations/", "/gmail/", "/calendar/", "/email-drafts/")
        ):
            return JSONResponse(status_code=403, content={"detail": "External operations are disabled in this synthetic M1 runtime."})
        return await call_next(request)
    inspect_database()
    print(json.dumps({"mode": settings.mode, "live_model": settings.llm_model,
                      "max_actual_ai_requests": MAX_REQUESTS, "google_credentials": False,
                      "frontend": "http://127.0.0.1:5175", "backend": "http://127.0.0.1:8015"}))
    import uvicorn
    uvicorn.run(app, host="127.0.0.1", port=8015, log_level="info", access_log=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=["prepare", "serve", "inspect", "check"])
    args = parser.parse_args()
    if args.command == "prepare":
        prepare()
    elif args.command == "serve":
        serve()
    elif args.command == "inspect":
        configured_settings(); inspect_database()
    else:
        settings = configured_settings(live=True)
        print(json.dumps({"database": DATABASE, "local_target_valid": True,
                          "existing_key_present": bool(settings.llm_api_key), "model": settings.llm_model,
                          "google_credentials": False, "calls_made": 0}))
