"""Password gate + signed session cookie (needed when the app is reachable from the internet)."""
from __future__ import annotations

import hashlib
import hmac
import time
from collections import defaultdict, deque
from typing import Optional

from .config import settings

COOKIE = "ofd_session"
_fails: dict[str, deque] = defaultdict(lambda: deque(maxlen=20))


def _sig(exp: int) -> str:
    return hmac.new(settings.secret_key.encode(), f"ofd:{exp}".encode(), hashlib.sha256).hexdigest()


def make_session() -> str:
    exp = int(time.time()) + settings.session_days * 86400
    return f"{exp}.{_sig(exp)}"


def valid_session(token: Optional[str]) -> bool:
    if not settings.app_password:
        return True
    if not token or "." not in token:
        return False
    exp_s, sig = token.split(".", 1)
    try:
        exp = int(exp_s)
    except ValueError:
        return False
    return exp > time.time() and hmac.compare_digest(sig, _sig(exp))


def password_ok(pw: str) -> bool:
    a = hashlib.sha256(pw.encode()).digest()
    b = hashlib.sha256(settings.app_password.encode()).digest()
    return hmac.compare_digest(a, b)


def locked_out(ip: str) -> bool:
    now = time.time()
    return len([t for t in _fails[ip] if now - t < 600]) >= 8


def note_failure(ip: str) -> None:
    _fails[ip].append(time.time())


LOGIN_HTML = """<!doctype html><html><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Order-Flow Desk · sign in</title>
<style>
body{margin:0;height:100vh;display:flex;align-items:center;justify-content:center;background:#0b0f14;color:#d7e0ea;font:14px system-ui,sans-serif}
form{background:#10161d;border:1px solid #222c38;border-radius:12px;padding:28px 30px;width:330px;box-shadow:0 20px 60px #000a}
h1{font-size:18px;margin:0 0 4px} h1 b{color:#22d3ee} p{color:#7f8da0;margin:0 0 18px;font-size:12.5px}
input{width:100%;box-sizing:border-box;padding:10px 12px;border-radius:8px;border:1px solid #2b3a4d;background:#0b0f14;color:#d7e0ea;font-size:15px;margin-bottom:12px}
button{width:100%;padding:10px;border-radius:8px;border:1px solid #2b6be0;background:#1b4fa8;color:#fff;font-size:15px;cursor:pointer}
.err{color:#ff4d5e;font-size:12.5px;margin-bottom:10px;min-height:16px}
</style></head><body>
<form method="post" action="/login">
<h1>⚡ ORDER-FLOW <b>DESK</b></h1><p>Private dashboard - enter the access password.</p>
<input type="password" name="password" placeholder="Password" autofocus autocomplete="current-password">
<div class="err">__ERR__</div>
<button type="submit">Sign in</button>
</form></body></html>"""
