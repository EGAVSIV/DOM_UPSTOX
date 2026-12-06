"""Quick health-check:  python tools/check_setup.py"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

ok = True


def line(flag, text):
    global ok
    print(("  [ OK ] " if flag else "  [FAIL] ") + text)
    ok = ok and flag


print("Order-Flow Desk - setup check\n")
line(sys.version_info >= (3, 10), f"Python {sys.version.split()[0]} (need 3.10+)")
for mod in ("fastapi", "uvicorn", "websockets", "requests", "dotenv", "google.protobuf", "upstox_client"):
    try:
        __import__(mod)
        line(True, f"package {mod}")
    except Exception as e:  # noqa
        line(False, f"package {mod} missing -> pip install -r requirements.txt  ({e})")

try:
    from upstox_client.feeder.proto import MarketDataFeedV3_pb2  # noqa: F401
    line(True, "protobuf decoder (MarketDataFeedV3_pb2)")
except Exception as e:  # noqa
    line(False, f"protobuf decoder missing: {e}")

from app import auth  # noqa: E402
from app.config import settings  # noqa: E402
from app.instruments import find_nse_json, load_universe  # noqa: E402

try:
    p = find_nse_json()
    line(True, f"instrument file: {p}")
    u = load_universe(p)
    ncash = sum(1 for s in u if s.source == "EQ")
    line(len(u) > 50, f"universe: {len(u)} symbols ({ncash} cash, {len(u) - ncash} futures)")
except Exception as e:  # noqa
    line(False, str(e))

tok = auth.load_token()
line(bool(tok), "access token present" if tok else "no access token yet (use Login with Upstox in the dashboard, or paste one in .env)")
line(bool(settings.api_key and settings.api_secret), "API key/secret in .env (needed only for the Login button)")
if tok:
    try:
        import requests
        r = requests.get("https://api.upstox.com/v2/user/profile", headers={"Authorization": f"Bearer {tok}", "Accept": "application/json"}, timeout=15)
        if r.status_code == 200:
            d = (r.json() or {}).get("data", {})
            line(True, f"token valid - logged in as {d.get('user_name') or d.get('user_id') or 'user'}")
        else:
            line(False, f"token rejected by Upstox (HTTP {r.status_code}) - login again")
    except Exception as e:  # noqa
        line(False, f"could not reach Upstox: {e}")

print("\nAll good." if ok else "\nFix the [FAIL] items above, then run again.")
