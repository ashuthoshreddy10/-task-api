import logging
import os
from typing import Optional

from dotenv import load_dotenv
from supabase import Client, create_client

load_dotenv()

logger = logging.getLogger(__name__)

_supabase_client: Optional[Client] = None


def get_port() -> int:
    """Return the configured server port (defaults to 8000)."""
    raw_port = os.getenv("PORT", "8000").strip()
    try:
        return int(raw_port)
    except ValueError:
        return 8000


def get_supabase_config() -> tuple[str, str]:
    """Read SUPABASE_URL and SUPABASE_KEY (anon key) from environment."""
    load_dotenv()
    url = os.getenv("SUPABASE_URL", "").strip()
    key = os.getenv("SUPABASE_KEY", "").strip()
    return url, key


def get_supabase_client() -> Client:
    """Return a cached Supabase client, initializing it from env vars."""
    global _supabase_client
    if _supabase_client is not None:
        return _supabase_client

    url, key = get_supabase_config()
    if not url or not key:
        raise RuntimeError(
            "Supabase is not configured. Set SUPABASE_URL and SUPABASE_KEY (anon key) in .env."
        )

    _supabase_client = create_client(url, key)
    return _supabase_client


def set_supabase_client(client: Optional[Client]) -> None:
    """Override or reset the cached Supabase client (used in tests)."""
    global _supabase_client
    _supabase_client = client


def init_supabase() -> bool:
    """Initialize the Supabase client at startup if configured."""
    url, key = get_supabase_config()
    if not url or not key:
        logger.warning(
            "SUPABASE_URL or SUPABASE_KEY not set; Supabase Auth endpoints will be unavailable."
        )
        return False
    get_supabase_client()
    logger.info("Server running and connected to Supabase")
    return True
