"""Synthetic market feed (same dict format the real decoder produces) for demo mode and tests."""
from __future__ import annotations

import asyncio
import math
import random
import time
from typing import Callable

from .instruments import Sym

BASE_PRICES = {
    "RELIANCE": 1450, "HDFCBANK": 1000, "ICICIBANK": 1380, "SBIN": 840, "TCS": 3300, "INFY": 1650,
    "ITC": 410, "LT": 3700, "AXISBANK": 1180, "KOTAKBANK": 2100, "BHARTIARTL": 2050, "MARUTI": 12500,
    "TATASTEEL": 165, "NTPC": 335, "ONGC": 240, "SUNPHARMA": 1750, "TITAN": 3500, "WIPRO": 270,
    "NIFTY": 25700, "BANKNIFTY": 58500, "FINNIFTY": 27000, "MIDCPNIFTY": 13500, "NIFTYNXT50": 69000,
}


class SimSymbol:
    def __init__(self, info: Sym, rnd: random.Random) -> None:
        self.info = info
        self.rnd = rnd
        base = BASE_PRICES.get(info.sym) or rnd.choice([85, 140, 260, 480, 720, 950, 1300, 2100, 3400, 5200])
        base = max(base, info.tick * 800)
        self.px = round(base / info.tick) * info.tick
        self.cp = self.px * (1 + rnd.uniform(-0.01, 0.01))
        self.vtt = rnd.randint(200_000, 3_000_000)
        self.atp = self.px
        self.oi = rnd.randint(500_000, 9_000_000)
        self.regime = 0.0
        self.regime_left = 0
        self.rate = rnd.uniform(0.6, 1.8)                    # updates per second
        self.next_t = time.time() + rnd.uniform(0, 1.5)
        self.size_scale = max(1.0, 700_000 / max(self.px, 1) / 20)   # shares so that avg trade ~ lakhs
        self.wall_side = 0
        self.wall_left = 0

    def step(self) -> dict:
        r, t = self.rnd, self.info.tick
        if self.regime_left <= 0:
            self.regime = r.choice([0, 0, 0, 0, 0, 0.6, -0.6, 0.9, -0.9])
            self.regime_left = r.randint(60, 240)
        self.regime_left -= 1
        if self.wall_left <= 0 and r.random() < 0.01:
            self.wall_side = r.choice([-1, 1]); self.wall_left = r.randint(10, 60)
        self.wall_left -= 1
        if self.wall_left <= 0:
            self.wall_side = 0

        spread = t * r.choice([1, 1, 1, 2])
        mid = self.px
        bid0 = round((mid - spread / 2) / t) * t
        ask0 = bid0 + spread
        levels = []
        for i in range(5):
            bq = int(r.lognormvariate(math.log(self.size_scale * 3), 0.7)) + 1
            aq = int(r.lognormvariate(math.log(self.size_scale * 3), 0.7)) + 1
            if self.regime > 0.5:
                bq = int(bq * 1.6); aq = int(aq * 0.7)
            elif self.regime < -0.5:
                bq = int(bq * 0.7); aq = int(aq * 1.6)
            if i in (1, 2):
                if self.wall_side > 0:
                    bq *= 12
                elif self.wall_side < 0:
                    aq *= 12
            levels.append({"bidQ": str(bq), "bidP": round(bid0 - i * t, 4), "askQ": str(aq), "askP": round(ask0 + i * t, 4)})

        # trade burst
        buy_p = 0.5 + 0.38 * self.regime + r.uniform(-0.1, 0.1)
        n = r.choice([0, 1, 1, 2, 3])
        dv = 0
        side = 1
        for _ in range(n):
            side = 1 if r.random() < buy_p else -1
            q = int(r.lognormvariate(math.log(self.size_scale * 1.2), 0.9)) + 1
            if r.random() < 0.004 + 0.008 * abs(self.regime):
                q *= r.randint(60, 220)                       # big print
            dv += q
            self.px = ask0 if side > 0 else bid0
            if r.random() < 0.35 + 0.2 * abs(self.regime):
                self.px += side * t * r.choice([1, 1, 2])    # price walks with flow
        self.px = max(t, round(self.px / t) * t)
        self.vtt += dv
        self.atp = (self.atp * 0.999 + self.px * 0.001)
        if dv:
            self.oi += int(dv * 0.05 * (1 if r.random() < 0.55 else -1))
        ltt = int(time.time() * 1000)
        ff = {
            "ltpc": {"ltp": round(self.px, 4), "ltt": str(ltt), "ltq": str(max(dv, 1)), "cp": round(self.cp, 4)},
            "marketLevel": {"bidAskQuote": levels},
            "atp": round(self.atp, 2), "vtt": str(self.vtt), "oi": self.oi,
            "tbq": sum(int(l["bidQ"]) for l in levels) * 9, "tsq": sum(int(l["askQ"]) for l in levels) * 9,
        }
        return {"fullFeed": {"marketFF": ff}}


class Simulator:
    def __init__(self, universe: list[Sym], on_message: Callable[[dict], None], seed: int = 7) -> None:
        rnd = random.Random(seed)
        self.syms = [SimSymbol(s, random.Random(rnd.random())) for s in universe]
        self.on_message = on_message
        self._task = None
        self._stop = False

    def start(self) -> None:
        self._stop = False
        self._task = asyncio.create_task(self._run())

    async def stop(self) -> None:
        self._stop = True
        if self._task:
            self._task.cancel()
            try:
                await self._task
            except BaseException:
                pass

    async def _run(self) -> None:
        # first message: market status, like the real feed
        self.on_message({"type": "market_info", "currentTs": str(int(time.time() * 1000)),
                         "marketInfo": {"segmentStatus": {"NSE_EQ": "NORMAL_OPEN", "NSE_FO": "NORMAL_OPEN"}}})
        while not self._stop:
            now = time.time()
            feeds = {}
            for s in self.syms:
                if now >= s.next_t:
                    feeds[s.info.key] = s.step()
                    s.next_t = now + random.expovariate(s.rate)
            if feeds:
                self.on_message({"type": "live_feed", "feeds": feeds, "currentTs": str(int(now * 1000))})
            await asyncio.sleep(0.2)
