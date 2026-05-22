import os
import sys
from playwright.sync_api import sync_playwright

def main():
    print("====================================================")
    print("          Twitch Drops - Session Login Capture      ")
    print("====================================================")
    print("This script will open a headed browser window so you can")
    print("manually log into your Twitch account. This handles")
    print("any CAPTCHAs, MFA codes, or email verifications securely.\n")
    
    with sync_playwright() as p:
        print("Launching browser...")
        browser = None
        
        # Tier 1: Google Chrome
        try:
            print("Attempting to launch native Google Chrome with anti-detection options...")
            browser = p.chromium.launch(
                headless=False,
                channel="chrome",
                args=["--disable-blink-features=AutomationControlled"]
            )
        except Exception as e:
            print(f"Native Google Chrome launch failed: {e}")
            
        # Tier 2: Microsoft Edge
        if browser is None:
            try:
                print("Attempting to launch native Microsoft Edge with anti-detection options...")
                browser = p.chromium.launch(
                    headless=False,
                    channel="msedge",
                    args=["--disable-blink-features=AutomationControlled"]
                )
            except Exception as e:
                print(f"Native Microsoft Edge launch failed: {e}")
                
        # Tier 3: Bundled Chromium
        if browser is None:
            try:
                print("Launching bundled Playwright Chromium with stealth options...")
                browser = p.chromium.launch(
                    headless=False,
                    args=["--disable-blink-features=AutomationControlled"]
                )
            except Exception as e:
                print(f"Fatal: Bundled Chromium launch failed: {e}")
                raise e
            
        context = browser.new_context(
            viewport={"width": 1280, "height": 720},
            user_agent="Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
        )
        
        # Bypass navigator.webdriver detection
        context.add_init_script("Object.defineProperty(navigator, 'webdriver', {get: () => undefined})")
        
        page = context.new_page()
        print("Navigating to Twitch Login page...")
        page.goto("https://www.twitch.tv/login")
        
        print("\n[ACTION REQUIRED] Please log into your Twitch account in the browser.")
        print("Complete any login challenges or 2FA codes.")
        print("Once you are fully logged in and can see your homepage/dashboard,")
        input("press [ENTER] in this terminal to save your login session...")
        
        auth_file = "twitch_auth.json"
        context.storage_state(path=auth_file)
        
        # Verify if cookies were saved
        cookies = context.cookies()
        logged_in = any(cookie['name'] == 'auth-token' for cookie in cookies)
        
        if logged_in or len(cookies) > 5:
            print(f"\n[SUCCESS] Session successfully saved to '{auth_file}'!")
            print("The drops watcher can now load these cookies to watch headlessly.")
        else:
            print(f"\n[WARNING] Session saved, but 'auth-token' was not detected in cookies.")
            print("Please make sure you finished logging in before pressing Enter.")
            
        browser.close()

if __name__ == "__main__":
    main()
