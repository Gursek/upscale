"""Every table must stay closed to Supabase's public API roles.

Revision f3b8d2a6c1e4 enabled Row Level Security on all tables that existed
then. Any later migration that creates a table has to enable it as well.
"""

import re
from pathlib import Path

from alembic.config import Config
from alembic.script import ScriptDirectory

RLS_REVISION = "f3b8d2a6c1e4"
MIGRATIONS = Path(__file__).resolve().parents[1] / "migrations"
CREATED = re.compile(r"""op\.create_table\(\s*["'](\w+)["']""")
RAW_CREATED = re.compile(r"CREATE TABLE (?:IF NOT EXISTS )?(?:public\.)?\"?(\w+)", re.I)


def _later_migrations():
    config = Config()
    config.set_main_option("script_location", str(MIGRATIONS))
    scripts = ScriptDirectory.from_config(config)
    later = []
    for script in scripts.walk_revisions():
        if script.revision == RLS_REVISION:
            return later
        later.append(script)
    raise AssertionError(f"Revision {RLS_REVISION} is not in the migration history")


def _enables_rls(source, table):
    if re.search(rf"ENABLE_RLS\.format\(\s*table\s*=\s*[\"']{table}[\"']", source):
        return True
    return re.search(
        rf"ALTER TABLE (?:public\.)?\"?{table}\"? ENABLE ROW LEVEL SECURITY", source, re.I
    ) is not None


def test_tables_created_after_the_rls_migration_enable_it():
    missing = []
    for script in _later_migrations():
        source = Path(script.path).read_text()
        upgrade = source.split("def downgrade", 1)[0]
        for table in set(CREATED.findall(upgrade)) | set(RAW_CREATED.findall(upgrade)):
            if not _enables_rls(upgrade, table):
                missing.append(f"{Path(script.path).name}: {table}")
    assert not missing, (
        "Enable Row Level Security on new tables, e.g. "
        "op.execute(\"ALTER TABLE name ENABLE ROW LEVEL SECURITY\"): " + ", ".join(missing)
    )


def test_the_guard_recognises_a_table_without_rls():
    source = 'op.create_table(\n    "widgets",\n    sa.Column("id", sa.Integer()))'
    assert CREATED.findall(source) == ["widgets"]
    assert not _enables_rls(source, "widgets")
    assert _enables_rls(source + '\nop.execute(ENABLE_RLS.format(table="widgets"))', "widgets")
    assert _enables_rls('op.execute("ALTER TABLE widgets ENABLE ROW LEVEL SECURITY")', "widgets")
