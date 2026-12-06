# ☁️ Deploying Order-Flow Desk to the cloud (GitHub → Render)

Result: your dashboard at `https://<your-service>.onrender.com`, protected by a password, streaming Upstox data 24×7 on a
server — so alerts (and Telegram messages) keep working with your laptop switched off.

> **Important — what a cloud server changes**
> * The app holds your Upstox access token and can see your market data → it is **password-protected** and **refuses to start
>   on a public host without `APP_PASSWORD`**. Use a long password. Keep the GitHub repo **private**.
> * Upstox tokens expire around 03:30 AM every day and need your 2-factor login. You still open the dashboard once each
>   morning and click **Connect → Login with Upstox**. (Nothing here bypasses Upstox's login — and it shouldn't.)
> * The server restarts itself once a day (03:45 IST) so it picks up the new instruments file (expiries / new contracts).

---

## 1. Put the code on GitHub (private repo)

1. Create a free account at <https://github.com> → **New repository** → name `orderflow-desk` → **Private** → *Create*.
2. Unzip `orderflow-suite.zip`. **Do not put `NSE.json` or `.env` in the repo** (the `.gitignore` already blocks them; the cloud downloads `NSE.json` by itself).
3. Push the folder — either way works:

   **A) With Git (recommended)** – open a terminal in the unzipped folder:
   ```bash
   git init
   git add .
   git status                      # check: .env, token.json, data/NSE.json must NOT be listed
   git commit -m "Order-flow desk"
   git branch -M main
   git remote add origin https://github.com/<your-username>/orderflow-desk.git
   git push -u origin main
   ```
   **B) Without Git** – on the empty repo page click **uploading an existing file** and drag the folder's contents in
   (include the hidden `.github` and `.gitignore` if your file manager shows them; they are optional).

GitHub Actions (`.github/workflows/tests.yml`) will now run the unit tests on every push — a green tick means the code is healthy.

## 2. Create the service on Render

1. Sign up at <https://render.com> and connect your GitHub account.
2. **New → Blueprint** → choose the `orderflow-desk` repo. Render reads `render.yaml` and shows the service.
3. Fill the three prompted secrets:
   | Variable | Value |
   |---|---|
   | `APP_PASSWORD` | the password you will use to open the dashboard (long & unique) |
   | `UPSTOX_API_KEY` | from your Upstox app |
   | `UPSTOX_API_SECRET` | from your Upstox app |
   (Optional: `TELEGRAM_BOT_TOKEN`, `TELEGRAM_CHAT_ID`.)
4. Click **Apply**. The first build takes a few minutes. When the service shows **Live**, note its URL, e.g. `https://orderflow-desk.onrender.com`.

*Manual alternative (no Blueprint):* New → Web Service → repo → Runtime **Python 3** → Build `pip install -r requirements.txt` →
Start `python run.py --no-browser` → Health check path `/healthz` → add the environment variables from `render.yaml`
(`CLOUD=1`, `PYTHON_VERSION=3.12.8`, `APP_PASSWORD`, `UPSTOX_API_KEY`, `UPSTOX_API_SECRET`; and `DATA_DIR=/var/data` if you attach a disk at `/var/data`).

## 3. Tell Upstox about the new redirect URL

In your Upstox app (<https://account.upstox.com/developer/apps>) set the **Redirect URL** to
`https://<your-service>.onrender.com/auth/callback`
(if your app allows several URLs keep the local one too; otherwise replace it). The server builds this URL automatically
from Render's `RENDER_EXTERNAL_URL`; with a custom domain set `UPSTOX_REDIRECT_URI` yourself.

## 4. Daily routine

1. Before 09:15 open `https://<your-service>.onrender.com` → enter the password.
2. **Connect → Login with Upstox** → complete Upstox login/2FA → you return to the dashboard, status turns **LIVE · Upstox**.
3. Leave it running. Alerts keep firing (and go to Telegram if configured) even when no browser is open.

## 5. Plans, cost and the free tier

| | Paid instance (Starter) – **recommended** | Free instance |
|---|---|---|
| Stays awake | ✅ always on | ❌ spins down after 15 min without inbound traffic |
| Disk (token, alert history, rules survive restarts) | ✅ with the 1 GB disk in `render.yaml` | ❌ ephemeral filesystem – lost on every restart |
| Background alerts when your browser is closed | ✅ | ❌ (service is asleep) |

Render's own docs: free web services spin down after 15 minutes without inbound traffic (HTTP requests *or* WebSocket messages
from a connected browser) and lose local files on restart/spin-down; persistent disks are paid-only. The dashboard sends a
heartbeat every 25 s while a tab is open, so a free instance stays awake **only while you keep the dashboard open**.

*To try the free tier:* edit `render.yaml` → `plan: free`, delete the `disk:` block and the `DATA_DIR` line, redeploy. Expect
to log in to Upstox again after every restart. Check Render's current pricing and instance sizes before choosing — the app needs
roughly 300 MB of RAM with all ~220 symbols (cloud default keeps 20 minutes of history; change `HISTORY_MINUTES` to trade memory
for history length).

## 6. Security checklist

* Repo **private**; never commit `.env`, tokens or keys (secrets live only in Render's *Environment* tab).
* Strong `APP_PASSWORD`. Login attempts are limited (8 wrong tries → 10-minute lock per IP) and the session cookie is HTTP-only, signed and `Secure` on HTTPS.
* HTTPS is provided automatically by Render. WebSocket connections are accepted only with a valid session cookie and a matching origin.
* If you ever leak your Upstox API secret, regenerate it in the Upstox developer console and update Render's environment.
* This is a single-user tool: one password, one Upstox token.

## 7. Updating & logs

* Change code → `git push` → Render redeploys automatically (`autoDeploy: true`).
* Logs: Render dashboard → your service → **Logs**. Useful lines: `[universe] 223 symbols`, `Connected to Upstox feed`.

## 8. Troubleshooting

| Problem | Fix |
|---|---|
| Deploy fails: `REFUSING TO START … APP_PASSWORD is empty` | Add `APP_PASSWORD` in Render → Environment. |
| Build fails on Python version | Change `PYTHON_VERSION` in `render.yaml`/Environment to a version Render offers (3.11 or 3.12). |
| `Could not download instruments` | Upstox's file URL may have changed → set `INSTRUMENTS_URL`, or commit a copy and set `NSE_JSON` (note the 43 MB size). |
| Upstox login says *redirect URI mismatch* | The Redirect URL in the Upstox app must equal `https://<service>.onrender.com/auth/callback` exactly (https, no trailing slash). |
| Dashboard loads but "Not connected" | Click **Connect → Login with Upstox** (token expired overnight). |
| Browser keeps sending you to /login | Cookies blocked, or `SECRET_KEY` changed after you signed in – sign in again. |
| Restarts every night | Intended: daily restart at 03:45 IST (`RESTART_AT_IST`; set empty to disable). |
| Out-of-memory restarts | Lower `HISTORY_MINUTES`, set `SYMBOLS=` to a shorter list, or choose a larger instance. |

## 9. Other hosts

The included `Dockerfile` runs the same app on any container host (Fly.io, Railway, a VPS, Google Cloud Run…).
Set the same environment variables (`CLOUD=1`, `APP_PASSWORD`, `UPSTOX_API_KEY`, `UPSTOX_API_SECRET`, `DATA_DIR`),
mount a volume at `/data` to keep your token/history, expose the port, and set the Upstox redirect URL to
`https://<your-domain>/auth/callback` (set `UPSTOX_REDIRECT_URI` explicitly outside Render). Always run behind HTTPS.
