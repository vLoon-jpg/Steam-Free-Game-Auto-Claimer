import os
import sys
from playwright.sync_api import sync_playwright

def main():
    print("====================================================")
    print("          Steam Auto Claimer - Session Login        ")
    print("====================================================")
    print("This script will open a headed browser window so you can")
    print("manually log into your Steam account. This handles all")
    print("Steam Guard (2FA) and email verification securely.\n")
    
    with sync_playwright() as p:
        print("Launching Chrome...")
        try:
            print("Attempting to launch native Google Chrome with anti-detection options...")
            browser = p.chromium.launch(
                headless=False,
                channel="chrome",
                args=["--disable-blink-features=AutomationControlled"]
            )
        except Exception:
            print("Native Chrome not found. Launching bundled Playwright Chromium with stealth options...")
            browser = p.chromium.launch(
                headless=False,
                args=["--disable-blink-features=AutomationControlled"]
            )
            
        context = browser.new_context(
            viewport={"width": 1280, "height": 720},
            user_agent="Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
        )
        
        # Bypass navigator.webdriver detection
        context.add_init_script("Object.defineProperty(navigator, 'webdriver', {get: () => undefined})")
        
        page = context.new_page()
        print("Navigating to Steam Login page...")
        page.goto("https://store.steampowered.com/login/")
        
        print("\n[ACTION REQUIRED] Please log into your Steam account in the opened browser window.")
        print("Complete any Steam Guard (2FA) prompts if they appear.")
        print("Once you are fully logged in and can see your account name or homepage,")
        input("press [ENTER] in this terminal to save your login session...")
        
        # Save storage state
        auth_file = "steam_auth.json"
        context.storage_state(path=auth_file)
        
        # Verify if cookies look correct
        cookies = context.cookies()
        logged_in = any(cookie['name'] == 'steamLoginSecure' for cookie in cookies)
        
        if logged_in:
            print(f"\n[SUCCESS] Session successfully saved to '{auth_file}'!")
            print("You can now run the claimer in headless mode without needing to log in again.")
        else:
            print(f"\n[WARNING] Session saved to '{auth_file}', but 'steamLoginSecure' cookie was not found.")
            print("Please make sure you actually finished logging in before pressing Enter.")
            
        browser.close()

if __name__ == "__main__":
    main()
