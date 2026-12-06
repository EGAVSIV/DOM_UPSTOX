"""Order-flow engine.

The Upstox feed is snapshot based (LTP, 5-level depth, total volume).  Trades are INFERRED:
  * new volume   = change in 'vtt' (volume traded today) between two updates
  * trade price  = last traded price of the update
  * aggressor    = quote rule against the previous best bid / ask, then mid-price, then tick rule
This is the standard way to approximate buy/sell pressure from a snapshot feed.  It is not exchange tick data.
"""
from __future__ import annotations

import csv
import time
from array import array
from collections import deque
from datetime import datetime
from zoneinfo import ZoneInfo
from typing import Optional

from .alerts import AlertManager, fmt_inr
from .config import settings
from .instruments import Sym

FIELDS = ["sym", "ltp", "chg", "vtt", "val", "d1", "d5", "d5v", "bp5", "imb", "tb", "bigB", "bigS",
          "cvd", "score", "a5", "la", "lat", "las", "oi", "oic", "src", "age"]


def _f(x, d=0.0) -> float:
    try:
        return float(x)
    except (TypeError, ValueError):
        return d


def _i(x, d=0) -> int:
    try:
        return int(float(x))
    except (TypeError, ValueError):
        return d


class SymState:
    def __init__(self, info: Sym, hist_s: int) -> None:
        self.info = info
        self.ltp = 0.0
        self.prev_ltp = 0.0
        self.cp = 0.0
        self.vtt: Optional[int] = None
        self.atp = 0.0
        self.oi = 0.0
        self.tbq = 0.0
        self.tsq = 0.0
        self.bids: list = []
        self.asks: list = []
        self.ts = 0
        self.last_side = 1
        self.seq = 0
        self.s_buyq = self.s_sellq = 0
        self.s_buyv = self.s_sellv = 0.0
        self.bars: deque = deque(maxlen=hist_s)          # array('d') [sec,o,h,l,c,buyq,sellq,n,buyv,sellv]
        self.mbars: deque = deque(maxlen=120)            # [min,o,h,l,c,buyq,sellq,buyv,sellv,n]
        self.snaps: deque = deque(maxlen=hist_s)         # array('d') [sec,nb,na, bp,bq.., ap,aq..]
        self.trades: deque = deque(maxlen=4000)          # tuple (seq,ts,px,qty,side,big)
        self.bigs: deque = deque(maxlen=300)             # (ts, side, val)
        self.prof: deque = deque(maxlen=hist_s // 60 + 3)  # [minute, {pk:[b,s]}]
        self.sprof: dict = {}
        self.ewma_val = 0.0
        self.ewma_val_prev = 0.0
        self.ewma_lvl = 0.0
        self.oi_hist: deque = deque(maxlen=60)
        self.wall: dict = {"b": None, "a": None}
        self.imb_state = (0, 0)
        self.prev_eval_ltp = 0.0
        self.last_alert = (0, "", "")
        self.n60 = 0
        self.score = 0.0
        self.row: list = []
        self.n_msgs = 0

    # ---------------------------------------------------------------- session
    def reset_session(self) -> None:
        self.s_buyq = self.s_sellq = 0
        self.s_buyv = self.s_sellv = 0.0
        self.sprof.clear()
        self.bars.clear(); self.mbars.clear(); self.snaps.clear(); self.trades.clear()
        self.bigs.clear(); self.prof.clear(); self.oi_hist.clear()

    # ---------------------------------------------------------------- classification
    def _classify(self, px: float, pb: list, pa: list) -> int:
        bb = pb[0][0] if pb else (self.bids[0][0] if self.bids else 0.0)
        ba = pa[0][0] if pa else (self.asks[0][0] if self.asks else 0.0)
        if ba and px >= ba:
            return 1
        if bb and px <= bb:
            return -1
        if bb and ba:
            mid = (bb + ba) / 2
            if px > mid:
                return 1
            if px < mid:
                return -1
        if px > self.prev_ltp > 0:
            return 1
        if 0 < px < self.prev_ltp:
            return -1
        return self.last_side

    # ---------------------------------------------------------------- bars
    def _price_bars(self, ts: int, px: float) -> None:
        sec = ts // 1000
        if not self.bars or self.bars[-1][0] != sec:
            self.bars.append(array('d', (sec, px, px, px, px, 0.0, 0.0, 0.0, 0.0, 0.0)))
        else:
            b = self.bars[-1]
            b[2] = max(b[2], px); b[3] = min(b[3], px); b[4] = px
        mn = sec // 60
        if not self.mbars or self.mbars[-1][0] != mn:
            self.mbars.append([mn, px, px, px, px, 0, 0, 0.0, 0.0, 0])
            if self.oi > 0:
                self.oi_hist.append((mn, self.oi, px))
        else:
            m = self.mbars[-1]
            m[2] = max(m[2], px); m[3] = min(m[3], px); m[4] = px

    def _add_trade(self, ts: int, px: float, qty: int, side: int, big_min: float, big_mult: float) -> dict:
        self.seq += 1
        val = px * qty
        self.ewma_val_prev = self.ewma_val
        base = max(self.ewma_val, 1.0)
        big = val >= big_min and val >= big_mult * base
        self.ewma_val = val if self.ewma_val == 0 else self.ewma_val + 0.05 * (min(val, 5 * base) - self.ewma_val)
        self.last_side = side

        b = self.bars[-1]
        m = self.mbars[-1]
        if side > 0:
            b[5] += qty; b[8] += val; m[5] += qty; m[7] += val
            self.s_buyq += qty; self.s_buyv += val
        else:
            b[6] += qty; b[9] += val; m[6] += qty; m[8] += val
            self.s_sellq += qty; self.s_sellv += val
        b[7] += 1; m[9] += 1

        tick = self.info.tick or 0.05
        pk = round(px / tick)
        mn = ts // 60000
        if not self.prof or self.prof[-1][0] != mn:
            self.prof.append([mn, {}])
        d = self.prof[-1][1].setdefault(pk, [0, 0])
        sp = self.sprof.setdefault(pk, [0, 0])
        if side > 0:
            d[0] += qty; sp[0] += qty
        else:
            d[1] += qty; sp[1] += qty

        tr = {"seq": self.seq, "ts": ts, "px": px, "qty": qty, "side": side, "big": big}
        self.trades.append((self.seq, ts, px, qty, side, 1 if big else 0))
        if big:
            self.bigs.append((ts, side, val))
        return tr

    # ---------------------------------------------------------------- main update
    def update(self, ts: int, f: dict, big_min: float, big_mult: float) -> Optional[dict]:
        self.n_msgs += 1
        ltpc = f.get("ltpc") or {}
        ltp = _f(ltpc.get("ltp"))
        cp = _f(ltpc.get("cp"))
        if cp > 0:
            self.cp = cp
        levels = (f.get("marketLevel") or {}).get("bidAskQuote") or []
        pb, pa = self.bids, self.asks
        if levels:
            bids, asks = [], []
            for l in levels:
                bp, bq, ap, aq = _f(l.get("bidP")), _i(l.get("bidQ")), _f(l.get("askP")), _i(l.get("askQ"))
                if bp > 0 and bq > 0:
                    bids.append((bp, bq))
                if ap > 0 and aq > 0:
                    asks.append((ap, aq))
            self.bids, self.asks = bids, asks
        if "tbq" in f:
            self.tbq = _f(f.get("tbq"))
        if "tsq" in f:
            self.tsq = _f(f.get("tsq"))
        atp = _f(f.get("atp"))
        if atp > 0:
            self.atp = atp
        oi = _f(f.get("oi"))
        if oi > 0:
            self.oi = oi
        self.ts = ts

        if ltp <= 0:
            return None
        self.prev_ltp, self.ltp = (self.ltp or ltp), ltp
        self._price_bars(ts, ltp)

        # depth snapshot once per second
        sec = ts // 1000
        if levels and (not self.snaps or self.snaps[-1][0] != sec):
            flat = [x for pq in self.bids for x in pq] + [x for pq in self.asks for x in pq]
            self.snaps.append(array('d', [sec, len(self.bids), len(self.asks)] + flat))
            qs = [q for _, q in self.bids] + [q for _, q in self.asks]
            if len(qs) >= 4:
                qs.sort()
                avg = sum(qs[:-1]) / (len(qs) - 1)          # exclude the biggest level
                self.ewma_lvl = avg if self.ewma_lvl == 0 else 0.98 * self.ewma_lvl + 0.02 * avg

        # trade inference
        vtt = _i(f.get("vtt"), -1)
        tr = None
        if vtt >= 0:
            if self.vtt is None:
                self.vtt = vtt
            else:
                dv = vtt - self.vtt
                if dv < 0:                       # new trading day
                    self.reset_session()
                    self._price_bars(ts, ltp)
                    self.vtt = vtt
                    dv = 0
                else:
                    self.vtt = vtt
                if dv > 0:
                    side = self._classify(ltp, pb, pa)
                    tr = self._add_trade(ts, ltp, dv, side, big_min, big_mult)
        return tr


def _snap_out(a) -> list:
    nb, na = int(a[1]), int(a[2])
    flat = a[3:]
    return [int(a[0]), list(flat[:2 * nb]), list(flat[2 * nb:2 * nb + 2 * na])]


def _bar_out(b) -> list:
    return [int(b[0]), b[1], b[2], b[3], b[4], int(b[5]), int(b[6])]


class Engine:
    def __init__(self, universe: list[Sym], alerts: AlertManager) -> None:
        self.alerts = alerts
        self.states: dict[str, SymState] = {s.sym: SymState(s, settings.history_s) for s in universe}
        self.by_key: dict[str, SymState] = {st.info.key: st for st in self.states.values()}
        self.market_status: dict = {}
        self.msg_count = 0
        self.last_msg_ts = 0.0
        self._csv = None
        self._csv_w = None
        self._csv_day = ""

    # ------------------------------------------------------------ ingest
    def on_message(self, msg: dict) -> None:
        typ = msg.get("type")
        if typ == "market_info":
            self.market_status = (msg.get("marketInfo") or {}).get("segmentStatus") or {}
            return
        feeds = msg.get("feeds")
        if not feeds:
            return
        ts = _i(msg.get("currentTs"), int(time.time() * 1000))
        self.msg_count += 1
        self.last_msg_ts = time.time()
        bm, bx = self.alerts.big_params()
        for key, feed in feeds.items():
            st = self.by_key.get(key)
            if not st:
                continue
            ff = (feed.get("fullFeed") or {}).get("marketFF")
            if ff is None:
                lt = feed.get("ltpc")
                if lt is None:
                    continue
                ff = {"ltpc": lt}
            tr = st.update(ts, ff, bm, bx)
            if tr:
                self.alerts.on_trade(st, tr)
                self._record(st, tr)

    def _record(self, st: SymState, tr: dict) -> None:
        if not settings.record_trades:
            return
        day = datetime.now(ZoneInfo("Asia/Kolkata")).strftime("%Y%m%d")
        if day != self._csv_day:
            if self._csv:
                self._csv.close()
            self._csv = open(settings.data_dir / f"trades_{day}.csv", "a", newline="", encoding="utf-8")
            self._csv_w = csv.writer(self._csv)
            self._csv_day = day
        self._csv_w.writerow([tr["ts"], st.info.sym, tr["px"], tr["qty"], tr["side"], int(tr["big"])])

    # ------------------------------------------------------------ windows
    @staticmethod
    def _w_sec(st: SymState, now_s: int, secs: int) -> tuple:
        bq = sq = 0
        bv = sv = 0.0
        n = 0
        first = None
        last = 0.0
        for b in reversed(st.bars):
            if b[0] < now_s - secs:
                break
            bq += b[5]; sq += b[6]; bv += b[8]; sv += b[9]; n += b[7]
            first = b[1]
            if not last:
                last = b[4]
        return bq, sq, bv, sv, first or 0.0, last, n

    @staticmethod
    def _w_min(st: SymState, now_m: int, mins: int) -> tuple:
        bq = sq = 0
        bv = sv = 0.0
        first = 0.0
        last = 0.0
        for m in reversed(st.mbars):
            if m[0] <= now_m - mins:
                break
            bq += m[5]; sq += m[6]; bv += m[7]; sv += m[8]
            first = m[1]
            if not last:
                last = m[4]
        return bq, sq, bv, sv, first, last

    def _ctx(self, st: SymState, now_ms: int) -> dict:
        now_s, now_m = now_ms // 1000, now_ms // 60000
        w60 = self._w_sec(st, now_s, 60)
        st.n60 = w60[6]
        w5 = self._w_min(st, now_m, 5)
        w15 = self._w_min(st, now_m, 15)
        hi15 = lo15 = 0.0
        qsum = 0
        ncm = 0
        for m in reversed(st.mbars):
            if m[0] >= now_m:
                continue
            if m[0] < now_m - 15:
                break
            hi15 = max(hi15, m[2])
            lo15 = m[3] if lo15 == 0 else min(lo15, m[3])
            qsum += m[5] + m[6]
            ncm += 1
        bq = sum(q for _, q in st.bids)
        aq = sum(q for _, q in st.asks)
        imb = (bq - aq) / (bq + aq) if (bq + aq) > 0 else 0.0
        dnot = sum(p * q for p, q in st.bids) + sum(p * q for p, q in st.asks)
        return {"w60": w60[:6], "w5": w5, "w15": w15, "hi15": hi15, "lo15": lo15,
                "avgmin_q": (qsum / ncm) if ncm else 0.0, "ncm": ncm, "imb": imb, "dnotional": dnot}

    # ------------------------------------------------------------ periodic tick
    def tick(self, now_ms: Optional[int] = None) -> list:
        """Evaluate alerts and build scanner rows. Called once per second."""
        now_ms = now_ms or int(time.time() * 1000)
        rows = []
        act_val = settings.flow_active_value
        for st in self.states.values():
            if not st.ltp:
                continue
            c = self._ctx(st, st.ts or now_ms)
            self.alerts.evaluate(st, c, now_ms)
            w60, w5 = c["w60"], c["w5"]
            t60 = w60[0] + w60[1]
            t5 = w5[0] + w5[1]
            r1 = (w60[0] - w60[1]) / t60 if t60 else 0.0
            r5 = (w5[0] - w5[1]) / t5 if t5 else 0.0
            a5 = w5[2] + w5[3]
            act = min(1.0, a5 / act_val) if act_val > 0 else 1.0
            st.score = round(100 * act * (0.5 * r5 + 0.3 * r1 + 0.2 * c["imb"]), 1)
            tbs = st.tbq + st.tsq
            tb = (st.tbq - st.tsq) / tbs if tbs > 0 else 0.0
            cutoff = (st.ts or now_ms) - 15 * 60 * 1000
            bigB = bigS = 0
            for ts, side, val in reversed(st.bigs):
                if ts < cutoff:
                    break
                if side > 0:
                    bigB += 1
                else:
                    bigS += 1
            chg = (st.ltp - st.cp) / st.cp * 100 if st.cp else 0.0
            oic = 0.0
            if st.oi_hist and st.oi > 0:
                old = next((x for x in st.oi_hist if x[0] <= (st.ts or now_ms) // 60000 - 15), None)
                if old and old[1] > 0:
                    oic = (st.oi - old[1]) / old[1] * 100
            row = [st.info.sym, round(st.ltp, 2), round(chg, 2), st.vtt or 0, round((st.vtt or 0) * st.atp),
                   w60[0] - w60[1], w5[0] - w5[1], round(w5[2] - w5[3]), round(100 * w5[0] / t5) if t5 else 50,
                   round(c["imb"], 2), round(tb, 2), bigB, bigS, st.s_buyq - st.s_sellq, st.score, round(a5),
                   st.last_alert[1], st.last_alert[0], st.last_alert[2], st.oi, round(oic, 2),
                   st.info.source, round(now_ms / 1000 - (st.ts or 0) / 1000)]
            st.row = row
            rows.append(row)
        return rows

    # ------------------------------------------------------------ detail views
    def state(self, sym: str) -> Optional[SymState]:
        return self.states.get(sym)

    def _stat(self, st: SymState) -> dict:
        now_ms = st.ts or int(time.time() * 1000)
        c = self._ctx(st, now_ms)
        w60, w5, w15 = c["w60"], c["w5"], c["w15"]
        bq = sum(q for _, q in st.bids); aq = sum(q for _, q in st.asks)
        return {
            "sym": st.info.sym, "ltp": st.ltp, "cp": st.cp, "atp": st.atp, "vtt": st.vtt or 0, "oi": st.oi,
            "tbq": st.tbq, "tsq": st.tsq, "bidq": bq, "askq": aq, "imb": round(c["imb"], 3),
            "w60": [w60[0], w60[1], round(w60[2]), round(w60[3])],
            "w5": [w5[0], w5[1], round(w5[2]), round(w5[3])],
            "w15": [w15[0], w15[1], round(w15[2]), round(w15[3])],
            "ses": [st.s_buyq, st.s_sellq, round(st.s_buyv), round(st.s_sellv)],
            "score": st.score, "ts": st.ts, "row": st.row,
            "spread": round(st.asks[0][0] - st.bids[0][0], 4) if st.asks and st.bids else 0,
        }

    def profile(self, st: SymState, mins: int) -> list:
        if mins <= 0:
            src = st.sprof
        else:
            lim = (st.ts // 60000) - mins
            src = {}
            for m, d in st.prof:
                if m > lim:
                    for pk, (b, s) in d.items():
                        x = src.setdefault(pk, [0, 0])
                        x[0] += b; x[1] += s
        t = st.info.tick or 0.05
        return [[round(pk * t, 4), v[0], v[1]] for pk, v in sorted(src.items())]

    def history(self, sym: str, window_s: int, prof_min: int) -> Optional[dict]:
        st = self.states.get(sym)
        if not st:
            return None
        now_s = (st.ts // 1000) if st.ts else int(time.time())
        lo = now_s - window_s
        bars = [_bar_out(b) for b in st.bars if b[0] >= lo]
        snaps = [_snap_out(a) for a in st.snaps if a[0] >= lo]
        trades = [list(t) for t in st.trades if t[1] >= lo * 1000]
        return {"t": "hist", "sym": sym, "info": st.info.public(), "window": window_s, "bars": bars, "snaps": snaps,
                "trades": trades[-6000:], "prof": self.profile(st, prof_min), "stat": self._stat(st),
                "depth": {"b": st.bids, "a": st.asks}, "seq": st.seq, "bigmin": self.alerts.big_params()[0]}

    def update(self, sym: str, last_seq: int, last_snap: int, prof_min: Optional[int]) -> Optional[dict]:
        st = self.states.get(sym)
        if not st or not st.ltp:
            return None
        new = []
        for t in reversed(st.trades):
            if t[0] <= last_seq:
                break
            new.append(list(t))
        new.reverse()
        b = st.bars[-1] if st.bars else None
        snap = None
        if st.snaps and st.snaps[-1][0] > last_snap:
            snap = _snap_out(st.snaps[-1])
        out = {"t": "upd", "sym": sym, "trades": new, "seq": st.seq,
               "bar": _bar_out(b) if b else None,
               "snap": snap, "depth": {"b": st.bids, "a": st.asks}, "stat": self._stat(st)}
        if prof_min is not None:
            out["prof"] = self.profile(st, prof_min)
        return out
