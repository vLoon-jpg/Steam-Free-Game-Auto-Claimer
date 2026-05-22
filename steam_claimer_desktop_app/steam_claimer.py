import os
import re
import json
import logging
from datetime import datetime
import httpx
from playwright.sync_api import sync_playwright

DB_FILE = "claimed_games.json"
AUTH_FILE = "steam_auth.json"

logger = logging.getLogger("SteamClaimer")

def get_claimed_games() -> dict:
    """Load claimed games list from isolated database."""
    if not os.path.exists(DB_FILE):
        return {"claimed_app_ids": {}}
    try:
        with open(DB_FILE, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception as e:
        logger.error(f"Error reading database file: {e}")
        return {"claimed_app_ids": {}}

def save_claimed_game(app_id: str, game_name: str):
    """Save a claimed game in the local isolated database."""
    db = get_claimed_games()
    db["claimed_app_ids"][app_id] = {
        "name": game_name or "Unknown Game",
        "claimed_at": datetime.now().isoformat()
    }
    try:
        with open(DB_FILE, "w", encoding="utf-8") as f:
            json.dump(db, f, indent=2, ensure_ascii=False)
        logger.info(f"Cached {game_name} (App ID: {app_id}) in local database.")
    except Exception as e:
        logger.error(f"Error saving to database: {e}")

def scrape_free_games() -> list[dict]:
    """
    Query Steam's search specials page for 100% off free games natively.
    Returns a list of structured game dicts containing 'app_id' and 'title'.
    """
    url = "https://store.steampowered.com/search/?maxprice=free&specials=1"
    headers = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
    }
    logger.info("Scouting Steam search specials for active free-to-keep games...")
    try:
        res = httpx.get(url, headers=headers, timeout=20.0)
        if res.status_code != 200:
            logger.error(f"Failed to load search specials. Status code: {res.status_code}")
            return []
        
        html = res.text
        # Use regex to find app IDs and titles from the specials list
        pattern = re.compile(r'data-ds-appid="(\d+)"[^>]*>[\s\S]*?<span class="title">([^<]+)</span>')
        matches = pattern.findall(html)
        
        games = []
        seen = set()
        for app_id, title in matches:
            app_id = app_id.strip()
            title = title.strip()
            if app_id not in seen:
                seen.add(app_id)
                games.append({
                    "app_id": app_id,
                    "title": title
                })
        
        # Fallback to generic app id regex if structural card matches are empty
        if not games:
            app_ids = list(set(re.findall(r'data-ds-appid="(\d+)"', html)))
            for app_id in app_ids:
                games.append({
                    "app_id": app_id,
                    "title": f"Steam App ID {app_id}"
                })
                
        logger.info(f"Scout complete. Discovered {len(games)} active 100% off free game(s).")
        return games
    except Exception as e:
        logger.error(f"Error during Steam free games scraping: {e}")
        return []

def run_claim_playwright(app_id: str, game_name: str | None = None) -> dict:
    """
    Execute headless Playwright claiming logic with session cookies.
    Returns a result dict: {'status': 'SUCCESS' | 'FAILED' | 'ALREADY_CLAIMED', 'message': str}
    """
    screenshot_path = f"screenshot_{app_id}.png"
    
    # Cleanup previous screenshot
    if os.path.exists(screenshot_path):
        try:
            os.remove(screenshot_path)
        except Exception:
            pass

    if not os.path.exists(AUTH_FILE):
        error_msg = f"Steam login session '{AUTH_FILE}' not found! Please click 'Authenticate Steam' first."
        logger.error(error_msg)
        return {"status": "FAILED", "message": error_msg}

    with sync_playwright() as p:
        browser = None
        try:
            # Multi-tier browser launch: Chrome → Edge → Bundled Chromium
            for channel, label in [("chrome", "Google Chrome"), ("msedge", "Microsoft Edge"), (None, "Bundled Chromium")]:
                try:
                    kwargs = dict(headless=True)
                    if channel:
                        kwargs["channel"] = channel
                    browser = p.chromium.launch(**kwargs)
                    logger.info(f"Launched {label} for App ID {app_id} (headless).")
                    break
                except Exception as e:
                    logger.warning(f"{label} failed to launch: {e}")
            
            if not browser:
                raise RuntimeError("All browser launch tiers failed.")

            context = browser.new_context(
                storage_state=AUTH_FILE,
                user_agent="Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
            )
            
            # Inject age-gate cookies
            context.add_cookies([
                {"name": "birthtime", "value": "-2211667760", "domain": "store.steampowered.com", "path": "/"},
                {"name": "lastagecheckage", "value": "1-0-1900", "domain": "store.steampowered.com", "path": "/"},
                {"name": "wants_mature_content", "value": "1", "domain": "store.steampowered.com", "path": "/"}
            ])

            page = context.new_page()
            store_url = f"https://store.steampowered.com/app/{app_id}/"
            logger.info(f"Navigating to: {store_url}")
            page.goto(store_url, timeout=45000, wait_until="domcontentloaded")
            
            # Wait for dynamic UI loading
            page.wait_for_timeout(3000)

            # Session Validity Check
            current_url = page.url
            if "login" in current_url or current_url.strip("/") == "https://store.steampowered.com":
                raise Exception("Steam session expired. Please re-authenticate your Steam account.")

            # Extract title if missing
            if not game_name:
                try:
                    title_element = page.locator("#appHubAppName")
                    if title_element.count() > 0:
                        game_name = title_element.inner_text().strip()
                except Exception:
                    pass
            
            game_title = game_name or f"App ID {app_id}"
            logger.info(f"Parsing store page for: {game_title}")

            # Check if already owned
            is_owned = page.locator(".already_in_library, .already_owned, #owned_app_banner").count() > 0
            if is_owned:
                logger.info(f"'{game_title}' is already owned. Skipping claim.")
                save_claimed_game(app_id, game_title)
                browser.close()
                return {"status": "ALREADY_CLAIMED", "message": f"'{game_title}' is already in your library."}

            # Search claiming buttons
            claim_button = None
            patterns = ["Add to Library", "Add to Account", "Play Game", "Install Game"]
            
            for pattern in patterns:
                btn = page.get_by_role("button", name=pattern, exact=False)
                if btn.count() > 0:
                    claim_button = btn.first
                    logger.info(f"Found button matching '{pattern}' via accessibility role.")
                    break
            
            if not claim_button:
                for pattern in patterns:
                    btn = page.locator(f"text={pattern}").first
                    if btn.count() > 0:
                        claim_button = btn
                        logger.info(f"Found element matching '{pattern}' via fallback text match.")
                        break

            if not claim_button:
                page.screenshot(path=screenshot_path)
                raise Exception("Could not find any 'Add to Account', 'Add to Library', or 'Play Game' button.")

            # Click standard claiming button
            logger.info("Claim button found! Triggering click...")
            claim_button.scroll_into_view_if_needed()
            claim_button.click()
            
            # Wait for checkout processing
            page.wait_for_timeout(5000)
            
            # Capture final receipt screenshot
            page.screenshot(path=screenshot_path)
            
            # Verify final ownership indicator
            post_html = page.content().lower()
            success_keywords = ["success", "in library", "already in your library", "already in your steam library", "play game"]
            is_success = any(keyword in post_html for keyword in success_keywords) or "cart" not in page.url

            if is_success:
                logger.info(f"Successfully claimed '{game_title}'!")
                save_claimed_game(app_id, game_title)
                res_status = {"status": "SUCCESS", "message": f"Successfully claimed **{game_title}**!"}
            else:
                raise Exception("Claim click completed, but page content does not indicate a successful claim.")

            browser.close()
            return res_status

        except Exception as e:
            error_details = str(e)
            logger.error(f"Error claiming App ID {app_id}: {error_details}")
            
            if browser:
                try:
                    page.screenshot(path=screenshot_path)
                except Exception:
                    pass
                try:
                    browser.close()
                except Exception:
                    pass
                    
            return {"status": "FAILED", "message": error_details}
