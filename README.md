# ⚡ Order-Flow Desk — Upstox F&O live order-flow dashboard

A local web app (Python + a single-page HTML dashboard) that streams **Upstox Market Data Feed V3** for **all F&O stocks
(+ NIFTY, BANKNIFTY, FINNIFTY, MIDCPNIFTY, NIFTYNXT50 via futures)**, infers who is hitting the book, and shows it in a
Bookmap-style view with a ranked scanner and a rule-based alert engine.

```
 Upstox WebSocket ─► Python engine ─► alert rules ─► browser dashboard (http://127.0.0.1:8000)
 (LTP + 5-level       (trade inference,   (9 predefined      scanner · heat-map + bubbles · DOM ·
  depth, volume)       delta, CVD, walls)  big-flow rules)    volume-at-price · tape · alerts
```

> **Want it online 24×7?** See **[DEPLOY.md](DEPLOY.md)** – GitHub → Render (password-protected, HTTPS, Telegram alerts while your laptop is off).

## 1. What you get

| Area | What it shows |
|---|---|
| **Symbol picker** (top-left) | Drop-down with every F&O symbol, type-to-search by symbol or company name, ↑/↓/Enter. |
| **Scanner** (left) | All symbols ranked by **Flow Score** (−100 sellers … +100 buyers). Tabs: Buyers / Sellers / Most active / Recent alerts / A–Z. Filters: stocks, indices, ★ watch-list, search box. Top-5 buyers & sellers on top. |
| **Chart** (centre) | Bookmap-style: **heat-map of resting orders** (5 levels/side), **bubbles = trades** sized by ₹ value (green = buyer aggressor, red = seller aggressor, white ring = big print), price line, **net-delta bars + cumulative delta** underneath. Wheel = zoom price axis, double-click = reset. |
| **Order book (DOM)** (right) | Live bid/ask ladder with size bars, ★ marks abnormal "wall" levels. |
| **Volume at price** | Buy/sell volume by price for 5 m / 15 m / 30 m / session, point-of-control highlighted. |
| **Flow statistics** | Net delta 60 s / 5 m / 15 m / session, buy %, book imbalance, total buy/sell qty, VWAP, OI (futures). |
| **Big-print tape** | Every large burst with ₹ value and lots. |
| **Alerts** | 9 predefined rules (below), pop-ups + sound + browser notification (+ optional Telegram), history saved in SQLite. |
| **Market Map** | Full-screen tile map of all symbols coloured by flow score. |

## 2. How the order flow is derived (please read)

Upstox's feed is a **snapshot feed**, not an exchange tick-by-tick trade tape. For each instrument it sends LTP, last-traded
quantity, **total volume traded today**, average price, 5 levels of depth, total buy/sell quantity (and OI for futures).
This app therefore **infers** trades:

1. **New volume** = change in *volume traded today* between two updates.
2. **Price** = last traded price of that update.
3. **Aggressor** = *quote rule* (price at/above previous best ask → buyer; at/below best bid → seller), then mid-price, then tick rule.

Consequences: several trades inside one update are merged into one "burst"; classification is statistically good but not
perfect; the heat-map shows **5 levels per side** (Upstox *Plus* users can turn on 30-level depth for the selected stock with
`D30_SELECTED=1`). Treat it as a *decision-support* tool, not as exchange-grade market-by-order data.

The history starts when you start the app (the feed has no replay), so alerts that need history (volume spike, breakout)
wait for ≥5 minutes of data.

### Flow Score
`score = 100 × activity × (0.5·Δratio₅ₘ + 0.3·Δratio₆₀ₛ + 0.2·bookImbalance)` where Δratio = (buy−sell)/(buy+sell) volume and
*activity* scales from 0→1 as 5-minute traded value approaches `FLOW_ACTIVE_VALUE` (default ₹2 Cr), so quiet symbols do not
show noisy extreme scores.

## 3. Alert rules (all thresholds editable in the dashboard → **Alert Rules**)

| Rule | Fires when | Bias |
|---|---|---|
| **Big print** | one burst ≥ ₹1 Cr **and** ≥ 10× the symbol's usual burst | BULL/BEAR by aggressor |
| **Aggressive burst (60 s)** | ≥ ₹2 Cr traded in 60 s and ≥ 70 % of it on one side | BULL/BEAR |
| **Volume spike** | last-60 s volume ≥ 3× the per-minute average of previous 15 min | by delta |
| **Bid / ask wall** | a resting level ≥ 5× the typical level, ≥ ₹3 Cr, persisting ≥ 5 s | bid wall BULL / ask wall BEAR |
| **Book imbalance** | visible book imbalance ≥ 0.65 for ≥ 15 s | BULL/BEAR |
| **Absorption** | heavy selling but price holds (bullish) / heavy buying but price stuck (bearish) | BULL/BEAR |
| **Divergence (5 min)** | price up but delta negative (bearish) / price down but delta positive (bullish) | BULL/BEAR |
| **Breakout with flow** | breaks previous 15-min high/low with delta + volume confirming | BULL/BEAR |
| **OI build-up** *(FLOW_SOURCE=FUT)* | long build-up, short build-up, short covering, long unwinding over 15 min | BULL/BEAR |

Severity (●●●) grows with how far the value exceeds the threshold. Pop-up policy (header of the alerts panel):
*high + ★ watch-list* (default), *sev ≥ 2*, or *off*. Click any alert to jump to that stock.

> The default thresholds are starting points for liquid large-caps. Mid/small caps trade far smaller value — lower the ₹ thresholds
> for them (or use ★ watch-list + pop-up policy) and tune with the live feed in front of you.

## 4. Setup (≈10 minutes)

**Requirements:** Python 3.10+, an Upstox account with an API app ([create one](https://account.upstox.com/developer/apps)), and the instruments file you already have (`NSE.json`).

1. **Unzip** this folder anywhere. Copy `NSE.json` into the `data/` folder.
2. **Register your Upstox app** with the redirect URL `http://127.0.0.1:8000/auth/callback` (must match exactly).
3. **Double-click `run.bat`** (Windows) or run `./run.sh` (macOS/Linux). The first run creates a virtual environment, installs the packages, copies `.env.example` → `.env` and starts the server; your browser opens at `http://127.0.0.1:8000`.
4. Open `.env`, fill `UPSTOX_API_KEY`, `UPSTOX_API_SECRET` (and keep the redirect URI identical), restart.
5. In the dashboard click **Connect → Login with Upstox**. (Alternative: generate a token in the Upstox developer dashboard and paste it into the *Connect* box or `UPSTOX_ACCESS_TOKEN` in `.env`.)
6. Every trading day: **Upstox tokens expire at about 03:30 AM**, so click *Login with Upstox* again each morning (before 09:15).

Check your installation at any time with: `python tools/check_setup.py`

### Try it first without the market (demo)
`python run.py --demo` — synthetic data for all symbols through the same pipeline (great for learning the screens and tuning alerts).
To test the **real Upstox code path offline** (protobuf decoding, subscription batches), run `python tools/mock_upstox_server.py`
and in a second terminal `UPSTOX_WS_URL=ws://127.0.0.1:9001 UPSTOX_ACCESS_TOKEN=dummy-token-for-local-test-0000 python run.py --live`
(on Windows PowerShell: `$env:UPSTOX_WS_URL="ws://127.0.0.1:9001"; $env:UPSTOX_ACCESS_TOKEN="dummy-token-for-local-test-0000"; python run.py --live`).
Unit tests: `python -m unittest discover -s tests -v`.

## 5. Reading the screen — a practical routine

1. **Scanner → Buyers/Sellers tab**: pick names with a high |score|, *and* real ₹ in "Net Δ 5m" (a score of +90 on ₹5 L is noise).
2. **Open the symbol**: you want *price rising with growing green bubbles and rising CVD line* (healthy trend), or *big red bubbles but price not falling* (absorption → bullish), or the reverse.
3. **Heat-map**: bright horizontal bands = large resting orders. A band that **stays** while price approaches it = real wall; one that **vanishes** as price touches it = pulled/spoof liquidity.
4. **DOM + volume-at-price**: POC (orange) and high-volume nodes act as magnets/support/resistance; use them for entries/stops.
5. **Alerts**: treat them as *"look now"* prompts, then confirm on the chart — not as automatic buy/sell signals.

## 6. Configuration (`.env`)

| Key | Meaning |
|---|---|
| `FLOW_SOURCE` | `EQ` (cash stock, default, higher volume) or `FUT` (nearest-month future — adds Open Interest and the derivatives crowd). Indices always use futures. |
| `ROLL_DAYS` | Switch to next-month future this many days before expiry (FUT source / indices). |
| `SYMBOLS` | Optional comma list to limit the universe, e.g. `RELIANCE,HDFCBANK,SBIN`. |
| `INCLUDE_INDICES` | Add the 5 index futures. |
| `FLOW_ACTIVE_VALUE` | ₹ traded in 5 min at which the flow score is fully weighted. |
| `D30_SELECTED` | Upstox Plus: 30-level depth for the stock currently open. |
| `RECORD_TRADES` | Write every inferred trade to `data/trades_YYYYMMDD.csv` for later analysis. |
| `TELEGRAM_BOT_TOKEN`, `TELEGRAM_CHAT_ID`, `TELEGRAM_MIN_SEV` | Telegram alerts (test button in *Alert Rules*). |
| `AUTOSTART` | `auto` (live if a token exists), `live`, `demo`, `none`. |
| `HOST`, `PORT` | Server address. Keep `127.0.0.1` on your laptop. Anything else requires `APP_PASSWORD` (the app refuses to start without it). |
| `APP_PASSWORD`, `SECRET_KEY` | Password gate + cookie signing for public hosting (see DEPLOY.md). |
| `CLOUD`, `DATA_DIR`, `AUTO_DOWNLOAD`, `RESTART_AT_IST` | Cloud mode: auto-download `NSE.json`, store data on a disk, restart daily. |

Feed limits (Upstox docs): full-mode subscriptions are allowed for up to ~1,500–2,000 instruments per connection, so the whole
~220-symbol universe fits comfortably in one connection. Check the Upstox docs for the current limits of your plan.

## 7. Troubleshooting

| Symptom | Fix |
|---|---|
| "NSE.json not found" | Put it in `data/NSE.json` or set `NSE_JSON`. |
| Header shows *Not connected* | Click **Connect**: login, paste token, or start DEMO. |
| "token rejected / 401" | Token expired (≈03:30 AM daily) → login again. |
| Connected but no ticks | Market closed / pre-open, or your Upstox plan has no market-data access. Try `--demo` to verify the dashboard. |
| A stock shows "waiting for ticks" | Illiquid, or the future/stock key changed after corporate action — refresh `NSE.json`. |
| Instruments out of date | Download a fresh `NSE.json` daily (F&O symbols and expiries change). |
| Port in use | `python run.py --port 8010` (update the redirect URI in the Upstox app and `.env` accordingly). |

## 8. Files

```
run.bat / run.sh        one-click installer + launcher          run.py   start server (--demo / --live / --port)
.env.example            settings template                       data/rules.json   your saved alert thresholds (auto-created)
app/instruments.py      NSE.json → F&O universe + key mapping    app/feed.py  Upstox V3 WebSocket client (protobuf)
app/engine.py           trade inference, windows, flow score     app/alerts.py  9 rules, SQLite log, Telegram
app/server.py           FastAPI + WebSocket hub, OAuth routes    app/simulator.py  demo / mock market
static/                 index.html · style.css · app.js          tools/  check_setup.py · mock_upstox_server.py
tests/                  unit tests for the engine                data/   NSE.json, alerts.db, optional trade CSVs
```

## 9. Disclaimer
Educational/decision-support software. It is not investment advice, not a guarantee of any outcome, and the inferred order flow
is an approximation of what the exchange feed shows. Test with small size, verify against your broker terminal, and respect Upstox API terms.
