"""Run deployment migrations only when explicitly enabled."""

from __future__ import annotations

import os
import re
import subprocess
import sys
from urllib.parse import unquote, urlsplit


SUPABASE_PROJECT_REF_RE = re.compile(r"^[a-z0-9]{20}$")


def migrations_enabled() -> bool:
    return os.getenv("RUN_MIGRATIONS", "").strip().lower() == "true"


def database_target(database_url: str) -> str | None:
    parsed = urlsplit(database_url)
    if parsed.scheme.startswith("sqlite"):
        return "local-sqlite"
    return parsed.hostname


def database_project_ref(database_url: str) -> str | None:
    parsed = urlsplit(database_url)
    hostname = (parsed.hostname or "").lower()

    direct_suffix = ".supabase.co"
    if hostname.startswith("db.") and hostname.endswith(direct_suffix):
        project_ref = hostname[len("db."):-len(direct_suffix)]
    elif hostname.endswith(".pooler.supabase.com"):
        username = unquote(parsed.username or "")
        prefix = "postgres."
        if not username.startswith(prefix):
            return None
        project_ref = username[len(prefix):]
    else:
        return None

    project_ref = project_ref.strip().lower()
    if not SUPABASE_PROJECT_REF_RE.fullmatch(project_ref):
        return None
    return project_ref


def main() -> int:
    if not migrations_enabled():
        print("Database migrations skipped: RUN_MIGRATIONS is not true.", flush=True)
        return 0

    database_url = os.getenv("DATABASE_URL", "").strip()
    if not database_url:
        print(
            "Database migrations refused: DATABASE_URL is required when RUN_MIGRATIONS=true.",
            file=sys.stderr,
            flush=True,
        )
        return 1

    target = database_target(database_url)
    if not target:
        print(
            "Database migrations refused: DATABASE_URL has no recognizable host.",
            file=sys.stderr,
            flush=True,
        )
        return 1

    expected_project_ref = os.getenv("MIGRATION_ALLOWED_PROJECT_REF", "").strip().lower()
    if not SUPABASE_PROJECT_REF_RE.fullmatch(expected_project_ref):
        print(
            "Database migrations refused: MIGRATION_ALLOWED_PROJECT_REF must be "
            "one valid Supabase project reference.",
            file=sys.stderr,
            flush=True,
        )
        return 1

    target_project_ref = database_project_ref(database_url)
    if not target_project_ref:
        print(
            "Database migrations refused: DATABASE_URL does not identify a "
            "supported Supabase project.",
            file=sys.stderr,
            flush=True,
        )
        return 1

    parsed = urlsplit(database_url)
    if target.endswith(".pooler.supabase.com") and parsed.port != 5432:
        print(
            "Database migrations refused: Supavisor migrations require the "
            "session pooler on port 5432.",
            file=sys.stderr,
            flush=True,
        )
        return 1

    if target_project_ref != expected_project_ref:
        print(
            "Database migrations refused: target Supabase project does not "
            "match MIGRATION_ALLOWED_PROJECT_REF.",
            file=sys.stderr,
            flush=True,
        )
        return 1

    print(
        "Running database migrations against "
        f"target host: {target}; project ref: {target_project_ref}",
        flush=True,
    )
    completed = subprocess.run(
        ["flask", "--app", "app:create_app", "db", "upgrade"],
        check=False,
    )
    return completed.returncode


if __name__ == "__main__":
    raise SystemExit(main())
