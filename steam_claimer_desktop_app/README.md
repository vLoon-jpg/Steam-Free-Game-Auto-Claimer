# 🎮 Steam Auto-Claimer Desktop App

A fully self-contained, native Windows Desktop Application that silently monitors, scrapes, and auto-claims 100% off Steam games in the background. It is designed to be lightweight, robust, and zero-configuration for your friends.

---

## 🌟 Key Features

1. **Silent Background Monitoring**: 
   - Minimizes directly into the Windows System Tray (Hidden Icons).
   - Features a custom tray menu: double-clicking restores the dashboard; context menu allows quick actions ("Open Dashboard", "Run Manual Scan", "Exit App").
2. **Daily Automated Claims**:
   - Runs a native search specials scraper once every 24 hours.
   - Requires absolutely zero external workflow orchestrators (no n8n, no webhooks, no external servers).
3. **Beautiful Fluent Dark UI**:
   - Designed with a modern, high-contrast dark theme (Windows 11 Fluent aesthetic).
   - Features a live terminal log viewer that streams all scraper and browser activity in real-time.
4. **Native Windows Toasts**:
   - Fires native Windows tray notifications on successful claims or failures, without bloated third-party libraries.
5. **Headed Manual Login Walkthrough**:
   - Clicking **Authenticate Steam** launches a guided, headed Chrome/Edge window.
   - Simply log in manually once and satisfy Steam Guard 2FA; click **OK** in the app to capture cookies securely to `steam_auth.json`.
6. **Windows Startup Registration**:
   - Features an easy-to-use toggle checkbox. When checked, registers the app under Windows Registry (`Software\Microsoft\Windows\CurrentVersion\Run`) to launch silently (`--minimized`) directly to the system tray upon Windows boot.
7. **Ultra-Portable Executable**:
   - Bundles into a standalone `.exe` using PyInstaller.
   - Employs a multi-tier headless browser runner (tries Google Chrome → Microsoft Edge → Bundled Chromium), allowing the app to run seamlessly on any machine without bundling massive webdriver binaries.

---

## 📁 Repository Structure

All desktop application code is strictly isolated inside the `steam_claimer_desktop_app/` directory:
- **[gui.py](file:///C:/Users/LENOVO/Documents/antigravity/zealous-chandrasekhar/steam_claimer_desktop_app/gui.py)**: The PyQt6 main application, startup registry manager, system tray icon controller, and logging console panel.
- **[steam_claimer.py](file:///C:/Users/LENOVO/Documents/antigravity/zealous-chandrasekhar/steam_claimer_desktop_app/steam_claimer.py)**: Scraper engine. Parses Steam search specials, runs headless Playwright claiming, manages age-gates, and writes local claims history database (`claimed_games.json`).
- **[build_exe.py](file:///C:/Users/LENOVO/Documents/antigravity/zealous-chandrasekhar/steam_claimer_desktop_app/build_exe.py)**: Compilation helper script that automatically installs dependencies and packages the application into a single double-clickable `SteamAutoClaimer.exe` using PyInstaller.

---

## 🚀 How to Run Locally

To launch the desktop app from source code, make sure you have python installed, and run:

```bash
# Navigate to the desktop app folder
cd steam_claimer_desktop_app

# Install package dependencies
pip install PyQt6 playwright httpx

# Run the app
python gui.py
```

---

## 🔑 Guided Steam Authentication

Since Steam uses strict 2FA (Steam Guard), automated browser logins can get blocked. This app makes authentication simple:
1. Click the blue **🔑 Authenticate Steam** button on the dashboard.
2. A headed browser window will open automatically.
3. Type in your credentials and complete your Steam Guard authentication code.
4. Once you are successfully logged in and can see the Steam Store homepage, return to the desktop app dialog box and click **OK**.
5. The browser closes, and the session is captured securely in `steam_auth.json`.

---

## 🛠️ How to Compile to a Single `.exe`

To package this application into a standalone portable Windows executable that you can share with friends:
1. Double-click or run the builder script:
   ```bash
   python build_exe.py
   ```
2. The builder script will automatically install `pyinstaller` and compile the PyQt6 dashboard.
3. Once completed, your standalone executable will be located under the `dist/` subdirectory:
   - `steam_claimer_desktop_app/dist/SteamAutoClaimer.exe`
4. Send this `.exe` file to your friend. They can run it directly with zero dependencies!
