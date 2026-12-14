from pathlib import Path
import argparse
from functools import lru_cache
import os
import secrets
import socket
import tempfile

from cryptography.fernet import Fernet

def main():
    parser = argparse.ArgumentParser(description="Serve an isolated synthetic KnowAct workspace for browser observations")
    parser.add_argument("--dist", type=Path, required=True)
    args = parser.parse_args()
    dist = args.dist.resolve()
    if not (dist / "index.html").is_file():
        parser.error("Build the local web frontend and supply its output directory")
    with tempfile.TemporaryDirectory() as scratch:
        from app import config
        for key in list(os.environ):
            if key.lower() in config.Settings.model_fields or key.startswith("OPENAI_"):
                os.environ.pop(key)
        settings = config.Settings(_env_file=None, database_url="sqlite:///" + (Path(scratch) / "practice.sqlite").as_posix(),
            mode="DEVELOPMENT", ai_provider="mock", embedding_provider="mock", fact_memory_enabled=True,
            token_encryption_key=Fernet.generate_key().decode(), storage_root=scratch,
            auth_cookie_name="phase7_browser", jwt_secret=secrets.token_hex(32))
        config.get_settings = lru_cache(maxsize=1)(lambda: settings)
        from tests.conftest import _strip_postgres_server_defaults
        from app.database import Base, SessionLocal, engine
        from app.core.models import Organization, User
        from app.security import hash_password
        from app.main import create_app
        from app.modules.cwi.dependencies import gmail_client, google_oauth_client
        from app.modules.cwi.services.gmail_client import FakeGmailClient
        from app.modules.cwi.services.google_oauth import FakeGoogleOAuthClient, GMAIL_READONLY_SCOPE, GMAIL_COMPOSE_SCOPE
        from tests.test_cwi_email_draft_routes import _compose_grant, _connect_gmail
        from fastapi import HTTPException
        from fastapi.responses import FileResponse
        from fastapi.testclient import TestClient
        import uvicorn

        _strip_postgres_server_defaults()
        Base.metadata.create_all(engine)
        with SessionLocal.begin() as db:
            org = Organization(name="Phase 7 browser rehearsal")
            db.add(org)
            db.flush()
            db.add(User(organization_id=org.id, full_name="Synthetic reviewer", email="trial@example.test",
                        role="MEMBER", password_hash=hash_password("Browser-Trial-7!")))
        app = create_app(settings)
        gmail = FakeGmailClient()
        app.dependency_overrides[gmail_client] = lambda: gmail
        app.dependency_overrides[google_oauth_client] = lambda: FakeGoogleOAuthClient(grant=_compose_grant([GMAIL_READONLY_SCOPE, GMAIL_COMPOSE_SCOPE]))
        with TestClient(app) as client:
            client.post("/api/auth/login", json={"email":"trial@example.test","password":"Browser-Trial-7!"}).raise_for_status()
            for title, content in (
                ("Material deadline", "The material deadline is 14 December 2026."),
                ("UAT meeting", "The UAT meeting is on 10 December 2026."),
                ("Weekly follow-up", "Send a draft to coordinator@example.test about the material deadline and the revised UAT meeting.")):
                note = client.post("/api/source-items", json={"source_type":"MANUAL","title":title,"content":content})
                note.raise_for_status()
                if title == "UAT meeting":
                    client.patch("/api/source-items/" + note.json()["id"], json={"title":title,
                        "content":"The UAT meeting has moved from 10 December 2026 to 12 December 2026.",
                        "expected_revision":1}).raise_for_status()
            _connect_gmail(client)
            con = next(c["id"] for c in client.get("/api/integrations").json() if c["service"] == "GMAIL")
            draft = client.post("/api/email-drafts", json={"connection_id":con,"purpose":"Weekly follow-up","to_recipients":["coordinator@example.test"]})
            draft.raise_for_status()
        @app.get("/{page:path}", include_in_schema=False)
        def frontend(page: str):
            if page.startswith("api/"):
                raise HTTPException(404)
            asset = (dist / page).resolve()
            if not asset.is_relative_to(dist):
                raise HTTPException(404)
            return FileResponse(asset if asset.is_file() else dist / "index.html")
        with socket.socket() as listener:
            listener.bind(("127.0.0.1", 0))
            print(f"http://127.0.0.1:{listener.getsockname()[1]}/workspace/sources", flush=True)
            uvicorn.Server(uvicorn.Config(app, log_level="warning")).run(sockets=[listener])
        engine.dispose()

if __name__ == "__main__":
    main()
