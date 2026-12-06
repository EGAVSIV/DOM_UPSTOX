"""Central configuration (reads .env / environment variables)."""
from __future__ import annotations

import hashlib
import os
from pathlib import Path

from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent.parent
load_dotenv(BASE_DIR / ".env")


def _bool(name: str, default: bool) -> bool:
    v = os.getenv(name)
    if v is None or v == "":
        return default
    return v.strip().lower() in ("1", "true", "yes", "y", "on")


def _int(name: str, default: int) -> int:
    try:
        return int(os.getenv(name, "") or default)
    except ValueError:
        return default


def _float(name: str, default: float) -> float:
    try:
        return float(os.getenv(name, "") or default)
    except ValueError:
        return default


CLOUD = _bool("CLOUD", False) or bool(os.getenv("RENDER"))


class Settings:
    cloud = CLOUD
    host = os.getenv("HOST", "").strip() or ("0.0.0.0" if CLOUD else "127.0.0.1")
    port = _int("PORT", 8000)

    # --- access control (REQUIRED whenever the server is reachable from the internet) ---
    app_password = os.getenv("APP_PASSWORD", "").strip()
    secret_key = os.getenv("SECRET_KEY", "").strip() or hashlib.sha256(("ofd|" + os.getenv("APP_PASSWORD", "")).encode()).hexdigest()
    session_days = _int("SESSION_DAYS", 7)

    api_key = os.getenv("UPSTOX_API_KEY", "").strip()
    api_secret = os.getenv("UPSTOX_API_SECRET", "").strip()
    _ext = os.getenv("RENDER_EXTERNAL_URL", "").strip().rstrip("/")
    redirect_uri = (os.getenv("UPSTOX_REDIRECT_URI", "").strip()
                    or (f"{_ext}/auth/callback" if _ext else f"http://127.0.0.1:{port}/auth/callback"))
    access_token = os.getenv("UPSTOX_ACCESS_TOKEN", "").strip()

    nse_json = os.getenv("NSE_JSON", "").strip()
    instruments_url = os.getenv("INSTRUMENTS_URL", "").strip() or "https://assets.upstox.com/market-quote/instruments/exchange/NSE.json.gz"
    auto_download = _bool("AUTO_DOWNLOAD", CLOUD)
    flow_source = os.getenv("FLOW_SOURCE", "EQ").strip().upper()
    include_indices = _bool("INCLUDE_INDICES", True)
    roll_days = _int("ROLL_DAYS", 2)
    only_symbols = [s.strip().upper() for s in os.getenv("SYMBOLS", "").split(",") if s.strip()]

    autostart = os.getenv("AUTOSTART", "auto").strip().lower()
    history_s = max(5, _int("HISTORY_MINUTES", 20 if CLOUD else 30)) * 60
    flow_active_value = _float("FLOW_ACTIVE_VALUE", 20_000_000)
    d30_selected = _bool("D30_SELECTED", False)
    record_trades = _bool("RECORD_TRADES", False)
    # Cloud: exit once a day (IST HH:MM) so the host restarts the app with fresh instruments. "" = off
    restart_at = os.getenv("RESTART_AT_IST", "03:45" if CLOUD else "").strip()

    telegram_token = os.getenv("TELEGRAM_BOT_TOKEN", "").strip()
    telegram_chat = os.getenv("TELEGRAM_CHAT_ID", "").strip()
    telegram_min_sev = _int("TELEGRAM_MIN_SEV", 2)

    # Test hook: point the feed client at a local mock server (ws://127.0.0.1:9001)
    ws_url_override = os.getenv("UPSTOX_WS_URL", "").strip()

    data_dir = Path(os.getenv("DATA_DIR", "").strip() or (BASE_DIR / "data"))
    static_dir = BASE_DIR / "static"
    rules_file = data_dir / "rules.json"
    token_file = data_dir / "token.json"

    @property
    def public(self) -> bool:
        """True when the server is reachable from other machines."""
        return self.host not in ("127.0.0.1", "localhost", "::1")


settings = Settings()
settings.data_dir.mkdir(parents=True, exist_ok=True)
