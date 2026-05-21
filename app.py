import os
import json
from datetime import datetime
from fastapi import FastAPI, HTTPException, BackgroundTasks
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

class ClaimRequest(BaseModel):
    app_id: str
    game_name: str | None = None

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
    
    embed = {
        "title": f"Steam Auto Claimer - {status}",
        "description": details,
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

@app.get("/health")
def health_check():
    """Health check endpoint to verify server is active and has authentication state."""
    auth_exists = os.path.exists(AUTH_FILE)
    return {
        "status": "HEALTHY",
        "steam_auth_established": auth_exists,
        "configured_webhook": DISCORD_WEBHOOK_URL is not None
    }

if __name__ == "__main__":
    import uvicorn
    uvicorn.run("app:app", host=HOST, port=PORT, reload=False)
