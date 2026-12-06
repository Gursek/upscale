import pytest


@pytest.fixture(autouse=True)
def _no_real_storage(monkeypatch):
    """Tests must never reach the real Supabase project from .env.

    Empty values (not deleted ones) so load_dotenv() can't fill them back in.
    Upload routes then fall back to the local static folder.
    """
    monkeypatch.setenv("SUPABASE_URL", "")
    monkeypatch.setenv("SUPABASE_SERVICE_ROLE_KEY", "")
