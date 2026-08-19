import os
from subprocess import CompletedProcess
from unittest.mock import patch

import pytest

from app import create_app
from scripts.run_migrations import database_project_ref, main as run_migrations


STAGING_PROJECT_REF = "abcdefghijklmnopqrst"
PRODUCTION_PROJECT_REF = "zyxwvutsrqponmlkjihg"


@patch("scripts.run_migrations.subprocess.run")
def test_migrations_are_skipped_unless_explicitly_enabled(run, capsys):
    with patch.dict(os.environ, {"RUN_MIGRATIONS": "false"}, clear=True):
        assert run_migrations() == 0

    run.assert_not_called()
    assert "RUN_MIGRATIONS is not true" in capsys.readouterr().out


@patch("scripts.run_migrations.subprocess.run")
def test_migrations_default_to_disabled_when_flag_is_absent(run, capsys):
    with patch.dict(os.environ, {}, clear=True):
        assert run_migrations() == 0

    run.assert_not_called()
    assert "RUN_MIGRATIONS is not true" in capsys.readouterr().out


@patch("scripts.run_migrations.subprocess.run")
def test_enabled_migrations_log_only_the_database_host(run, capsys):
    run.return_value = CompletedProcess(args=[], returncode=0)
    database_url = (
        f"postgresql://postgres.{STAGING_PROJECT_REF}:do-not-log-this-password@"
        "aws-0-ap-southeast-1.pooler.supabase.com:5432/postgres?sslmode=require"
    )

    with patch.dict(os.environ, {
        "RUN_MIGRATIONS": " TRUE ",
        "DATABASE_URL": database_url,
        "MIGRATION_ALLOWED_PROJECT_REF": STAGING_PROJECT_REF,
    }, clear=True):
        assert run_migrations() == 0

    run.assert_called_once_with(
        ["flask", "--app", "app:create_app", "db", "upgrade"],
        check=False,
    )
    output = capsys.readouterr().out
    assert "aws-0-ap-southeast-1.pooler.supabase.com" in output
    assert f"postgres.{STAGING_PROJECT_REF}" not in output
    assert "do-not-log-this-password" not in output
    assert "sslmode" not in output
    assert STAGING_PROJECT_REF in output


@pytest.mark.parametrize(("database_url", "expected"), [
    (
        f"postgresql://postgres:secret@db.{STAGING_PROJECT_REF}.supabase.co:5432/postgres",
        STAGING_PROJECT_REF,
    ),
    (
        f"postgresql://postgres.{STAGING_PROJECT_REF}:secret@"
        "aws-1-ap-southeast-1.pooler.supabase.com:5432/postgres",
        STAGING_PROJECT_REF,
    ),
])
def test_database_project_ref_supports_direct_and_session_pooler_urls(
    database_url, expected
):
    assert database_project_ref(database_url) == expected


@patch("scripts.run_migrations.subprocess.run")
def test_enabled_migrations_refuse_a_missing_project_allowlist(run, capsys):
    database_url = (
        f"postgresql://postgres.{STAGING_PROJECT_REF}:secret@"
        "aws-1-ap-southeast-1.pooler.supabase.com:5432/postgres"
    )
    with patch.dict(os.environ, {
        "RUN_MIGRATIONS": "true",
        "DATABASE_URL": database_url,
    }, clear=True):
        assert run_migrations() == 1

    run.assert_not_called()
    assert "MIGRATION_ALLOWED_PROJECT_REF" in capsys.readouterr().err


@patch("scripts.run_migrations.subprocess.run")
def test_enabled_migrations_refuse_a_project_mismatch(run, capsys):
    database_url = (
        f"postgresql://postgres.{STAGING_PROJECT_REF}:secret@"
        "aws-1-ap-southeast-1.pooler.supabase.com:5432/postgres"
    )
    with patch.dict(os.environ, {
        "RUN_MIGRATIONS": "true",
        "DATABASE_URL": database_url,
        "MIGRATION_ALLOWED_PROJECT_REF": PRODUCTION_PROJECT_REF,
    }, clear=True):
        assert run_migrations() == 1

    run.assert_not_called()
    error = capsys.readouterr().err
    assert "does not match" in error
    assert "secret" not in error


@patch("scripts.run_migrations.subprocess.run")
def test_enabled_migrations_refuse_the_transaction_pooler(run, capsys):
    database_url = (
        f"postgresql://postgres.{STAGING_PROJECT_REF}:secret@"
        "aws-1-ap-southeast-1.pooler.supabase.com:6543/postgres"
    )
    with patch.dict(os.environ, {
        "RUN_MIGRATIONS": "true",
        "DATABASE_URL": database_url,
        "MIGRATION_ALLOWED_PROJECT_REF": STAGING_PROJECT_REF,
    }, clear=True):
        assert run_migrations() == 1

    run.assert_not_called()
    assert "session pooler on port 5432" in capsys.readouterr().err


@patch("scripts.run_migrations.subprocess.run")
def test_enabled_migrations_refuse_a_missing_database_url(run, capsys):
    with patch.dict(os.environ, {"RUN_MIGRATIONS": "true"}, clear=True):
        assert run_migrations() == 1

    run.assert_not_called()
    assert "DATABASE_URL is required" in capsys.readouterr().err


@pytest.mark.parametrize("environment", ["production", "staging"])
def test_hosted_startup_refuses_the_sqlite_fallback(environment):
    with patch.dict(os.environ, {
        "FLASK_ENV": environment,
        "AUTO_CREATE_DB": "false",
        "SECRET_KEY": "test-app-secret-that-is-at-least-32-bytes",
        "JWT_SECRET_KEY": "test-jwt-secret-that-is-at-least-32-bytes",
    }, clear=True):
        with pytest.raises(RuntimeError, match="DATABASE_URL is required outside development/test"):
            create_app()


def test_development_can_use_the_sqlite_fallback():
    with patch.dict(os.environ, {
        "FLASK_ENV": "development",
        "AUTO_CREATE_DB": "false",
    }, clear=True):
        app = create_app({
            "TESTING": True,
            "SECRET_KEY": "test-app-secret-that-is-at-least-32-bytes",
            "JWT_SECRET_KEY": "test-jwt-secret-that-is-at-least-32-bytes",
        })

    assert app.config["SQLALCHEMY_DATABASE_URI"].startswith("sqlite:///")
    assert app.config["CHECKOUT_CONTRACT_MODE"] == "compat"


def test_checkout_contract_mode_rejects_invalid_values():
    with patch.dict(os.environ, {
        "FLASK_ENV": "test",
        "AUTO_CREATE_DB": "false",
        "CHECKOUT_CONTRACT_MODE": "ambiguous",
    }, clear=True):
        with pytest.raises(
            RuntimeError,
            match="CHECKOUT_CONTRACT_MODE must be either 'compat' or 'strict'",
        ):
            create_app({
                "TESTING": True,
                "SQLALCHEMY_DATABASE_URI": "sqlite:///:memory:",
                "SECRET_KEY": "test-app-secret-that-is-at-least-32-bytes",
                "JWT_SECRET_KEY": "test-jwt-secret-that-is-at-least-32-bytes",
            })


def test_production_accepts_an_explicit_database_url():
    with patch.dict(os.environ, {
        "FLASK_ENV": "production",
        "AUTO_CREATE_DB": "false",
        "DATABASE_URL": "sqlite:///:memory:",
        "SECRET_KEY": "test-app-secret-that-is-at-least-32-bytes",
        "JWT_SECRET_KEY": "test-jwt-secret-that-is-at-least-32-bytes",
    }, clear=True):
        app = create_app()

    assert app.config["SQLALCHEMY_DATABASE_URI"] == "sqlite:///:memory:"


def test_production_test_config_is_applied_before_secret_validation():
    with patch.dict(os.environ, {
        "FLASK_ENV": "production",
        "AUTO_CREATE_DB": "false",
    }, clear=True):
        app = create_app({
            "TESTING": True,
            "SQLALCHEMY_DATABASE_URI": "sqlite:///:memory:",
            "SECRET_KEY": "test-config-app-secret-that-is-at-least-32-bytes",
            "JWT_SECRET_KEY": "test-config-jwt-secret-that-is-at-least-32-bytes",
        })

    assert app.config["SECRET_KEY"] == "test-config-app-secret-that-is-at-least-32-bytes"
    assert app.config["JWT_SECRET_KEY"] == "test-config-jwt-secret-that-is-at-least-32-bytes"


def test_real_production_startup_still_requires_secret_key():
    with patch.dict(os.environ, {
        "FLASK_ENV": "production",
        "AUTO_CREATE_DB": "false",
        "DATABASE_URL": "sqlite:///:memory:",
    }, clear=True):
        with pytest.raises(RuntimeError, match="SECRET_KEY is required in production"):
            create_app()


def test_real_production_startup_still_requires_jwt_secret_key():
    with patch.dict(os.environ, {
        "FLASK_ENV": "production",
        "AUTO_CREATE_DB": "false",
        "DATABASE_URL": "sqlite:///:memory:",
        "SECRET_KEY": "production-app-secret-that-is-at-least-32-bytes",
    }, clear=True):
        with pytest.raises(RuntimeError, match="JWT_SECRET_KEY is required in production"):
            create_app()
