"""Development harness guards; no network, databases, or real credentials."""
import importlib.util
import os
from pathlib import Path
from unittest.mock import patch

import pytest


def _load(name):
    path = Path(__file__).resolve().parents[1] / "scripts" / f"{name}.py"
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.mark.parametrize("replacement", [
    ("127.0.0.1", "production.example"),
    ("55440", "5432"),
    ("knowact_m1_dev_20261109", "production"),
    ("knowact_test:", "real_owner:"),
    ("m1-dev-runtime-only", "another-password"),
    ("postgresql+psycopg", "postgresql"),
])
def test_runtime_refuses_nonisolated_database(replacement):
    runtime = _load("m1_dev_runtime")
    with pytest.raises(RuntimeError, match="exact isolated"):
        runtime.validate_target(runtime.DB_URL.replace(*replacement))


def test_runtime_refuses_query_override_and_accepts_exact_target():
    runtime = _load("m1_dev_runtime")
    assert runtime.validate_target(runtime.DB_URL).database == runtime.DATABASE
    with pytest.raises(RuntimeError, match="exact isolated"):
        runtime.validate_target(runtime.DB_URL + "?host=production.example")


def test_runtime_discards_production_env_and_google_credentials(monkeypatch):
    runtime = _load("m1_dev_runtime")
    import app.config as config
    # configured_settings replaces this function in the standalone process;
    # record the original so this test cannot affect the application suite.
    monkeypatch.setattr(config, "get_settings", config.get_settings)
    poisoned = {"DATABASE_URL": "postgresql://production.example/live", "MODE": "PRODUCTION",
        "GOOGLE_OAUTH_CLIENT_ID": "unwanted", "GOOGLE_OAUTH_CLIENT_SECRET": "unwanted",
        "TOKEN_ENCRYPTION_KEY": "unwanted", "OPENAI_API_KEY": "synthetic-not-a-real-key",
        "LLM_API_KEY": "synthetic-not-a-real-key", "LLM_BASE_URL": "https://unwanted.example",
        "AUTH_COOKIE_SECURE": "true", "FACT_MEMORY_ENABLED": "false", "EMBEDDING_PROVIDER": "openai"}
    with patch.dict(os.environ, poisoned, clear=True), patch("dotenv.dotenv_values", return_value={}):
        settings = runtime.configured_settings(live=True)
    assert settings.database_url == runtime.DB_URL and settings.mode == "DEVELOPMENT"
    assert settings.fact_memory_enabled and not settings.auth_cookie_secure
    assert settings.google_oauth_client_id is settings.google_oauth_client_secret is settings.token_encryption_key is None
    assert settings.embedding_provider == "mock" and settings.openai_api_key is None
    assert settings.llm_base_url == "https://api.openai.com/v1"
    assert settings.auth_cookie_name == "knowact_m1_dev_20261109"


def test_live_runtime_refuses_missing_key_before_server_start(monkeypatch):
    runtime = _load("m1_dev_runtime")
    with patch.dict(os.environ, {}, clear=True), patch("dotenv.dotenv_values", return_value={}):
        with pytest.raises(RuntimeError, match="No existing AI key"):
            runtime.configured_settings(live=True)


def test_migration_check_refuses_acceptance_or_remote_database():
    check = _load("m1_dev_migration_check")
    assert check.validate_target(check.URL).database == check.DATABASE
    for target in (check.URL.replace("migrations", "dev"),
                   check.URL.replace("127.0.0.1", "production.example"),
                   check.URL + "?host=production.example"):
        with pytest.raises(RuntimeError, match="separate M1 migration-check"):
            check.validate_target(target)
