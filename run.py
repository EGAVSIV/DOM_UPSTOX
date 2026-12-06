"""Start the dashboard:   python run.py [--demo] [--port 8000] [--no-browser]"""
import argparse
import os
import threading
import time
import webbrowser

ap = argparse.ArgumentParser()
ap.add_argument("--demo", action="store_true", help="start with synthetic data (no Upstox needed)")
ap.add_argument("--live", action="store_true", help="start the Upstox live feed immediately")
ap.add_argument("--port", type=int)
ap.add_argument("--host")
ap.add_argument("--no-browser", action="store_true")
a = ap.parse_args()
if a.demo:
    os.environ["AUTOSTART"] = "demo"
if a.live:
    os.environ["AUTOSTART"] = "live"
if a.port:
    os.environ["PORT"] = str(a.port)
if a.host:
    os.environ["HOST"] = a.host

from app.config import settings  # noqa: E402  (after env overrides)
import uvicorn  # noqa: E402

if not a.no_browser and not settings.cloud and not settings.public:
    threading.Thread(target=lambda: (time.sleep(2.5), webbrowser.open(f"http://{settings.host}:{settings.port}")), daemon=True).start()

print(f"\n  Order-Flow Dashboard  ->  http://{settings.host}:{settings.port}\n")
uvicorn.run("app.server:app", host=settings.host, port=settings.port, log_level="warning")
