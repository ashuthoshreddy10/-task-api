import logging
import os
from typing import Optional

from dotenv import load_dotenv
from fastapi import HTTPException, Security
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from supabase import Client, create_client

load_dotenv()

logger = logging.getLogger(__name__)

_supabase_client: Optional[Client] = None
bearer_scheme = HTTPBearer(auto_error=False)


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


def serialize_supabase_obj(obj) -> dict:
    """Convert a Supabase/Pydantic model or object into a plain dict."""
    if isinstance(obj, dict):
        return obj
    if hasattr(obj, "model_dump"):
        return obj.model_dump(mode="json")
    return dict(vars(obj))


def extract_bearer_token(auth_header: str) -> str:
    """Extract a Bearer token from an Authorization header or raise 401."""
    parts = auth_header.split(" ", 1)
    if len(parts) != 2 or parts[0].lower() != "bearer" or not parts[1].strip():
        raise HTTPException(status_code=401, detail="Access token required")
    return parts[1].strip()


def get_current_user(
    credentials: Optional[HTTPAuthorizationCredentials] = Security(bearer_scheme),
) -> dict:
    """Reusable FastAPI dependency that verifies the Bearer token via Supabase."""
    if (
        credentials is None
        or credentials.scheme.lower() != "bearer"
        or not credentials.credentials.strip()
    ):
        raise HTTPException(status_code=401, detail="Access token required")

    token = credentials.credentials.strip()
    try:
        supabase = get_supabase_client()
        response = supabase.auth.get_user(token)
    except RuntimeError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=401, detail="Invalid or expired token") from exc

    user = getattr(response, "user", None)
    if user is None:
        raise HTTPException(status_code=401, detail="Invalid or expired token")

    user_dict = serialize_supabase_obj(user)
    return {
        "id": user_dict.get("id"),
        "email": user_dict.get("email"),
        "created_at": user_dict.get("created_at"),
    }
