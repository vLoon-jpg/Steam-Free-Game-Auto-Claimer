import os
import sys
import subprocess
import signal
import json
from datetime import datetime
from fastapi import FastAPI, HTTPException, BackgroundTasks
from fastapi.responses import HTMLResponse
from pydantic import BaseModel
from playwright.sync_api import sync_playwright
import httpx
from dotenv import load_dotenv

# Load environment variables
load_dotenv()

DISCORD_WEBHOOK_URL = os.getenv("DISCORD_WEBHOOK_URL")
PORT = int(os.getenv("PORT", 8000))
HOST = os.getenv("HOST", "127.0.0.1")

DB_FILE = "claimed_games.json"
AUTH_FILE = "steam_auth.json"

app = FastAPI(title="Steam Auto Claimer API")

# Global dictionary process pool for background Twitch watcher processes, keyed by normalized game name
active_twitch_processes = {}
# Global dictionary storing metadata about active watchers
active_twitch_info = {}

class ClaimRequest(BaseModel):
    app_id: str
    game_name: str | None = None

class TwitchWatchRequest(BaseModel):
    game_name: str | None = None
    channel: str | None = None
    all_campaigns: bool | None = False
    stop_on_complete: bool | None = True

def get_claimed_games() -> dict:
    """Load claimed games list from database."""
    if not os.path.exists(DB_FILE):
        return {"claimed_app_ids": {}}
    try:
        with open(DB_FILE, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {"claimed_app_ids": {}}

def save_claimed_game(app_id: str, game_name: str):
    """Save a claimed game in the local database."""
    db = get_claimed_games()
    db["claimed_app_ids"][app_id] = {
        "name": game_name or "Unknown Game",
        "claimed_at": datetime.now().isoformat()
    }
    try:
        with open(DB_FILE, "w", encoding="utf-8") as f:
            json.dump(db, f, indent=2, ensure_ascii=False)
    except Exception as e:
        print(f"Error saving to database: {e}")

def send_discord_report(status: str, app_id: str, game_name: str, details: str, screenshot_path: str = None):
    """Send a premium embedded notification to Discord, including screenshots if available."""
    if not DISCORD_WEBHOOK_URL:
        print("Discord Webhook URL not set. Skipping notification.")
        return

    # Color codes: Green (Success) = 3066993, Red (Failed) = 15158332, Blue (Already Claimed) = 3447003
    color = 3066993 if status == "SUCCESS" else (15158332 if status == "FAILED" else 3447003)
    public_url = os.getenv("PUBLIC_URL", "http://127.0.0.1:8000").rstrip("/")
    controls_text = (
        f"\n\n---\n"
        f"🛠️ **Admin Controls:**\n"
        f"[🔄 Restart Server]({public_url}/control/restart) | "
        f"[🛑 Stop Watcher]({public_url}/control/stop) | "
        f"[🧹 Reset DB]({public_url}/control/reset) | "
        f"[📸 Live View]({public_url}/control/screenshot)"
    )
    
    embed = {
        "title": f"Steam Auto Claimer - {status}",
        "description": details + controls_text,
        "color": color,
        "fields": [
            {"name": "Game Name", "value": game_name or "Unknown Game", "inline": True},
            {"name": "App ID", "value": app_id, "inline": True},
            {"name": "Store Page", "value": f"[Steam Store Link](https://store.steampowered.com/app/{app_id}/)", "inline": True}
        ],
        "footer": {
            "text": f"Steam Auto Claimer • {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}"
        }
    }

    payload = {"embeds": [embed]}

    try:
        if screenshot_path and os.path.exists(screenshot_path):
            # Tell Discord to link the image to the attachment
            embed["image"] = {"url": "attachment://screenshot.png"}
            
            with open(screenshot_path, "rb") as f:
                files = {
                    "file": ("screenshot.png", f.read(), "image/png")
                }
            # Discord expects JSON payload in 'payload_json' field when files are present
            data = {
                "payload_json": json.dumps(payload)
            }
            res = httpx.post(DISCORD_WEBHOOK_URL, data=data, files=files, timeout=30.0)
        else:
            res = httpx.post(DISCORD_WEBHOOK_URL, json=payload, timeout=30.0)
            
        print(f"Discord Webhook status: {res.status_code}")
    except Exception as e:
        print(f"Failed to send Discord webhook: {e}")

def run_claim_playwright(app_id: str, game_name: str | None) -> dict:
    """Execute the headless browser logic using Playwright and session persistence."""
    screenshot_path = f"screenshot_{app_id}.png"
    
    # Cleanup any previous screenshot
    if os.path.exists(screenshot_path):
        try:
            os.remove(screenshot_path)
        except Exception:
            pass

    if not os.path.exists(AUTH_FILE):
        error_msg = f"Authentication session '{AUTH_FILE}' not found! Please run 'python login.py' to authenticate first."
        send_discord_report("FAILED", app_id, game_name or "Unknown Game", error_msg)
        return {"status": "FAILED", "message": error_msg}

    with sync_playwright() as p:
        try:
            # Launch Chrome headlessly
            browser = p.chromium.launch(headless=True)
            context = browser.new_context(
                storage_state=AUTH_FILE,
                user_agent="Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
            )
            
            # Inject cookies to programmatically bypass any Steam age-verification walls
            context.add_cookies([
                {"name": "birthtime", "value": "-2211667760", "domain": "store.steampowered.com", "path": "/"},
                {"name": "lastagecheckage", "value": "1-0-1900", "domain": "store.steampowered.com", "path": "/"},
                {"name": "wants_mature_content", "value": "1", "domain": "store.steampowered.com", "path": "/"}
            ])

            page = context.new_page()
            
            # Navigate to the Steam product page
            store_url = f"https://store.steampowered.com/app/{app_id}/"
            print(f"Navigating to {store_url}...")
            page.goto(store_url, timeout=45000, wait_until="domcontentloaded")
            
            # Allow dynamic page components to load
            page.wait_for_timeout(3000)

            # Check if our session was accepted or if we were redirected to the landing page/login
            current_url = page.url
            if "login" in current_url or current_url.strip("/") == "https://store.steampowered.com":
                raise Exception("Steam session appears to be invalid or expired. Please run 'python login.py' again.")

            # Attempt to extract game title dynamically if not provided
            if not game_name:
                try:
                    title_element = page.locator("#appHubAppName")
                    if title_element.count() > 0:
                        game_name = title_element.inner_text().strip()
                except Exception:
                    pass
            
            game_title = game_name or f"App ID {app_id}"

            # 1. Check if the game is already in the user's library
            # We look for Steam's specific ownership banner selectors (.already_in_library, .already_owned, #owned_app_banner)
            # to avoid false positives from curator/friend recommendation blocks on the rest of the page.
            is_owned = False
            if page.locator(".already_in_library, .already_owned, #owned_app_banner").count() > 0:
                is_owned = True

            if is_owned:
                print(f"'{game_title}' is already owned.")
                save_claimed_game(app_id, game_title)
                send_discord_report(
                    "ALREADY CLAIMED", 
                    app_id, 
                    game_title, 
                    f"Game **{game_title}** is already in your library. Skipping claim process."
                )
                browser.close()
                return {"status": "ALREADY_CLAIMED", "message": "Already owned."}

            # 2. Look for the claiming buttons
            # We attempt to find typical green Steam claiming actions (Add to Library, Add to Account, Play Game)
            claim_button = None
            patterns = ["Add to Library", "Add to Account", "Play Game", "Install Game"]
            
            for pattern in patterns:
                # Playwright's get_by_role handles standard accessibility tags
                btn = page.get_by_role("button", name=pattern, exact=False)
                if btn.count() > 0:
                    claim_button = btn.first
                    print(f"Found button matching '{pattern}' via Role.")
                    break
            
            if not claim_button:
                # Try generic text locators in case they are div/a tags behaving as buttons
                for pattern in patterns:
                    btn = page.locator(f"text={pattern}").first
                    if btn.count() > 0:
                        claim_button = btn
                        print(f"Found element matching '{pattern}' via Text.")
                        break

            if not claim_button:
                # Capture screenshot for debugging
                page.screenshot(path=screenshot_path)
                raise Exception("Could not find an 'Add to Account', 'Add to Library', or 'Play Game' button on the page.")

            # Take a pre-claim screenshot
            print("Claim button found! Triggering click...")
            claim_button.scroll_into_view_if_needed()
            claim_button.click()
            
            # Wait for claiming action to process
            page.wait_for_timeout(5000)
            
            # Take screenshot of final page state (success / library indicator)
            page.screenshot(path=screenshot_path)
            
            # Recheck page source or URL for indicators of success
            post_html = page.content().lower()
            success_keywords = ["success", "in library", "already in your library", "already in your steam library", "play game"]
            
            # If we clicked "Play Game" or "Add to Account", let's assume success if no error is thrown
            # and the page does not explicitly show a error/cart page.
            is_success = any(keyword in post_html for keyword in success_keywords) or "cart" not in page.url

            if is_success:
                print(f"Successfully claimed '{game_title}'!")
                save_claimed_game(app_id, game_title)
                send_discord_report(
                    "SUCCESS", 
                    app_id, 
                    game_title, 
                    f"Successfully claimed **{game_title}**! The game has been added to your Steam account.",
                    screenshot_path=screenshot_path
                )
                status_res = {"status": "SUCCESS", "message": f"Successfully claimed {game_title}."}
            else:
                raise Exception("Click completed, but the page does not indicate a successful claim. Check screenshot.")

            browser.close()
            return status_res

        except Exception as e:
            error_details = str(e)
            print(f"Error during claim: {error_details}")
            
            # Capture error screenshot if browser is still active
            try:
                page.screenshot(path=screenshot_path)
            except Exception:
                pass
            
            # Ensure browser closes
            try:
                browser.close()
            except Exception:
                pass

            # Notify Discord of the failure
            game_title = game_name or f"App ID {app_id}"
            send_discord_report(
                "FAILED",
                app_id,
                game_title,
                f"**Claiming process failed!**\n\n**Error:**\n`{error_details}`",
                screenshot_path=screenshot_path if os.path.exists(screenshot_path) else None
            )
            return {"status": "FAILED", "message": error_details}

@app.post("/claim")
def claim_game(req: ClaimRequest):
    """Endpoint called by n8n to claim a specific free Steam game."""
    db = get_claimed_games()
    
    # 1. Quick check in local database first
    if req.app_id in db.get("claimed_app_ids", {}):
        game_title = db["claimed_app_ids"][req.app_id]["name"]
        print(f"Skipping App ID {req.app_id} (already listed in claimed_games.json)")
        return {
            "status": "ALREADY_CLAIMED", 
            "message": f"'{game_title}' is already claimed in the local database."
        }

    # 2. Run Playwright claiming engine (synchronously for this request to return the exact final state)
    res = run_claim_playwright(req.app_id, req.game_name)
    
    if res["status"] == "FAILED":
        raise HTTPException(status_code=500, detail=res["message"])
        
    return res

def scrape_twitch_campaigns() -> list:
    """
    Launch a fresh isolated browser, load the Twitch drops campaigns page using
    the saved session, scrape all active campaign cards, and return structured data.
    """
    TWITCH_AUTH_FILE = "twitch_auth.json"
    if not os.path.exists(TWITCH_AUTH_FILE):
        raise FileNotFoundError("Twitch session file 'twitch_auth.json' not found.")

    campaigns = []

    with sync_playwright() as p:
        # Multi-tier browser launch: Chrome → Edge → Bundled Chromium
        browser = None
        for channel, label in [("chrome", "Google Chrome"), ("msedge", "Microsoft Edge"), (None, "Bundled Chromium")]:
            try:
                kwargs = dict(headless=True, args=["--mute-audio", "--disable-blink-features=AutomationControlled"])
                if channel:
                    kwargs["channel"] = channel
                browser = p.chromium.launch(**kwargs)
                print(f"[Campaign Scout] Launched {label}.")
                break
            except Exception as e:
                print(f"[Campaign Scout] {label} failed: {e}")

        if browser is None:
            raise RuntimeError("All browser launch tiers failed.")

        context = browser.new_context(
            storage_state=TWITCH_AUTH_FILE,
            viewport={"width": 1280, "height": 900},
            user_agent="Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
        )
        context.add_init_script("Object.defineProperty(navigator, 'webdriver', {get: () => undefined})")
        page = context.new_page()

        try:
            print("[Campaign Scout] Navigating to https://www.twitch.tv/drops/campaigns ...")
            page.goto("https://www.twitch.tv/drops/campaigns", wait_until="domcontentloaded", timeout=45000)
            # Wait longer so JS countdown timers have time to render
            page.wait_for_timeout(10000)

            # Dismiss login modal if it appears
            try:
                page.keyboard.press("Escape")
                page.wait_for_timeout(1500)
            except Exception:
                pass

            import re

            # --- Strategy: dump full page text once and extract ALL date mentions globally ---
            # Twitch renders end dates as dynamic JS countdowns in various formats:
            #   "Ends Jun 3, 2026", "Ends in 3 days", "Ends in 5 hours", "Ends today"
            full_page_text = page.inner_text("body")

            def parse_end_date(text_block: str):
                """
                Two-pass end-date extractor.
                Pass 1: tight regex for well-formed text (e.g. 'Ends in 3 days').
                Pass 2: loose normalizer that collapses whitespace and badge labels
                        like 'Live' so bare numbers such as 'ends\nLive\n3' resolve
                        to 'Ends in 3 days'.
                """
                # --- Pass 1: tight match on well-formed text ---
                tight = re.compile(
                    r"Ends?(?:\s+in)?\s+"
                    r"((?:\d+\s+(?:days?|hours?|minutes?)|today|tomorrow|[A-Z][a-z]+\s+\d{1,2}(?:,\s*\d{4})?))",
                    re.IGNORECASE
                )
                m = tight.search(text_block)
                if m:
                    raw = m.group(0).strip()
                    relative = m.group(1).lower()
                    days_remaining = None
                    if "today" in relative:
                        days_remaining = 0
                    elif "tomorrow" in relative:
                        days_remaining = 1
                    elif re.match(r"\d+\s+hours?", relative):
                        days_remaining = 0
                    elif re.match(r"\d+\s+minutes?", relative):
                        days_remaining = 0
                    elif re.match(r"\d+\s+days?", relative):
                        days_remaining = int(re.search(r"(\d+)", relative).group(1))
                    else:
                        try:
                            parsed = datetime.strptime(
                                re.sub(r"(?i)Ends?(?:\s+in)?\s+", "", raw).strip(),
                                "%b %d, %Y"
                            )
                            days_remaining = max(0, (parsed - datetime.now()).days)
                        except Exception:
                            pass
                    return raw, days_remaining

                # --- Pass 2: loose normalizer for fragmented DOM text ---
                # Collapse all whitespace to single spaces so "ends\nLive\n3" → "ends Live 3"
                normalized = re.sub(r"\s+", " ", text_block).strip()
                ends_match = re.search(r"Ends?", normalized, re.IGNORECASE)
                if not ends_match:
                    return "Unknown", None
                after_ends = normalized[ends_match.end():][:120]

                if re.search(r"\btoday\b", after_ends, re.IGNORECASE):
                    return "Ends today", 0
                if re.search(r"\btomorrow\b", after_ends, re.IGNORECASE):
                    return "Ends tomorrow", 1
                unit_m = re.search(r"(\d+)\s*(days?|hours?|minutes?)", after_ends, re.IGNORECASE)
                if unit_m:
                    n, unit = int(unit_m.group(1)), unit_m.group(2).lower()
                    return f"Ends in {n} {unit}", n if "day" in unit else 0
                abs_m = re.search(r"([A-Z][a-z]+\s+\d{1,2},?\s*\d{4})", after_ends)
                if abs_m:
                    try:
                        parsed = datetime.strptime(abs_m.group(1).strip(), "%b %d, %Y")
                        days = max(0, (parsed - datetime.now()).days)
                        return f"Ends {abs_m.group(1).strip()}", days
                    except Exception:
                        pass
                # Bare number — Twitch renders "ends\nLive\n3" where 3 = days
                bare_m = re.search(r"\b(\d+)\b", after_ends)
                if bare_m:
                    days = int(bare_m.group(1))
                    return f"Ends in {days} day{'s' if days != 1 else ''}", days

                return "Unknown", None

            # Find all campaign links pointing to game category pages
            links = page.locator("a").all()
            seen_slugs = set()

            for link in links:
                try:
                    href = link.get_attribute("href") or ""
                    if "/directory/category/" not in href:
                        continue
                    slug = href.split("/directory/category/")[-1].split("?")[0].strip("/")
                    if not slug or slug in seen_slugs:
                        continue
                    seen_slugs.add(slug)

                    # Game name from link text
                    game_name = link.inner_text().strip().split("\n")[0].strip()
                    if not game_name:
                        continue

                    # --- Per-card end date: walk up to enclosing section/article/div ---
                    end_date_text = "Unknown"
                    days_remaining = None
                    try:
                        # Try progressively broader ancestor divs until we find a date
                        for depth in [3, 4, 5, 6]:
                            card = link.locator(f"xpath=./ancestor::div[{depth}]").first
                            if card.count() == 0:
                                continue
                            card_text = card.inner_text()
                            if re.search(r"Ends?", card_text, re.IGNORECASE):
                                end_date_text, days_remaining = parse_end_date(card_text)
                                if end_date_text != "Unknown":
                                    break
                    except Exception:
                        pass

                    # Fallback: search the full page text near the game name
                    if end_date_text == "Unknown":
                        try:
                            # Find the game name in full page text, then look for next "Ends" in the next 300 chars
                            idx = full_page_text.lower().find(game_name.lower())
                            if idx != -1:
                                nearby = full_page_text[idx:idx + 300]
                                end_date_text, days_remaining = parse_end_date(nearby)
                        except Exception:
                            pass

                    campaigns.append({
                        "game_name": game_name,
                        "slug": slug,
                        "end_date": end_date_text,
                        "days_remaining": days_remaining,
                        "twitch_url": f"https://www.twitch.tv/directory/category/{slug}?tl=c2542d6d-cd14-4667-8b24-136c301cf268"
                    })

                except Exception:
                    pass

        finally:
            browser.close()
            print(f"[Campaign Scout] Scraped {len(campaigns)} campaigns.")

    return campaigns


def is_twitch_campaign_completed_today(game_name: str) -> bool:
    """Check if the given game campaign is marked completed in claimed_twitch_drops.json for today."""
    db_file = "claimed_twitch_drops.json"
    if not os.path.exists(db_file):
        return False
    try:
        with open(db_file, "r", encoding="utf-8") as f:
            data = json.load(f)
            
        if game_name in data:
            entry = data[game_name]
            completed_date = entry.get("completed_date")
            today_str = datetime.now().strftime("%Y-%m-%d")
            # If completed today, it is completed today!
            if completed_date == today_str:
                return True
    except Exception as e:
        print(f"Error checking campaign completion: {e}")
    return False

def cleanup_finished_watchers():
    """Poll all active processes and remove terminated ones from the tracker."""
    global active_twitch_processes, active_twitch_info
    finished_keys = []
    for key, proc in list(active_twitch_processes.items()):
        if proc.poll() is not None:
            finished_keys.append(key)
            
    for key in finished_keys:
        active_twitch_processes.pop(key, None)
        active_twitch_info.pop(key, None)

@app.get("/watch/twitch/campaigns")
def get_twitch_campaigns():
    """
    Scrape the Twitch drops campaigns page and return a structured list of all
    active campaigns with game name, slug, end date, and days remaining.
    """
    if not os.path.exists("twitch_auth.json"):
        raise HTTPException(
            status_code=400,
            detail="Twitch session file 'twitch_auth.json' not found. Run 'python twitch_login.py' first."
        )
    try:
        campaigns = scrape_twitch_campaigns()
        
        # Annotate campaigns with completed status based on claimed_twitch_drops.json
        for c in campaigns:
            c["completed"] = is_twitch_campaign_completed_today(c["game_name"])
            
        return {
            "status": "OK",
            "count": len(campaigns),
            "scanned_at": datetime.now().isoformat(),
            "campaigns": campaigns
        }
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Campaign scrape failed: {str(e)}")

@app.post("/watch/twitch")
def watch_twitch(req: TwitchWatchRequest):
    global active_twitch_processes, active_twitch_info
    
    # Prune any dead processes
    cleanup_finished_watchers()
    
    # Determine the unique key for this watcher
    if req.all_campaigns:
        key = "all_campaigns"
    elif req.channel:
        key = f"channel_{req.channel.strip().lower()}"
    elif req.game_name:
        key = f"game_{req.game_name.strip().lower()}"
    else:
        raise HTTPException(
            status_code=400,
            detail="You must specify either 'game_name', 'channel', or set 'all_campaigns' to true."
        )
        
    # Check if this specific worker is already active
    if key in active_twitch_processes:
        proc = active_twitch_processes[key]
        if proc.poll() is None:
            return {
                "status": "RUNNING",
                "message": f"A Twitch watcher for '{key}' is already active.",
                "watching": active_twitch_info.get(key, {})
            }
            
    # If starting a game, check if already completed today
    if req.game_name and is_twitch_campaign_completed_today(req.game_name):
        return {
            "status": "SKIPPED",
            "message": f"Campaign for '{req.game_name}' was already completed today.",
            "game_name": req.game_name
        }
        
    # Verify auth file exists
    if not os.path.exists("twitch_auth.json"):
        raise HTTPException(
            status_code=400,
            detail="Twitch session file 'twitch_auth.json' not found. Please run 'python twitch_login.py' to authenticate first."
        )
        
    # Build command
    cmd = [sys.executable, "-u", "twitch_watcher.py"]
    info = {}
    
    if req.all_campaigns:
        cmd.append("--all-campaigns")
        info = {"mode": "all_campaigns"}
    elif req.channel:
        cmd.extend(["--channel", req.channel])
        info = {"mode": "channel", "channel": req.channel}
    elif req.game_name:
        cmd.extend(["--game", req.game_name])
        info = {"mode": "game", "game": req.game_name}
        if req.stop_on_complete:
            cmd.append("--stop-on-complete")
            info["stop_on_complete"] = True
            
    try:
        # Launch background process redirecting output to a distinct log file
        log_name = f"twitch_watcher_{key}.log"
        log_file = open(log_name, "a", encoding="utf-8")
        process = subprocess.Popen(
            cmd,
            stdout=log_file,
            stderr=log_file,
            creationflags=subprocess.CREATE_NEW_PROCESS_GROUP if os.name == 'nt' else 0
        )
        log_file.close()
        
        active_twitch_processes[key] = process
        info["pid"] = process.pid
        info["started_at"] = datetime.now().isoformat()
        info["log_file"] = log_name
        active_twitch_info[key] = info
        
        return {
            "status": "STARTED",
            "message": f"Twitch watcher process for '{key}' successfully started.",
            "watching": info
        }
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Failed to start Twitch watcher process: {str(e)}")

@app.post("/watch/twitch/stop")
def stop_twitch(game_name: str | None = None):
    global active_twitch_processes, active_twitch_info
    
    # Prune any finished ones first
    cleanup_finished_watchers()
    
    if game_name:
        key = f"game_{game_name.strip().lower()}"
        if key not in active_twitch_processes:
            # Try a direct match in case it was a channel or exact key
            key = game_name
            
        if key not in active_twitch_processes:
            return {"status": "NOT_RUNNING", "message": f"No active watcher found for '{game_name}'."}
            
        proc = active_twitch_processes[key]
        try:
            if os.name == 'nt':
                subprocess.run(["taskkill", "/F", "/T", "/PID", str(proc.pid)], capture_output=True)
            else:
                os.killpg(os.getpgid(proc.pid), signal.SIGTERM)
        except Exception:
            pass
            
        active_twitch_processes.pop(key, None)
        active_twitch_info.pop(key, None)
        return {"status": "STOPPED", "message": f"Twitch watcher for '{key}' successfully stopped."}
        
    # Stop all processes in pool
    if not active_twitch_processes:
        return {"status": "STOPPED", "message": "No active Twitch watcher processes are running."}
        
    stopped_keys = []
    for k, proc in list(active_twitch_processes.items()):
        try:
            if os.name == 'nt':
                subprocess.run(["taskkill", "/F", "/T", "/PID", str(proc.pid)], capture_output=True)
            else:
                os.killpg(os.getpgid(proc.pid), signal.SIGTERM)
            stopped_keys.append(k)
        except Exception:
            pass
            
    for k in stopped_keys:
        active_twitch_processes.pop(k, None)
        active_twitch_info.pop(k, None)
        
    return {"status": "STOPPED", "message": f"All ({len(stopped_keys)}) Twitch watcher processes successfully stopped."}

@app.get("/health")
def health_check():
    """Health check endpoint to verify server is active and check background process states."""
    steam_auth = os.path.exists(AUTH_FILE)
    twitch_auth = os.path.exists("twitch_auth.json")
    
    # Prune finished watchers
    cleanup_finished_watchers()
    
    twitch_watcher_running = len(active_twitch_processes) > 0
    
    return {
        "status": "HEALTHY",
        "steam_auth_established": steam_auth,
        "twitch_auth_established": twitch_auth,
        "twitch_watcher_running": twitch_watcher_running,
        "active_watchers_count": len(active_twitch_processes),
        "twitch_watchers": list(active_twitch_info.values()),
        "configured_webhook": DISCORD_WEBHOOK_URL is not None
    }

@app.post("/restart")
def restart_server():
    """Clean shutdown of the server. If managed by PM2, it will automatically restart."""
    print("[QOL Control] Restart requested. Stopping watchers...")
    stop_twitch()
    
    # Schedule a brief delay to return the HTTP response first, then exit the process
    import threading
    import time
    def self_destruct():
        time.sleep(1.0)
        print("[QOL Control] Exiting server process now.")
        os._exit(0)
        
    threading.Thread(target=self_destruct).start()
    return {
        "status": "RESTARTING",
        "message": "Twitch watchers stopped. Server process is shutting down. PM2/Docker will restart it shortly."
    }

@app.post("/reset")
def reset_server_data():
    """Clear local database (claimed_games.json) and stop any active watchers."""
    print("[QOL Control] System reset requested.")
    stop_twitch()
    
    # Reset database file
    if os.path.exists(DB_FILE):
        try:
            os.remove(DB_FILE)
            print("[QOL Control] Database cleared.")
        except Exception as e:
            raise HTTPException(status_code=500, detail=f"Failed to clear database file: {str(e)}")
            
    return {
        "status": "RESET",
        "message": "Twitch watchers terminated and claimed games database cleared successfully."
    }

def get_control_html(title: str, message: str) -> HTMLResponse:
    html_content = f"""
    <!DOCTYPE html>
    <html>
    <head>
        <title>{title}</title>
        <meta name="viewport" content="width=device-width, initial-scale=1.0">
        <style>
            body {{
                font-family: 'Segoe UI', Tahoma, Geneva, Verdana, sans-serif;
                background-color: #0f172a;
                color: #f8fafc;
                display: flex;
                align-items: center;
                justify-content: center;
                height: 100vh;
                margin: 0;
            }}
            .card {{
                background: rgba(30, 41, 59, 0.7);
                border: 1px solid rgba(255, 255, 255, 0.1);
                padding: 2.5rem;
                border-radius: 1rem;
                text-align: center;
                box-shadow: 0 10px 30px rgba(0, 0, 0, 0.5);
                backdrop-filter: blur(10px);
                max-width: 420px;
                width: 90%;
            }}
            h1 {{
                color: #38bdf8;
                margin-top: 0;
                font-size: 1.8rem;
            }}
            p {{
                color: #94a3b8;
                line-height: 1.6;
                margin-bottom: 2rem;
            }}
            .btn {{
                background: linear-gradient(135deg, #0ea5e9, #0284c7);
                color: white;
                border: none;
                padding: 0.75rem 1.5rem;
                border-radius: 0.5rem;
                font-weight: bold;
                cursor: pointer;
                text-decoration: none;
                display: inline-block;
                transition: transform 0.2s;
            }}
            .btn:hover {{
                transform: scale(1.05);
            }}
        </style>
        <script>
            // Auto close window after 4 seconds
            setTimeout(function() {{
                try {{
                    window.close();
                }} catch(e) {{}}
            }}, 4000);
        </script>
    </head>
    <body>
        <div class="card">
            <h1>{title}</h1>
            <p>{message}</p>
            <button class="btn" onclick="window.close()">Close Window</button>
        </div>
    </body>
    </html>
    """
    return HTMLResponse(content=html_content, status_code=200)

@app.get("/control/restart", response_class=HTMLResponse)
def control_restart():
    """GET wrapper to restart the server from browser link."""
    print("[QOL Control] Restart requested via Discord link.")
    stop_twitch()
    
    import threading
    import time
    def self_destruct():
        time.sleep(1.5)
        print("[QOL Control] Exiting server process now.")
        os._exit(0)
    threading.Thread(target=self_destruct).start()
    
    return get_control_html(
        "🔄 Server Restarting", 
        "Auto-Claimer server is restarting now. Background Twitch processes have been stopped cleanly. This window will close automatically."
    )

@app.get("/control/stop", response_class=HTMLResponse)
def control_stop():
    """GET wrapper to stop Twitch watcher from browser link."""
    print("[QOL Control] Watcher stop requested via Discord link.")
    stop_twitch()
    return get_control_html(
        "🛑 Watcher Terminated", 
        "Twitch background watcher process has been cleanly stopped. This window will close automatically."
    )

@app.get("/control/reset", response_class=HTMLResponse)
def control_reset():
    """GET wrapper to reset server database from browser link."""
    print("[QOL Control] Database reset requested via Discord link.")
    stop_twitch()
    if os.path.exists(DB_FILE):
        try:
            os.remove(DB_FILE)
            print("[QOL Control] Database cleared.")
        except Exception as e:
            return get_control_html("⚠️ Reset Failed", f"Failed to clear database: {str(e)}")
    return get_control_html(
        "🧹 Database Wiped", 
        "Claimed games database has been deleted and active Twitch watchers stopped. This window will close automatically."
    )

@app.get("/control/screenshot", response_class=HTMLResponse)
def control_screenshot():
    """GET wrapper to request a live screenshot from the active Twitch watcher."""
    print("[QOL Control] Live screenshot requested via Discord link.")
    
    # Create the signal flag file
    flag_file = "screenshot_request.flag"
    try:
        with open(flag_file, "w") as f:
            f.write("request")
        print("[QOL Control] Screenshot flag created.")
    except Exception as e:
        print(f"[QOL Control Warning] Failed to write flag file: {e}")
        return get_control_html("⚠️ Request Failed", f"Failed to request screenshot: {str(e)}")
        
    return get_control_html(
        "📸 Screenshot Requested", 
        "A live screenshot request has been sent to the Twitch watcher. Check your Discord channel in a few seconds! This window will close automatically."
    )

if __name__ == "__main__":
    import uvicorn
    uvicorn.run("app:app", host=HOST, port=PORT, reload=False)

