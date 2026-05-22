# Steam Auto Claimer

An automated tool that scans Steam for 100% off "free-to-keep" game promotions daily, claims them using a headless browser, and sends diagnostic reports to a Discord Webhook.

## Architecture

The system consists of two main components:
1. **n8n Workflow:** Triggers daily, scrapes Steam store specials, parses App IDs using regex, and sends POST requests to the local API.
2. **FastAPI Claim Service:** A local Python service that loads active Steam session cookies, bypasses age gates, executes the claim via Playwright, and sends status reports (with screenshots) to Discord.

```mermaid
graph TD
    A[n8n Daily Trigger] --> B[Scrape Store Specials]
    B --> C[Extract App IDs]
    C -->|POST /claim| D[FastAPI Service]
    D --> E{Local Cache Check}
    E -->|Already Claimed| F[Skip & Discord Notification]
    E -->|New Game| G[Playwright Browser]
    G --> H[Inject Age-Gate Cookies]
    G --> I[Claim Game]
    G --> J[Capture Screenshot]
    J --> K[Discord Webhook Report]
```

## Features

* **Automated Steam Claiming:** Fully headless automated browser interactions via Playwright.
* **Universal Twitch Drops Watcher:** Headless watcher that automatically handles stream muting (`--mute-audio`) and locks quality to `160p` to save 95%+ of network bandwidth.
* **All Campaigns Automatic Cycle:** In automatic campaign discovery mode (`--all-campaigns`), the watcher dynamically scrapes active campaign games on Twitch, discovers live drop-enabled streamers via Twitch GQL, and watches them sequentially.
* **Steam & Twitch Guard (2FA) Session Bypass:** Guided authentication scripts (`login.py` and `twitch_login.py`) securely export persistent cookie states to keep operations headless.
* **Age-Gate Bypass:** Automatically injects birthtime and maturity preference cookies.
* **Local Cache & Discord Reports:** Caches claimed Steam App IDs and claims history, and sends rich Discord Webhook embed reports with actual browser screenshot attachments for proof.

## Project Structure

```
├── .env                 # Server port, host, and Discord Webhook URL
├── app.py               # FastAPI server hosting Steam claiming and Twitch watcher controllers
├── login.py             # CLI utility for guided Steam authentication capture
├── twitch_login.py      # CLI utility for guided Twitch authentication capture
├── twitch_watcher.py    # Headless watcher service (handles 160p, GQL discovery, inventory checks)
├── claimed_games.json   # Local database caching claimed Steam game IDs
├── steam_auth.json      # Persistent Steam browser cookies (git-ignored)
├── twitch_auth.json     # Persistent Twitch browser cookies (git-ignored)
├── n8n_workflow.json    # Importable n8n workflow configuration schema
└── requirements.txt     # Python dependencies
```

## Setup & Installation

### 1. Install Dependencies

Ensure you have Python 3.10+ installed.

```bash
pip install -r requirements.txt
playwright install chromium
```

### 2. Configure Environment

Create a `.env` file in the root directory:

```env
DISCORD_WEBHOOK_URL=your_discord_webhook_url
PORT=8000
HOST=0.0.0.0
```

*Note: Binding to `0.0.0.0` allows the service to receive requests from Docker containers, virtual machines, or local network devices.*

### 3. Authenticate Accounts

Automated login is blocked by Steam Guard and Twitch MFA/CAPTCHAs. Run the guided login helpers once to capture active session files:

#### Steam Authentication
```bash
python login.py
```
1. A headed browser will navigate to Steam's login screen. Log in manually.
2. Complete Steam Guard 2FA, return to the console, and press **[ENTER]**.
3. Cookie session will save to `steam_auth.json`.

#### Twitch Authentication
```bash
python twitch_login.py
```
1. A headed browser will navigate to Twitch's login screen. Log in manually.
2. Complete 2FA / Email code challenges, return to the console, and press **[ENTER]**.
3. Cookie session will save to `twitch_auth.json`.

### 4. Running the Twitch Drops Watcher

You can run the watcher script directly from your terminal or CLI:

* **Watch All Active Campaigns sequentially (Recommended - Self-Driving):**
  ```bash
  python twitch_watcher.py --all-campaigns
  ```
* **Watch a specific game category:**
  ```bash
  python twitch_watcher.py --game minecraft
  ```
* **Watch a specific streamer channel directly:**
  ```bash
  python twitch_watcher.py --channel streamer_username
  ```

### 5. Start the API Server

Start the local background claim/watch daemon:

```bash
python app.py
```

The FastAPI web portal exposes the following endpoints:
* `POST /claim` - Executes a Steam free-to-keep game claim.
* `POST /watch/twitch` - Starts a background Twitch watcher subprocess (accepts JSON with `all_campaigns`, `game_name`, or `channel`).
* `POST /watch/twitch/stop` - Terminates the active Twitch watcher background subprocess (using taskkill to properly clean up Playwright and browser processes).
* `GET /health` - Monitors API status and displays state for Steam auth, Twitch auth, and background watcher processes.

To run this server continuously on Windows, you can use a process manager like PM2:

```bash
npm install -g pm2
pm2 start app.py --name "auto-claimer" --interpreter python
pm2 save
```

### 6. Import n8n Workflow

1. Open your n8n dashboard and click **Import from File**.
2. Select the `n8n_workflow.json` file in this repository.
3. Configure the **Trigger Python Claim API** node URL:
   * **Local / Same Host:** `http://127.0.0.1:8000/claim`
   * **n8n in Docker (same machine):** `http://host.docker.internal:8000/claim`
   * **Separate server:** `http://<your_local_ip>:8000/claim`
4. Set the workflow to **Active**.

---

## Standalone App Bundling (For Distribution)

If you want to package this tool as a downloadable app that others can run with a single click:

### 1. Dynamic Playwright Bootstrap
To ensure end-users do not have to install browser binaries manually, you can add this function to `app.py` and `login.py` to check and install Chromium on first launch:

```python
import subprocess
import sys

def bootstrap_playwright():
    try:
        from playwright.sync_api import sync_playwright
        with sync_playwright() as p:
            p.chromium.launch(headless=True)
    except Exception:
        print("Playwright browser binaries missing. Downloading Chromium...")
        subprocess.run([sys.executable, "-m", "playwright", "install", "chromium"])
```

### 2. Compile to Executables
Install PyInstaller and compile the scripts:

```bash
pip install pyinstaller
pyinstaller --onefile --name="SteamAuthenticator" --console login.py
pyinstaller --onefile --name="SteamClaimService" --console app.py
```

The compiled binaries will be located in the `dist/` directory.

### 3. Exposing the API Behind Tunnels
If your central server needs to trigger local instances of `SteamClaimService.exe` without port-forwarding, users can expose the local port using a free Cloudflare Tunnel:

```bash
cloudflared tunnel --url http://localhost:8000
```

#### The WebSocket Alternative
Alternatively, instead of hosting a web server (FastAPI), the client script can connect *outward* to your central server using WebSockets. Because it is an outbound connection, it bypasses home firewalls and NAT routers without any tunnel setup:

```python
import asyncio
import websockets

async def listen_for_claims():
    async with websockets.connect("wss://your-server.com/ws/claims") as ws:
        while True:
            message = await ws.recv()
            # Parse message, trigger Playwright claiming, and send back status
```

---

## Troubleshooting

* **Address Already In Use (Error 10048):**
  If port 8000 is occupied, you can kill the active listener in Windows PowerShell:
  ```powershell
  Stop-Process -Id (Get-NetTCPConnection -LocalPort 8000).OwningProcess -Force
  ```
* **Expired Sessions:**
  If the session expires or claims fail, delete `steam_auth.json` and run `python login.py` again.
