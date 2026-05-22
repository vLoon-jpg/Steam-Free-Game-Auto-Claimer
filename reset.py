import os
import subprocess
import sys

def main():
    print("\n=============================================")
    print("      AUTO-CLAIMER SYSTEM RESET UTILITY      ")
    print("=============================================\n")
    
    # 1. Clean up orphaned browsers and webdriver processes
    print("[1/3] Terminating any orphaned background browser threads...")
    if os.name == 'nt':
        # On Windows: kill chrome, msedge, and webdriver threads cleanly
        subprocess.run(["taskkill", "/F", "/IM", "chrome.exe"], capture_output=True)
        subprocess.run(["taskkill", "/F", "/IM", "msedge.exe"], capture_output=True)
        subprocess.run(["taskkill", "/F", "/IM", "chromedriver.exe"], capture_output=True)
        subprocess.run(["taskkill", "/F", "/IM", "msedgedriver.exe"], capture_output=True)
        print("      * Windows browser tasks terminated successfully.")
    else:
        # On Unix systems
        subprocess.run(["pkill", "-f", "twitch_watcher.py"], capture_output=True)
        subprocess.run(["pkill", "-f", "chrome"], capture_output=True)
        subprocess.run(["pkill", "-f", "msedge"], capture_output=True)
        print("      * Unix browser tasks terminated successfully.")
        
    # 2. Restart PM2 if active, or suggest uvicorn restart
    print("\n[2/3] Restarting main server API...")
    pm2_res = subprocess.run(["pm2", "restart", "auto-claimer"], capture_output=True, text=True)
    if pm2_res.returncode == 0:
        print("      * Successfully restarted 'auto-claimer' app inside PM2 daemon!")
    else:
        print("      * PM2 daemon not registered for 'auto-claimer'.")
        print("      * Clean killing any active local Python server threads...")
        if os.name == 'nt':
            # Kill uvicorn/python threads to clear port 8000
            subprocess.run(["taskkill", "/F", "/IM", "python.exe"], capture_output=True)
            print("      * Active python.exe scripts stopped. Please run 'python app.py' to launch fresh!")
        else:
            subprocess.run(["pkill", "-f", "app.py"], capture_output=True)
            print("      * Active python server scripts stopped. Please run 'python app.py' to launch fresh!")
            
    # 3. Print helpful confirmation
    print("\n[3/3] Clear state confirmation:")
    print("      - Persistent database ('claimed_games.json') remains intact.")
    print("      - To wipe the database too, run: POST to http://127.0.0.1:8000/reset")
    print("\n=============================================")
    print("   Reset process complete! System is fresh.  ")
    print("=============================================\n")

if __name__ == "__main__":
    main()
