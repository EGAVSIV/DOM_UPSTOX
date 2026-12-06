"""Build the F&O universe from the Upstox instruments file (NSE.json)."""
from __future__ import annotations

import gzip
import json
import shutil
import subprocess
import sys
import time
from dataclasses import dataclass, asdict
from datetime import datetime
from pathlib import Path
from typing import Optional
from zoneinfo import ZoneInfo

import requests

from .config import BASE_DIR, settings

IST = ZoneInfo("Asia/Kolkata")


@dataclass
class Sym:
    sym: str                 # display symbol, e.g. RELIANCE
    name: str                # company / index name
    kind: str                # STOCK | INDEX
    key: str                 # instrument_key that is subscribed on the feed
    source: str              # EQ | FUT  (what 'key' really is)
    lot: int                 # F&O lot size
    tick: float              # tick size of the subscribed instrument
    eq_key: Optional[str]
    fut_key: Optional[str]
    fut_symbol: Optional[str]
    expiry: Optional[str]    # nearest future expiry (YYYY-MM-DD)

    def public(self) -> dict:
        d = asdict(self)
        return d


MAIN_INDICES = {"NIFTY", "BANKNIFTY", "FINNIFTY", "MIDCPNIFTY", "NIFTYNXT50"}


def _tick(rec: dict) -> float:
    """tick_size in the Upstox file is expressed in paise (e.g. 5.0 -> Rs 0.05)."""
    t = float(rec.get("tick_size") or 5.0) / 100.0
    return t if t > 0 else 0.05


def find_nse_json() -> Path:
    candidates = []
    if settings.nse_json:
        candidates.append(Path(settings.nse_json).expanduser())
    candidates += [
        BASE_DIR / "data" / "NSE.json",
        BASE_DIR / "NSE.json",
        Path.cwd() / "NSE.json",
        Path.home() / "Downloads" / "NSE.json",
    ]
    for c in candidates:
        if c.is_file():
            return c
    raise FileNotFoundError(
        "NSE.json not found. Copy the Upstox instruments file to  data/NSE.json  "
        "(or set NSE_JSON in .env). Download: https://assets.upstox.com/market-quote/instruments/exchange/NSE.json.gz"
    )


def _build_universe(path: Path) -> list[Sym]:
    with open(path, "r", encoding="utf-8") as f:
        data = json.load(f)

    now_ms = time.time() * 1000
    roll_ms = settings.roll_days * 86_400_000

    futs: dict[str, list[dict]] = {}
    eq_by_key: dict[str, dict] = {}
    for x in data:
        seg = x.get("segment")
        typ = x.get("instrument_type")
        if seg == "NSE_FO" and typ == "FUT":
            if x.get("expiry", 0) < now_ms:
                continue
            futs.setdefault(x["underlying_symbol"], []).append(x)
        elif seg == "NSE_EQ" and typ == "EQ":
            eq_by_key[x["instrument_key"]] = x

    out: list[Sym] = []
    only = set(settings.only_symbols)
    for und, lst in futs.items():
        if only and und.upper() not in only:
            continue
        lst.sort(key=lambda r: r["expiry"])
        # nearest expiry that is not about to expire; fall back to the last one
        pick = next((r for r in lst if r["expiry"] - now_ms > roll_ms), lst[-1])
        is_index = pick.get("underlying_type") == "INDEX"
        if is_index and (not settings.include_indices or und not in MAIN_INDICES):
            continue
        expiry = datetime.fromtimestamp(pick["expiry"] / 1000, IST).strftime("%Y-%m-%d")

        eq = None if is_index else eq_by_key.get(pick.get("underlying_key"))
        use_eq = (not is_index) and settings.flow_source == "EQ" and eq is not None
        if use_eq:
            key, source, tick = eq["instrument_key"], "EQ", _tick(eq)
        else:
            key, source, tick = pick["instrument_key"], "FUT", _tick(pick)

        out.append(Sym(
            sym=und,
            name=pick.get("name") or und,
            kind="INDEX" if is_index else "STOCK",
            key=key,
            source=source,
            lot=int(pick.get("lot_size") or 1),
            tick=tick if tick > 0 else 0.05,
            eq_key=eq["instrument_key"] if eq else None,
            fut_key=pick["instrument_key"],
            fut_symbol=pick.get("trading_symbol"),
            expiry=expiry,
        ))
    out.sort(key=lambda s: (s.kind != "INDEX", s.sym))
    return out


# ───────────────────────── download + cache ─────────────────────────
def _today() -> str:
    return datetime.now(IST).strftime("%Y-%m-%d")


def _signature() -> str:
    return "|".join([settings.flow_source, str(settings.include_indices), str(settings.roll_days), ",".join(settings.only_symbols), _today()])


def ensure_instruments() -> Path:
    """Return the instruments file; download it (cloud default) when missing or older than ~20 h."""
    try:
        path = find_nse_json()
        stale = (time.time() - path.stat().st_mtime) > 20 * 3600
        if not (settings.auto_download and stale):
            return path
    except FileNotFoundError:
        path = None
        if not settings.auto_download:
            raise
    dest = settings.data_dir / "NSE.json"
    try:
        print("[instruments] downloading", settings.instruments_url, flush=True)
        r = requests.get(settings.instruments_url, stream=True, timeout=120)
        r.raise_for_status()
        tmp = dest.with_suffix(".tmp")
        if settings.instruments_url.endswith(".gz"):
            with gzip.GzipFile(fileobj=r.raw) as gz, open(tmp, "wb") as out:
                shutil.copyfileobj(gz, out, 1 << 20)
        else:
            with open(tmp, "wb") as out:
                shutil.copyfileobj(r.raw, out, 1 << 20)
        tmp.replace(dest)
        print(f"[instruments] saved {dest} ({dest.stat().st_size / 1e6:.1f} MB)", flush=True)
        return dest
    except Exception as e:  # noqa
        if path:
            print("[instruments] download failed, using existing file:", e, flush=True)
            return path
        raise RuntimeError(f"Could not download instruments from {settings.instruments_url}: {e}")


def _cache_file() -> Path:
    return settings.data_dir / "universe_cache.json"


def build_cache() -> int:
    path = ensure_instruments()
    syms = _build_universe(path)
    _cache_file().write_text(json.dumps({"sig": _signature(), "mtime": path.stat().st_mtime,
                                         "syms": [asdict(s) for s in syms]}), encoding="utf-8")
    return len(syms)


def load_universe() -> list[Sym]:
    """Load the F&O universe from a slim cache (built in a subprocess so the 40+ MB JSON never stays in RAM)."""
    cf = _cache_file()
    try:
        c = json.loads(cf.read_text(encoding="utf-8"))
        src = find_nse_json() if not settings.auto_download else None
        fresh = c.get("sig") == _signature() and (src is None or c.get("mtime", 0) >= src.stat().st_mtime)
        if fresh and c.get("syms"):
            return [Sym(**d) for d in c["syms"]]
    except Exception:
        pass
    try:
        r = subprocess.run([sys.executable, "-m", "app.instruments", "--build-cache"], cwd=str(BASE_DIR),
                           capture_output=True, text=True, timeout=600)
        if r.returncode == 0:
            c = json.loads(cf.read_text(encoding="utf-8"))
            return [Sym(**d) for d in c["syms"]]
        print("[instruments] cache build failed:", (r.stderr or r.stdout)[-400:], flush=True)
    except Exception as e:  # noqa
        print("[instruments] cache subprocess error:", e, flush=True)
    return _build_universe(ensure_instruments())          # last resort: in-process


if __name__ == "__main__":
    if "--build-cache" in sys.argv:
        print(build_cache(), "symbols cached")
    else:
        u = load_universe()
        print(len(u), "symbols")
        for s in u[:8]:
            print(s)
