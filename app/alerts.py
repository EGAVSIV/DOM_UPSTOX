"""Alert rules + manager (predefined big-order-flow conditions)."""
from __future__ import annotations

import copy
import json
import sqlite3
import threading
import time
from collections import deque
from datetime import datetime
from typing import Optional

import requests

from .config import settings

# ───────────────────────── Predefined rules ─────────────────────────
# value thresholds are in INR (notional = price x quantity)
DEFAULT_RULES: dict = {
    "BIG_PRINT": {
        "name": "Big print",
        "desc": "A single burst of aggressive buying/selling worth more than the minimum value AND many times the symbol's usual burst size.",
        "enabled": True, "cooldown": 20,
        "params": {
            "min_value": {"v": 10_000_000, "label": "Min value (₹)", "step": 500_000},
            "mult": {"v": 10, "label": "× average burst", "step": 1},
        },
    },
    "BURST": {
        "name": "Aggressive buy/sell burst (60 s)",
        "desc": "In the last 60 seconds, one side hit the book far harder than the other (value and share both above thresholds).",
        "enabled": True, "cooldown": 180,
        "params": {
            "min_value": {"v": 20_000_000, "label": "Min value in 60 s (₹)", "step": 1_000_000},
            "share": {"v": 0.70, "label": "Min share of volume (0-1)", "step": 0.05},
        },
    },
    "VOL_SPIKE": {
        "name": "Volume spike",
        "desc": "Last-60-second volume is many times the average per-minute volume of the previous 15 minutes.",
        "enabled": True, "cooldown": 300,
        "params": {
            "mult": {"v": 3.0, "label": "× avg 1-min volume", "step": 0.5},
            "min_value": {"v": 20_000_000, "label": "Min value in 60 s (₹)", "step": 1_000_000},
        },
    },
    "WALL": {
        "name": "Bid / ask wall",
        "desc": "A resting order in the visible book is far larger than the typical level and stays there (liquidity wall).",
        "enabled": True, "cooldown": 300,
        "params": {
            "mult": {"v": 5.0, "label": "× avg level size", "step": 0.5},
            "min_value": {"v": 30_000_000, "label": "Min wall value (₹)", "step": 1_000_000},
            "hold_s": {"v": 5, "label": "Must persist (s)", "step": 1},
        },
    },
    "IMBALANCE": {
        "name": "Order-book imbalance",
        "desc": "Visible bid quantity dominates ask quantity (or vice-versa) and the imbalance persists.",
        "enabled": True, "cooldown": 300,
        "params": {
            "thresh": {"v": 0.65, "label": "Imbalance (0-1)", "step": 0.05},
            "hold_s": {"v": 15, "label": "Must persist (s)", "step": 1},
            "min_value": {"v": 20_000_000, "label": "Min book value (₹)", "step": 1_000_000},
        },
    },
    "ABSORB": {
        "name": "Absorption",
        "desc": "Heavy aggressive selling but price does not fall (bullish absorption) - or heavy buying but price does not rise (bearish).",
        "enabled": True, "cooldown": 300,
        "params": {
            "min_value": {"v": 20_000_000, "label": "Min value in 60 s (₹)", "step": 1_000_000},
            "ratio": {"v": 0.50, "label": "Min |delta ratio| (0-1)", "step": 0.05},
        },
    },
    "DIVERGENCE": {
        "name": "Price / delta divergence (5 min)",
        "desc": "Price rises while net aggressive delta is negative (bearish) - or price falls while delta is positive (bullish).",
        "enabled": True, "cooldown": 600,
        "params": {
            "move_pct": {"v": 0.20, "label": "Min price move (%)", "step": 0.05},
            "ratio": {"v": 0.25, "label": "Min |delta ratio| (0-1)", "step": 0.05},
            "min_value": {"v": 30_000_000, "label": "Min traded value 5 m (₹)", "step": 1_000_000},
        },
    },
    "BREAKOUT_FLOW": {
        "name": "Breakout with flow",
        "desc": "Price breaks the previous 15-minute high/low while 60-second delta and volume confirm the direction.",
        "enabled": True, "cooldown": 600,
        "params": {
            "ratio": {"v": 0.30, "label": "Min delta ratio (0-1)", "step": 0.05},
            "vol_mult": {"v": 1.5, "label": "× avg 1-min volume", "step": 0.1},
            "min_value": {"v": 20_000_000, "label": "Min value in 60 s (₹)", "step": 1_000_000},
        },
    },
    "OI_BUILDUP": {
        "name": "Open-interest build-up (FUT source)",
        "desc": "15-minute OI change together with price direction: long build-up, short build-up, short covering, long unwinding. Needs FLOW_SOURCE=FUT.",
        "enabled": True, "cooldown": 900,
        "params": {
            "oi_pct": {"v": 1.0, "label": "Min OI change (%)", "step": 0.1},
            "move_pct": {"v": 0.30, "label": "Min price move (%)", "step": 0.05},
        },
    },
}

SHORT = {"BIG_PRINT": "BIG", "BURST": "BURST", "VOL_SPIKE": "VOL", "WALL": "WALL", "IMBALANCE": "IMB",
         "ABSORB": "ABS", "DIVERGENCE": "DIV", "BREAKOUT_FLOW": "BRK", "OI_BUILDUP": "OI"}


def fmt_inr(v: float) -> str:
    v = abs(v)
    if v >= 1e7:
        return f"₹{v / 1e7:.2f} Cr"
    if v >= 1e5:
        return f"₹{v / 1e5:.1f} L"
    return f"₹{v:,.0f}"


def _sev(ratio: float) -> int:
    return 3 if ratio >= 3 else 2 if ratio >= 1.6 else 1


class AlertManager:
    def __init__(self) -> None:
        self.rules = copy.deepcopy(DEFAULT_RULES)
        self.history: deque = deque(maxlen=600)
        self.outbox: list = []
        self.cool: dict = {}
        self._id = 0
        self._lock = threading.Lock()
        self._load_rules()
        self._db_init()

    # ---------- rules persistence ----------
    def _load_rules(self) -> None:
        try:
            if settings.rules_file.is_file():
                user = json.loads(settings.rules_file.read_text(encoding="utf-8"))
                self.apply_user_rules(user, save=False)
        except Exception as e:  # noqa
            print("[alerts] could not read rules.json:", e)

    def apply_user_rules(self, user: dict, save: bool = True) -> None:
        for rid, u in (user or {}).items():
            r = self.rules.get(rid)
            if not r:
                continue
            if "enabled" in u:
                r["enabled"] = bool(u["enabled"])
            if "cooldown" in u:
                r["cooldown"] = max(0, int(float(u["cooldown"])))
            for k, v in (u.get("params") or {}).items():
                if k in r["params"]:
                    try:
                        r["params"][k]["v"] = float(v) if isinstance(DEFAULT_RULES[rid]["params"][k]["v"], float) else type(DEFAULT_RULES[rid]["params"][k]["v"])(float(v))
                    except Exception:
                        pass
        if save:
            out = {rid: {"enabled": r["enabled"], "cooldown": r["cooldown"], "params": {k: p["v"] for k, p in r["params"].items()}}
                   for rid, r in self.rules.items()}
            settings.rules_file.write_text(json.dumps(out, indent=2), encoding="utf-8")

    def rules_public(self) -> dict:
        return self.rules

    def P(self, rid: str, key: str) -> float:
        return self.rules[rid]["params"][key]["v"]

    # ---------- sqlite ----------
    def _db_init(self) -> None:
        self.db_path = settings.data_dir / "alerts.db"
        try:
            self.db = sqlite3.connect(self.db_path, check_same_thread=False)
            self.db.execute("""CREATE TABLE IF NOT EXISTS alerts(
                id INTEGER PRIMARY KEY AUTOINCREMENT, ts INTEGER, sym TEXT, rule TEXT, side TEXT,
                sev INTEGER, title TEXT, msg TEXT, px REAL)""")
            self.db.commit()
            from zoneinfo import ZoneInfo
            start = int(datetime.now(ZoneInfo("Asia/Kolkata")).replace(hour=0, minute=0, second=0, microsecond=0).timestamp() * 1000)
            rows = self.db.execute(
                "SELECT id,ts,sym,rule,side,sev,title,msg,px FROM alerts WHERE ts>=? ORDER BY id DESC LIMIT 300", (start,)).fetchall()
            for r in reversed(rows):
                self.history.append({"id": r[0], "ts": r[1], "sym": r[2], "rule": r[3], "side": r[4],
                                     "sev": r[5], "title": r[6], "msg": r[7], "px": r[8]})
                self._id = max(self._id, r[0])
        except Exception as e:  # noqa
            print("[alerts] sqlite disabled:", e)
            self.db = None

    # ---------- emit ----------
    def _emit(self, st, rule: str, side: str, sev: int, title: str, msg: str, now_ms: int, cd_key: str = "") -> Optional[dict]:
        cd = self.rules[rule]["cooldown"]
        key = f"{st.info.sym}|{rule}|{side}|{cd_key}"
        last = self.cool.get(key, 0)
        if now_ms - last < cd * 1000:
            return None
        self.cool[key] = now_ms
        self._id += 1
        a = {"id": self._id, "ts": now_ms, "sym": st.info.sym, "rule": rule, "side": side, "sev": sev,
             "title": title, "msg": msg, "px": round(st.ltp, 2)}
        self.history.append(a)
        self.outbox.append(a)
        st.last_alert = (now_ms, SHORT.get(rule, rule), side)
        if self.db:
            try:
                self.db.execute("INSERT INTO alerts(ts,sym,rule,side,sev,title,msg,px) VALUES(?,?,?,?,?,?,?,?)",
                                (a["ts"], a["sym"], a["rule"], a["side"], a["sev"], a["title"], a["msg"], a["px"]))
                self.db.commit()
            except Exception:
                pass
        self._telegram(a)
        return a

    def _telegram(self, a: dict) -> None:
        if not (settings.telegram_token and settings.telegram_chat) or a["sev"] < settings.telegram_min_sev:
            return
        icon = "🟢" if a["side"] == "BULL" else "🔴" if a["side"] == "BEAR" else "🟡"
        text = f"{icon} {a['sym']} @ {a['px']}\n{a['title']}\n{a['msg']}"
        threading.Thread(target=self._send_tg, args=(text,), daemon=True).start()

    def _send_tg(self, text: str) -> None:
        try:
            requests.post(f"https://api.telegram.org/bot{settings.telegram_token}/sendMessage",
                          json={"chat_id": settings.telegram_chat, "text": text}, timeout=10)
        except Exception:
            pass

    def test_telegram(self) -> str:
        if not (settings.telegram_token and settings.telegram_chat):
            return "Telegram is not configured in .env"
        try:
            r = requests.post(f"https://api.telegram.org/bot{settings.telegram_token}/sendMessage",
                              json={"chat_id": settings.telegram_chat, "text": "✅ Order-flow dashboard: Telegram test"}, timeout=10)
            return "sent" if r.ok else f"Telegram error {r.status_code}: {r.text[:120]}"
        except Exception as e:  # noqa
            return f"failed: {e}"

    def drain(self) -> list:
        out, self.outbox = self.outbox, []
        return out

    # ---------- big-print helper used by the engine ----------
    def big_params(self) -> tuple[float, float]:
        return float(self.P("BIG_PRINT", "min_value")), float(self.P("BIG_PRINT", "mult"))

    # ---------- event rule: single trade ----------
    def on_trade(self, st, tr) -> None:
        r = self.rules["BIG_PRINT"]
        if not r["enabled"] or not tr["big"]:
            return
        val = tr["px"] * tr["qty"]
        buy = tr["side"] > 0
        mult = val / max(st.ewma_val_prev, 1.0)
        lots = tr["qty"] / max(st.info.lot, 1)
        self._emit(
            st, "BIG_PRINT", "BULL" if buy else "BEAR", _sev(val / self.P("BIG_PRINT", "min_value")),
            f"Big {'BUY' if buy else 'SELL'} print {fmt_inr(val)}",
            f"{tr['qty']:,} sh ({lots:,.1f} lots) @ {tr['px']:.2f} · {mult:.0f}× avg burst",
            tr["ts"], cd_key="p")

    # ---------- periodic rules (called once per second per symbol) ----------
    def evaluate(self, st, c, now_ms: int) -> None:
        R = self.rules
        w60 = c["w60"]
        bq, sq, bv, sv, first, last = w60
        tot_q, tot_v = bq + sq, bv + sv
        ratio60 = (bq - sq) / tot_q if tot_q > 0 else 0.0
        pchg60 = (last - first) / first * 100 if first else 0.0

        # 1. aggressive burst
        if R["BURST"]["enabled"] and tot_q > 0:
            mv, sh = self.P("BURST", "min_value"), self.P("BURST", "share")
            if bv >= mv and bq / tot_q >= sh:
                self._emit(st, "BURST", "BULL", _sev(bv / mv), f"Aggressive BUYING {fmt_inr(bv)} in 60 s",
                           f"{bq / tot_q * 100:.0f}% of volume lifted the offer · price {pchg60:+.2f}%", now_ms)
            elif sv >= mv and sq / tot_q >= sh:
                self._emit(st, "BURST", "BEAR", _sev(sv / mv), f"Aggressive SELLING {fmt_inr(sv)} in 60 s",
                           f"{sq / tot_q * 100:.0f}% of volume hit the bid · price {pchg60:+.2f}%", now_ms)

        # 2. volume spike
        if R["VOL_SPIKE"]["enabled"] and c["ncm"] >= 5 and c["avgmin_q"] > 0 and tot_q > 0:
            m, mv = self.P("VOL_SPIKE", "mult"), self.P("VOL_SPIKE", "min_value")
            if tot_q >= m * c["avgmin_q"] and tot_v >= mv:
                side = "BULL" if ratio60 >= 0.2 else "BEAR" if ratio60 <= -0.2 else "INFO"
                self._emit(st, "VOL_SPIKE", side, _sev(tot_q / (m * c["avgmin_q"])),
                           f"Volume spike {tot_q / c['avgmin_q']:.1f}× normal",
                           f"{fmt_inr(tot_v)} in 60 s · delta ratio {ratio60:+.2f}", now_ms)

        # 3. liquidity walls
        if R["WALL"]["enabled"] and st.ewma_lvl > 0:
            m, mv, hold = self.P("WALL", "mult"), self.P("WALL", "min_value"), self.P("WALL", "hold_s")
            for side_key, levels in (("b", st.bids), ("a", st.asks)):
                if not levels:
                    st.wall[side_key] = None
                    continue
                p, q = max(levels, key=lambda x: x[1])
                if q >= m * st.ewma_lvl and p * q >= mv:
                    w = st.wall.get(side_key)
                    if w and abs(w[0] - p) < 1e-9:
                        if now_ms - w[1] >= hold * 1000:
                            if side_key == "b":
                                self._emit(st, "WALL", "BULL", _sev(p * q / mv), f"BID wall {fmt_inr(p * q)} @ {p:.2f}",
                                           f"{q:,} sh resting · {q / st.ewma_lvl:.1f}× typical level (support)", now_ms, cd_key=f"{p:.2f}")
                            else:
                                self._emit(st, "WALL", "BEAR", _sev(p * q / mv), f"ASK wall {fmt_inr(p * q)} @ {p:.2f}",
                                           f"{q:,} sh resting · {q / st.ewma_lvl:.1f}× typical level (resistance)", now_ms, cd_key=f"{p:.2f}")
                    else:
                        st.wall[side_key] = (p, now_ms)
                else:
                    st.wall[side_key] = None

        # 4. imbalance
        if R["IMBALANCE"]["enabled"]:
            th, hold, mv = self.P("IMBALANCE", "thresh"), self.P("IMBALANCE", "hold_s"), self.P("IMBALANCE", "min_value")
            imb = c["imb"]
            if abs(imb) >= th and c["dnotional"] >= mv:
                sgn = 1 if imb > 0 else -1
                if st.imb_state[0] == sgn:
                    if now_ms - st.imb_state[1] >= hold * 1000:
                        self._emit(st, "IMBALANCE", "BULL" if sgn > 0 else "BEAR", 1 + (abs(imb) > 0.8),
                                   f"Book imbalance {imb:+.2f} ({'bids' if sgn > 0 else 'offers'} dominate)",
                                   f"visible book {fmt_inr(c['dnotional'])} · persisted {hold:.0f}s+", now_ms)
                else:
                    st.imb_state = (sgn, now_ms)
            else:
                st.imb_state = (0, now_ms)

        # 5. absorption
        if R["ABSORB"]["enabled"] and tot_v > 0:
            mv, rt = self.P("ABSORB", "min_value"), self.P("ABSORB", "ratio")
            if tot_v >= mv and st.n60 >= 5:
                if ratio60 <= -rt and pchg60 >= -0.02:
                    self._emit(st, "ABSORB", "BULL", _sev(sv / mv), f"Sell absorbed - {fmt_inr(sv)} sold, price holding",
                               f"delta ratio {ratio60:+.2f} but price {pchg60:+.2f}% (buyers absorbing)", now_ms)
                elif ratio60 >= rt and pchg60 <= 0.02:
                    self._emit(st, "ABSORB", "BEAR", _sev(bv / mv), f"Buy absorbed - {fmt_inr(bv)} bought, price stuck",
                               f"delta ratio {ratio60:+.2f} but price {pchg60:+.2f}% (sellers absorbing)", now_ms)

        # 6. divergence over 5 minutes
        w5 = c["w5"]
        if R["DIVERGENCE"]["enabled"] and w5[0] + w5[1] > 0 and w5[4]:
            mp, rt, mv = self.P("DIVERGENCE", "move_pct"), self.P("DIVERGENCE", "ratio"), self.P("DIVERGENCE", "min_value")
            r5 = (w5[0] - w5[1]) / (w5[0] + w5[1])
            p5 = (w5[5] - w5[4]) / w5[4] * 100
            if w5[2] + w5[3] >= mv:
                if p5 >= mp and r5 <= -rt:
                    self._emit(st, "DIVERGENCE", "BEAR", 2, f"Bearish divergence: price {p5:+.2f}% but delta {r5:+.2f}",
                               f"{fmt_inr(w5[2] + w5[3])} in 5 min · rally driven by passive buying, sellers hitting bids", now_ms)
                elif p5 <= -mp and r5 >= rt:
                    self._emit(st, "DIVERGENCE", "BULL", 2, f"Bullish divergence: price {p5:+.2f}% but delta {r5:+.2f}",
                               f"{fmt_inr(w5[2] + w5[3])} in 5 min · fall met by aggressive buying", now_ms)

        # 7. breakout with flow
        if R["BREAKOUT_FLOW"]["enabled"] and c["hi15"] and c["ncm"] >= 5:
            rt, vm, mv = self.P("BREAKOUT_FLOW", "ratio"), self.P("BREAKOUT_FLOW", "vol_mult"), self.P("BREAKOUT_FLOW", "min_value")
            prev = st.prev_eval_ltp
            if st.ltp > c["hi15"] and prev and prev <= c["hi15"] and ratio60 >= rt and tot_v >= mv and c["avgmin_q"] > 0 and tot_q >= vm * c["avgmin_q"]:
                self._emit(st, "BREAKOUT_FLOW", "BULL", 2, f"Breakout above 15-min high {c['hi15']:.2f} with buying",
                           f"delta ratio {ratio60:+.2f} · {fmt_inr(tot_v)} in 60 s", now_ms)
            elif st.ltp < c["lo15"] and prev and prev >= c["lo15"] and ratio60 <= -rt and tot_v >= mv and c["avgmin_q"] > 0 and tot_q >= vm * c["avgmin_q"]:
                self._emit(st, "BREAKOUT_FLOW", "BEAR", 2, f"Breakdown below 15-min low {c['lo15']:.2f} with selling",
                           f"delta ratio {ratio60:+.2f} · {fmt_inr(tot_v)} in 60 s", now_ms)
        st.prev_eval_ltp = st.ltp

        # 8. OI build-up (futures)
        if R["OI_BUILDUP"]["enabled"] and len(st.oi_hist) >= 2 and st.oi > 0:
            op, mp = self.P("OI_BUILDUP", "oi_pct"), self.P("OI_BUILDUP", "move_pct")
            m_now = now_ms // 60000
            old = next((x for x in st.oi_hist if x[0] <= m_now - 15), None)
            if old and old[1] > 0 and old[2] > 0:
                oi_chg = (st.oi - old[1]) / old[1] * 100
                px_chg = (st.ltp - old[2]) / old[2] * 100
                if abs(oi_chg) >= op and abs(px_chg) >= mp:
                    if px_chg > 0 and oi_chg > 0:
                        t, s = "Long build-up", "BULL"
                    elif px_chg < 0 and oi_chg > 0:
                        t, s = "Short build-up", "BEAR"
                    elif px_chg > 0 and oi_chg < 0:
                        t, s = "Short covering", "BULL"
                    else:
                        t, s = "Long unwinding", "BEAR"
                    self._emit(st, "OI_BUILDUP", s, 2, f"{t}: OI {oi_chg:+.1f}% / price {px_chg:+.2f}% (15 min)",
                               f"OI {st.oi:,.0f}", now_ms)
