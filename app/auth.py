"""Upstox authentication helpers (OAuth login + manual token)."""
from __future__ import annotations

import json
import time
from datetime import datetime
from typing import Optional
from urllib.parse import urlencode

import requests

from .config import settings

LOGIN_URL = "https://api.upstox.com/v2/login/authorization/dialog"
TOKEN_URL = "https://api.upstox.com/v2/login/authorization/token"


def login_url() -> str:
    if not settings.api_key:
        raise RuntimeError("UPSTOX_API_KEY is empty in .env")
    q = urlencode({
        "response_type": "code",
        "client_id": settings.api_key,
        "redirect_uri": settings.redirect_uri,
    })
    return f"{LOGIN_URL}?{q}"


def exchange_code(code: str) -> str:
    if not (settings.api_key and settings.api_secret):
        raise RuntimeError("UPSTOX_API_KEY / UPSTOX_API_SECRET missing in .env")
    r = requests.post(
        TOKEN_URL,
        headers={"accept": "application/json", "Content-Type": "application/x-www-form-urlencoded"},
        data={
            "code": code,
            "client_id": settings.api_key,
            "client_secret": settings.api_secret,
            "redirect_uri": settings.redirect_uri,
            "grant_type": "authorization_code",
        },
        timeout=20,
    )
    try:
        j = r.json()
    except Exception:
        raise RuntimeError(f"Token endpoint returned HTTP {r.status_code}: {r.text[:200]}")
    tok = j.get("access_token")
    if not tok:
        raise RuntimeError(f"Token exchange failed: {j}")
    save_token(tok)
    return tok


def save_token(token: str) -> None:
    settings.token_file.write_text(json.dumps({
        "access_token": token.strip(),
        "saved_at": datetime.now().isoformat(timespec="seconds"),
        "saved_epoch": time.time(),
    }), encoding="utf-8")


def load_token() -> Optional[str]:
    """Token priority: token.json saved by the dashboard (if fresher) -> .env."""
    tok_file = None
    if settings.token_file.is_file():
        try:
            j = json.loads(settings.token_file.read_text(encoding="utf-8"))
            tok_file = j.get("access_token")
            # Upstox tokens expire ~03:30 IST next day; ignore files older than 24h
            if time.time() - float(j.get("saved_epoch", 0)) > 24 * 3600:
                tok_file = None
        except Exception:
            tok_file = None
    return tok_file or settings.access_token or None


def authorize_ws_url(token: str) -> Optional[str]:
    """Ask Upstox for the one-time authorised wss URL (documented way). Returns None on failure."""
    try:
        r = requests.get(
            "https://api.upstox.com/v3/feed/market-data-feed/authorize",
            headers={"Authorization": f"Bearer {token}", "Accept": "application/json"},
            timeout=15,
        )
        if r.status_code == 401:
            raise PermissionError("401 Unauthorized - token invalid or expired")
        j = r.json()
        return (j.get("data") or {}).get("authorized_redirect_uri") or (j.get("data") or {}).get("authorizedRedirectUri")
    except PermissionError:
        raise
    except Exception:
        return None
