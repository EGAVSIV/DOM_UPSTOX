"""Run:  python -m unittest discover -s tests -v"""
import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
os.environ.setdefault("RULES_TMP", "1")

from app.alerts import AlertManager  # noqa: E402
from app.config import settings  # noqa: E402
from app.engine import Engine  # noqa: E402
from app.instruments import Sym  # noqa: E402

settings.rules_file = Path(tempfile.mkdtemp()) / "rules.json"
settings.data_dir = Path(tempfile.mkdtemp())

SYM = Sym("TEST", "Test Ltd", "STOCK", "NSE_EQ|TEST", "EQ", 100, 0.05, "NSE_EQ|TEST", None, None, None)
KEY = SYM.key


def feed(ts, ltp, vtt, bid=100.00, ask=100.05, bq=5000, aq=5000, depth=None):
    lv = depth or [{"bidQ": str(bq), "bidP": bid, "askQ": str(aq), "askP": ask}]
    return {"type": "live_feed", "currentTs": str(ts), "feeds": {KEY: {"fullFeed": {"marketFF": {
        "ltpc": {"ltp": ltp, "cp": 99.0}, "marketLevel": {"bidAskQuote": lv}, "vtt": str(vtt), "atp": 100.0,
        "tbq": 10000, "tsq": 10000}}}}}


class EngineTests(unittest.TestCase):
    def setUp(self):
        self.alerts = AlertManager()
        self.alerts.db = None
        self.eng = Engine([SYM], self.alerts)
        self.st = self.eng.states["TEST"]
        self.t = 1_800_000_000_000

    def push(self, **kw):
        self.t += 1000
        self.eng.on_message(feed(self.t, **kw))

    def test_trade_at_ask_is_buy_and_at_bid_is_sell(self):
        self.push(ltp=100.00, vtt=1000)                      # baseline
        self.push(ltp=100.05, vtt=2000)                      # +1000 at the ask
        self.assertEqual(self.st.s_buyq, 1000)
        self.push(ltp=100.00, vtt=2600)                      # +600 at the bid
        self.assertEqual(self.st.s_sellq, 600)

    def test_no_volume_change_no_trade(self):
        self.push(ltp=100.00, vtt=1000)
        self.push(ltp=100.05, vtt=1000)
        self.assertEqual(self.st.s_buyq + self.st.s_sellq, 0)

    def test_tick_rule_inside_spread(self):
        self.push(ltp=100.00, vtt=1000, bid=99.90, ask=100.20)
        self.push(ltp=100.10, vtt=1500, bid=99.90, ask=100.20)   # between bid/ask, mid=100.05 -> above mid -> buy
        self.assertEqual(self.st.s_buyq, 500)
        self.push(ltp=100.00, vtt=1900, bid=99.90, ask=100.20)   # below mid -> sell
        self.assertEqual(self.st.s_sellq, 400)

    def test_new_session_resets(self):
        self.push(ltp=100.00, vtt=5000)
        self.push(ltp=100.05, vtt=6000)
        self.push(ltp=100.05, vtt=100)                        # vtt fell: new day
        self.assertEqual(self.st.s_buyq, 0)

    def test_big_print_alert(self):
        for i in range(30):                                   # build a baseline of small bursts
            self.push(ltp=100.05, vtt=1000 + 100 * (i + 1))
        self.push(ltp=100.05, vtt=4000 + 200_000)             # 200k shares x 100 = Rs 2 Cr
        rules = [a["rule"] for a in self.alerts.history]
        self.assertIn("BIG_PRINT", rules)
        a = [x for x in self.alerts.history if x["rule"] == "BIG_PRINT"][-1]
        self.assertEqual(a["side"], "BULL")

    def test_wall_alert_needs_persistence(self):
        base = [{"bidQ": "1000", "bidP": 100.00 - 0.05 * i, "askQ": "1000", "askP": 100.05 + 0.05 * i} for i in range(5)]
        for _ in range(40):
            self.push(ltp=100.0, vtt=1000, depth=base)
        wall = [dict(x) for x in base]
        wall[1]["bidQ"] = "900000"                            # 9 lakh shares ~ Rs 9 Cr bid wall
        self.t_wall = self.t
        for i in range(12):
            self.t += 1000
            self.eng.on_message(feed(self.t, 100.0, 1000, depth=wall))
            self.eng.tick(self.t)
        self.assertTrue(any(a["rule"] == "WALL" and a["side"] == "BULL" for a in self.alerts.history))

    def test_scan_row_fields(self):
        self.push(ltp=100.00, vtt=1000)
        self.push(ltp=100.05, vtt=3000)
        rows = self.eng.tick(self.t)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0][0], "TEST")


if __name__ == "__main__":
    unittest.main()
