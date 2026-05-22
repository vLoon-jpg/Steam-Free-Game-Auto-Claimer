import os
import sys
import json
import httpx
import argparse
from datetime import datetime
from dotenv import load_dotenv
from playwright.sync_api import sync_playwright

load_dotenv()
DISCORD_WEBHOOK_URL = os.getenv("TWITCH_DISCORD_WEBHOOK_URL") or os.getenv("DISCORD_WEBHOOK_URL")
TWITCH_AUTH_FILE = "twitch_auth.json"

def send_discord_report(status: str, channel: str, game_name: str, details: str, screenshot_path: str = None):
    """Send a status report to the Discord Webhook."""
    if not DISCORD_WEBHOOK_URL:
        print("Discord Webhook URL not configured.")
        return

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
        "title": f"Twitch Drops Watcher - {status}",
        "description": details + controls_text,
        "color": color,
        "fields": [
            {"name": "Game / Category", "value": game_name, "inline": True},
            {"name": "Target Channel", "value": f"[{channel}](https://twitch.tv/{channel})", "inline": True}
        ],
        "footer": {
            "text": f"Twitch Drops Watcher • {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}"
        }
    }
    
    payload = {"embeds": [embed]}

    try:
        if screenshot_path and os.path.exists(screenshot_path):
            embed["image"] = {"url": "attachment://screenshot.png"}
            with open(screenshot_path, "rb") as f:
                files = {
                    "file": ("screenshot.png", f.read(), "image/png")
                }
            data = {"payload_json": json.dumps(payload)}
            httpx.post(DISCORD_WEBHOOK_URL, data=data, files=files, timeout=30.0)
        else:
            httpx.post(DISCORD_WEBHOOK_URL, json=payload, timeout=30.0)
        print("Sent Discord status update.")
    except Exception as e:
        print(f"Failed to send Discord webhook: {e}")

def get_game_slug(game_name: str) -> str:
    """Convert a game visual category name to its typical Twitch URL slug."""
    slug = game_name.lower()
    # Replace common symbols/punctuation with spaces or empty string
    for char in [":", "'", ".", ",", "!", "?", "®", "™"]:
        slug = slug.replace(char, "")
    # Replace spaces and special separators with single hyphens
    slug = slug.replace("&", "and")
    slug = slug.replace("  ", " ").replace(" ", "-")
    # Clean multiple hyphens
    while "--" in slug:
        slug = slug.replace("--", "-")
    return slug.strip("-")

def get_live_streamer_with_drops(context, game_slug: str) -> str | None:
    """Scrape the Twitch category directory page to find a live streamer with drops enabled."""
    temp_page = context.new_page()
    try:
        # DropsEnabled tag is c2542d6d-cd14-4667-8b24-136c301cf268
        url = f"https://www.twitch.tv/directory/category/{game_slug}?tl=c2542d6d-cd14-4667-8b24-136c301cf268"
        print(f"[Scraper] Navigating to category page: {url}")
        temp_page.goto(url, wait_until="domcontentloaded", timeout=45000)
        temp_page.wait_for_timeout(5000)
        
        # Close login modal if present
        try:
            temp_page.keyboard.press("Escape")
        except:
            pass
            
        # Find live channel links.
        # Twitch stream cards have a preview link with data-a-target="preview-card-image-link"
        preview_links = temp_page.locator("a[data-a-target='preview-card-image-link']").all()
        discovered_channels = []
        for link in preview_links:
            try:
                href = link.get_attribute("href")
                if href and href.startswith("/"):
                    channel_name = href.strip("/")
                    # Clean channel name (must not be subpaths)
                    if channel_name and "/" not in channel_name and channel_name not in ["directory", "videos", "u", "popout"]:
                        discovered_channels.append(channel_name)
            except:
                pass
                
        if discovered_channels:
            top_channel = discovered_channels[0]
            print(f"[Scraper] Successfully discovered active channel with drops: {top_channel}")
            return top_channel
    except Exception as e:
        print(f"[Scraper Warning] Failed to scrape directory for '{game_slug}': {e}")
    finally:
        try:
            temp_page.close()
        except:
            pass
    return None


def set_video_quality_to_160p(page) -> bool:
    """Optimize bandwidth by changing stream video player quality to 160p."""
    try:
        # Click player settings button
        settings_btn = page.locator("button[data-a-target='player-settings-button']").first
        if settings_btn.count() > 0:
            settings_btn.click()
            page.wait_for_timeout(1500)
            
            # Click the Quality menu item
            quality_item = page.locator("button[data-a-target='player-settings-menu-item-quality']").first
            if quality_item.count() == 0:
                # Fallback to text match
                quality_item = page.locator("text=Quality").first
                
            if quality_item.count() > 0:
                quality_item.click()
                page.wait_for_timeout(1500)
                
                # Select the 160p resolution option
                p160_item = page.locator("text=160p").first
                if p160_item.count() > 0:
                    p160_item.click()
                    print("[Stream Optimization] Stream resolution locked to 160p.")
                    return True
            else:
                print("[Warning] Quality menu item not found. Stream might be offline, in error state, or codec issue.")
                # Close settings menu so it doesn't cover the screen/look bad in screenshots
                settings_btn.click()
                page.wait_for_timeout(1000)
    except Exception as e:
        print(f"[Warning] Could not set resolution: {e}")
    return False

def check_and_claim_drops(page, game_name: str, current_channel: str) -> tuple[bool, bool]:
    """Navigate to inventory page, auto-claim any pending rewards, and notify Discord."""
    inventory_url = "https://www.twitch.tv/drops/inventory"
    print(f"Checking drops inventory at {inventory_url}...")
    
    # Save current stream page location to return later
    current_stream_url = page.url
    
    # Navigate to inventory
    page.goto(inventory_url, timeout=60000, wait_until="domcontentloaded")
    page.wait_for_timeout(6000)
    
    active_progress_found = False
    
    # Print status of all in-progress drops
    try:
        cards = page.locator("div[data-a-target='loot-card'], div[class*='inventory-card']").all()
        if not cards:
            # Fallback text search for elements containing percentages
            cards = page.locator("xpath=//div[contains(., '%') and not(contains(., 'Connected')) and not(contains(., 'Claim'))]").all()
            
        print("\n--- Current Inventory Status ---")
        seen_items = set()
        active_count = 0
        for card in cards[:8]:
            try:
                card_text = card.inner_text().strip().split("\n")
                clean_lines = [line.strip() for line in card_text if line.strip()]
                if len(clean_lines) >= 2:
                    game = clean_lines[0]
                    # Filter out progress bar text or utility lines
                    filtered = [line for line in clean_lines if not any(kw in line.lower() for kw in ["claim", "now", "connected", "account", "progress", "%"])]
                    progress_line = next((line for line in clean_lines if "%" in line), "Active")
                    
                    if filtered:
                        reward_game = filtered[0]
                        reward_item = filtered[1] if len(filtered) > 1 else "Unknown Reward"
                        unique_key = f"{reward_game}-{reward_item}"
                        if unique_key not in seen_items:
                            seen_items.add(unique_key)
                            print(f"  • [{reward_game}] {reward_item}: {progress_line}")
                            active_count += 1
                            
                            # Check if this matches our target game category
                            if game_name and (game_name.lower() in reward_game.lower() or reward_game.lower() in game_name.lower()):
                                active_progress_found = True
            except Exception:
                pass
        if active_count == 0:
            print("  No active drops listed in your inventory.")
        print("--------------------------------\n")
    except Exception as e:
        print(f"Could not parse inventory progress: {e}")
        
    # Look for any "Claim Now" or "Claim" buttons
    claim_buttons = page.locator("button:has-text('Claim Now'), button:has-text('Claim')")
    claimed_any = False
    claimed_rewards = []
    
    count = claim_buttons.count()
    if count > 0:
        print(f"Found {count} rewards ready to be claimed!")
        for i in range(count):
            try:
                btn = claim_buttons.nth(i)
                btn.scroll_into_view_if_needed()
                
                # Try to extract the prize name before clicking
                prize_name = "Unknown Reward"
                try:
                    # Find closest parent/ancestor card that contains the reward details
                    container = btn.locator("xpath=./ancestor::div[contains(@class, 'drops-campaign-details') or contains(@class, 'inventory-card') or @role='group']").first
                    if container.count() == 0:
                        container = btn.locator("xpath=./..") # Fallback to parent
                        
                    container_text = container.inner_text().strip().split("\n")
                    clean_lines = []
                    for line in container_text:
                        line_clean = line.strip()
                        if line_clean and not any(kw in line_clean.lower() for kw in ["claim", "now", "%", "connected", "account", "progress"]):
                            clean_lines.append(line_clean)
                    if clean_lines:
                        # First line after filtering is typically the reward name!
                        prize_name = clean_lines[0]
                except Exception as ex:
                    print(f"Could not parse prize name for claim button: {ex}")
                
                btn.click()
                print(f"[SUCCESS] Claimed reward: {prize_name}")
                claimed_any = True
                claimed_rewards.append(prize_name)
                page.wait_for_timeout(3000)
            except Exception as e:
                print(f"Error executing claim click: {e}")
                
    # Capture inventory screenshot for proof
    screenshot_path = "screenshot_twitch_inventory.png"
    page.screenshot(path=screenshot_path)
    
    if claimed_any:
        prizes_str = ", ".join([f"**{r}**" for r in claimed_rewards])
        send_discord_report(
            "SUCCESS",
            current_channel,
            game_name,
            f"Successfully auto-claimed reward(s): {prizes_str} for **{game_name}** while watching **{current_channel}**! The rewards are now active on your account.",
            screenshot_path=screenshot_path
        )
    else:
        print("No claims ready. Progress is still accumulating.")
        
    # Return to the active live stream
    print(f"Returning to active stream: {current_stream_url}...")
    page.goto(current_stream_url, timeout=60000, wait_until="domcontentloaded")
    page.wait_for_timeout(5000)
    return claimed_any, active_progress_found


def discover_active_campaigns(page) -> list:
    """Navigate to Twitch campaigns page and extract all game categories that have active drops."""
    campaigns_url = "https://www.twitch.tv/drops/campaigns"
    print(f"Discovering active campaigns at {campaigns_url}...")
    
    try:
        page.goto(campaigns_url, timeout=60000, wait_until="domcontentloaded")
        page.wait_for_timeout(5000)
        
        # Close login modal if present
        try:
            close_btn = page.locator("button[aria-label='Close']").first
            if close_btn.count() > 0:
                close_btn.click()
                page.wait_for_timeout(2000)
            else:
                page.keyboard.press("Escape")
                page.wait_for_timeout(1000)
        except Exception:
            pass
            
        # Discover game links and names
        links = page.locator("a").all()
        discovered = []
        seen_slugs = set()
        for l in links:
            try:
                href = l.get_attribute("href")
                if href and "/directory/category/" in href:
                    text = l.inner_text().strip().split("\n")[0]
                    # Game category slug is the part after /directory/category/
                    slug = href.split("/directory/category/")[-1].split("?")[0]
                    if text and slug and slug not in seen_slugs:
                        seen_slugs.add(slug)
                        discovered.append({
                            "name": text,
                            "slug": slug
                        })
            except Exception:
                pass
        return discovered
    except Exception as e:
        print(f"[Error] Failed to discover campaigns: {e}")
        return []

def check_screenshot_flag(page, current_channel: str, game_name: str):
    """Check if a live screenshot has been requested, capture it, and post it to Discord."""
    flag_path = "screenshot_request.flag"
    if os.path.exists(flag_path):
        print("\n[Signal] Live screenshot request flag detected. Capturing current view...")
        try:
            os.remove(flag_path)
        except Exception as e:
            print(f"[Warning] Could not remove flag file: {e}")
            
        screenshot_path = "screenshot_live_view.png"
        try:
            # Hide player controls briefly or just capture
            page.screenshot(path=screenshot_path)
            send_discord_report(
                "LIVE VIEW",
                current_channel,
                game_name,
                f"📸 **Live Viewer Capture:** Here is a direct screenshot of what the background browser is currently watching right now.",
                screenshot_path=screenshot_path
            )
            print("[Signal] Live screenshot successfully sent to Discord!\n")
        except Exception as e:
            print(f"[Warning] Failed to capture live screenshot: {e}")

def custom_wait(page, seconds: int, current_channel: str, game_name: str):
    """Wait for specified seconds while remaining highly responsive to screenshot requests."""
    chunk = 2
    elapsed = 0
    while elapsed < seconds:
        check_screenshot_flag(page, current_channel, game_name)
        # Sleep for a chunk of time
        page.wait_for_timeout(chunk * 1000)
        elapsed += chunk

def save_twitch_campaign_completed(game_name: str):
    """Mark a Twitch drop campaign as completed for today."""
    db_file = "claimed_twitch_drops.json"
    data = {}
    if os.path.exists(db_file):
        try:
            with open(db_file, "r", encoding="utf-8") as f:
                data = json.load(f)
        except Exception:
            data = {}
            
    data[game_name] = {
        "completed_at": datetime.now().isoformat(),
        "completed_date": datetime.now().strftime("%Y-%m-%d")
    }
    
    try:
        with open(db_file, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=2, ensure_ascii=False)
        print(f"[State] Marked Twitch campaign '{game_name}' as completed for today.")
    except Exception as e:
        print(f"[Error] Failed to write to claimed_twitch_drops.json: {e}")

def main():
    parser = argparse.ArgumentParser(description="Universal Twitch Drops Watcher & Claimer")
    parser.add_argument("--game", type=str, help="Twitch game category name (e.g. Minecraft)")
    parser.add_argument("--channel", type=str, help="Specific Twitch channel to watch (e.g. xqc)")
    parser.add_argument("--all-campaigns", action="store_true", help="Automatically discover and watch active campaigns sequentially")
    parser.add_argument("--stop-on-complete", action="store_true", default=True, help="Stop watcher when no active drops are left in inventory")
    args = parser.parse_args()

    if not args.game and not args.channel and not args.all_campaigns:
        print("Error: You must specify either --game, --channel, or --all-campaigns!")
        sys.exit(1)

    if not os.path.exists(TWITCH_AUTH_FILE):
        print(f"Error: Twitch session file '{TWITCH_AUTH_FILE}' not found!")
        print("Please run 'python twitch_login.py' to generate your session state first.")
        sys.exit(1)

    with sync_playwright() as p:
        # Launch browser with multi-tier fallback for codec support
        print("Starting background browser (system-muted)...")
        browser = None
        
        # Tier 1: Google Chrome
        try:
            print("  [Browser Launch] Attempting native Google Chrome...")
            browser = p.chromium.launch(
                headless=True,
                channel="chrome",
                args=["--mute-audio", "--disable-blink-features=AutomationControlled"]
            )
            print("  [Browser Launch] Successfully launched native Google Chrome.")
        except Exception as e:
            print(f"  [Browser Launch] Google Chrome launch failed: {e}")
            
        # Tier 2: Microsoft Edge (guaranteed on Windows, supports H.264/AAC codecs)
        if browser is None:
            try:
                print("  [Browser Launch] Attempting native Microsoft Edge...")
                browser = p.chromium.launch(
                    headless=True,
                    channel="msedge",
                    args=["--mute-audio", "--disable-blink-features=AutomationControlled"]
                )
                print("  [Browser Launch] Successfully launched native Microsoft Edge.")
            except Exception as e:
                print(f"  [Browser Launch] Microsoft Edge launch failed: {e}")
                
        # Tier 3: Bundled Chromium (Fallback)
        if browser is None:
            try:
                print("  [Browser Launch] Falling back to bundled Playwright Chromium (may lack some codecs)...")
                browser = p.chromium.launch(
                    headless=True,
                    args=["--mute-audio", "--disable-blink-features=AutomationControlled"]
                )
                print("  [Browser Launch] Successfully launched bundled Chromium.")
            except Exception as e:
                print(f"  [Browser Launch] Fatal: Bundled Chromium launch failed: {e}")
                raise e
        
        context = browser.new_context(
            storage_state=TWITCH_AUTH_FILE,
            viewport={"width": 1280, "height": 720},
            user_agent="Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
        )
        
        # Bypass navigator.webdriver detection
        context.add_init_script("Object.defineProperty(navigator, 'webdriver', {get: () => undefined})")
        
        page = context.new_page()
        
        try:
            # Mode A: All active campaigns sequentially
            if args.all_campaigns:
                print("Running in ALL Campaigns coverage mode...")
                cycle = 0
                while True:
                    cycle += 1
                    print(f"\n--- [Campaign Cycle #{cycle}] Discovering active game campaigns... ---")
                    
                    campaign_games = discover_active_campaigns(page)
                    if not campaign_games:
                        print("No active campaigns discovered. Waiting 30 minutes before trying again...")
                        page.wait_for_timeout(1800000) # 30 minutes
                        continue
                        
                    print(f"Discovered {len(campaign_games)} active campaigns. Processing sequentially...")
                    
                    for game_info in campaign_games:
                        game_name = game_info["name"]
                        game_slug = game_info["slug"]
                        
                        print(f"\n[Campaign] Checking category: {game_name} (slug: {game_slug})")
                        
                        # Search for live host using exact slug
                        streamer = get_live_streamer_with_drops(context, game_slug)
                        
                        if not streamer:
                            print(f"No live streams with drops enabled for '{game_name}'. Skipping.")
                            continue
                            
                        stream_url = f"https://www.twitch.tv/{streamer}"
                        print(f"Discovered live streamer: {streamer}. Redirecting to {stream_url}...")
                        
                        try:
                            page.goto(stream_url, timeout=60000, wait_until="domcontentloaded")
                            page.wait_for_timeout(5000)
                            
                            # Optimize stream
                            set_video_quality_to_160p(page)
                            
                            send_discord_report(
                                "WATCHING",
                                streamer,
                                game_name,
                                f"Automatically watching **{streamer}** headlessly for **{game_name}** drops. Stream audio is muted, and resolution has been locked to 160p to preserve system bandwidth."
                            )
                            
                            # Watch the stream for 20 minutes, checking/claiming drops halfway and at the end
                            print(f"Watching '{streamer}' for {game_name} drops. (20 minutes duration)...")
                            
                            # First 10 minute watch block
                            custom_wait(page, 600, streamer, game_name)
                            print("[Status] Running mid-session claim check...")
                            check_and_claim_drops(page, game_name, streamer)
                            
                            # Second 10 minute watch block
                            custom_wait(page, 600, streamer, game_name)
                            print("[Status] Running end-session claim check...")
                            check_and_claim_drops(page, game_name, streamer)
                            
                        except Exception as e:
                            print(f"Error while watching stream '{streamer}' for {game_name}: {e}")
                            
                    print("\nCompleted active campaigns list. Sleeping 15 minutes before next cycle...")
                    custom_wait(page, 900, "ALL Mode", "Cycle Intermission")

            # Mode B: Specific game or specific channel
            else:
                game_category = args.game or "Direct Watch"
                target_channel = args.channel

                # 1. Discover a live channel if targeting a game category
                if not target_channel:
                    game_slug = get_game_slug(game_category)
                    print(f"Discovering live streamers under '{game_category}' (slug: {game_slug}) with drops enabled...")
                    discovered = get_live_streamer_with_drops(context, game_slug)
                    if not discovered:
                        print(f"[Error] No live streamers found under '{game_category}' with drops enabled currently.")
                        browser.close()
                        sys.exit(1)
                    target_channel = discovered
                    print(f"Discovered active channel: {target_channel}")

                stream_url = f"https://www.twitch.tv/{target_channel}"
                print(f"Opening channel feed: {stream_url}...")
                page.goto(stream_url, timeout=60000, wait_until="domcontentloaded")
                page.wait_for_timeout(5000)

                # Optimize stream quality for resource usage
                set_video_quality_to_160p(page)

                send_discord_report(
                    "WATCHING",
                    target_channel,
                    game_category,
                    f"Began watching **{target_channel}** headlessly for **{game_category}** drops. Stream audio is muted, and resolution has been locked to 160p to preserve system bandwidth."
                )

                # 2. Start the watch and claim loop
                print("Watcher initialized. Beginning 10-minute check loop...")
                loop_count = 0
                no_progress_checks = 0
                
                while True:
                    # Wait for 10 minutes
                    custom_wait(page, 600, target_channel, game_category)
                    loop_count += 1
                    
                    print(f"[Loop Check #{loop_count}] Running periodic check...")
                    
                    # Check if streamer is still live or went offline
                    offline_indicators = page.locator("text=Stream Ended, text=Offline").count()
                    
                    if offline_indicators > 0 and args.game:
                        print(f"[Offline Alert] Channel '{target_channel}' appears to have gone offline. Searching for a new live host...")
                        game_slug = get_game_slug(game_category)
                        new_channel = get_live_streamer_with_drops(context, game_slug)
                        if new_channel and new_channel != target_channel:
                            print(f"Found new active channel: {new_channel}. Redirecting watcher...")
                            target_channel = new_channel
                            stream_url = f"https://www.twitch.tv/{target_channel}"
                            page.goto(stream_url, timeout=60000, wait_until="domcontentloaded")
                            page.wait_for_timeout(5000)
                            set_video_quality_to_160p(page)
                            send_discord_report(
                                "WATCHING",
                                target_channel,
                                game_category,
                                f"Previous streamer went offline. Redirected watcher to new live channel: **{target_channel}**."
                            )
                        else:
                            print("No other live streamers found currently. Continuing to wait on current channel...")

                    # Periodically scan and claim pending drops
                    claimed_any, active_progress_found = check_and_claim_drops(page, game_category, target_channel)
                    
                    if args.game and args.stop_on_complete:
                        if not claimed_any and not active_progress_found:
                            no_progress_checks += 1
                            print(f"[Idle Heuristic] No active drops or progress found for '{game_category}'. Idle check {no_progress_checks}/2.")
                            if no_progress_checks >= 2:
                                print(f"[Idle Heuristic] {game_category} drops fully claimed or inactive. Shutting down worker.")
                                save_twitch_campaign_completed(game_category)
                                send_discord_report(
                                    "SUCCESS",
                                    target_channel,
                                    game_category,
                                    f"✅ **Twitch Drops Worker:** Finished watching **{game_category}**. No more active drops or progress found in inventory. Worker shutting down cleanly."
                                )
                                break
                        else:
                            no_progress_checks = 0

        except KeyboardInterrupt:
            print("\nWatcher terminated by user.")
        except Exception as e:
            print(f"Fatal error in watcher loop: {e}")
            send_discord_report(
                "FAILED",
                args.channel or "ALL Mode",
                args.game or "ALL Mode",
                f"Twitch Drops Watcher encountered a fatal error:\n`{str(e)}`"
            )
        finally:
            browser.close()
            print("Browser closed. Exiting.")

if __name__ == "__main__":
    main()

