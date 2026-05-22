import sys
from playwright.sync_api import sync_playwright

def main():
    game_slug = "valorant"
    print(f"Loading Twitch directory page for '{game_slug}' with DropsEnabled...")
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        context = browser.new_context(
            viewport={"width": 1280, "height": 720},
            user_agent="Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
        )
        page = context.new_page()
        
        # Permanent tag ID for DropsEnabled is c2542d6d-cd14-4667-8b24-136c301cf268
        url = f"https://www.twitch.tv/directory/category/{game_slug}?tl=c2542d6d-cd14-4667-8b24-136c301cf268"
        print(f"Navigating to {url}...")
        page.goto(url, wait_until="domcontentloaded", timeout=60000)
        page.wait_for_timeout(6000)
        
        # Close login modal if present
        try:
            page.keyboard.press("Escape")
            page.wait_for_timeout(1000)
        except:
            pass
            
        screenshot_path = "twitch_directory_test.png"
        page.screenshot(path=screenshot_path)
        print(f"Screenshot saved to {screenshot_path}")
        
        # Find live channel links.
        # Twitch stream cards have a preview link with data-a-target="preview-card-image-link"
        preview_links = page.locator("a[data-a-target='preview-card-image-link']").all()
        print(f"Found {len(preview_links)} preview links.")
        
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
                
        print("Discovered Live Streamers:")
        for idx, channel in enumerate(discovered_channels[:5]):
            print(f"  [{idx+1}] {channel}")
            
        if discovered_channels:
            print(f"\nTop Live Streamer: {discovered_channels[0]}")
            
        browser.close()

if __name__ == "__main__":
    main()
