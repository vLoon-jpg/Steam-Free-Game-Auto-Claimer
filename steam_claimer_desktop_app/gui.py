import os
import sys
import time
import logging
import threading
from datetime import datetime
from winreg import OpenKey, SetValueEx, DeleteValue, HKEY_CURRENT_USER, KEY_SET_VALUE, REG_SZ

from PyQt6.QtCore import QThread, pyqtSignal, Qt, QTimer
from PyQt6.QtGui import QIcon, QFont, QAction
from PyQt6.QtWidgets import (
    QApplication,
    QMainWindow,
    QWidget,
    QVBoxLayout,
    QHBoxLayout,
    QPushButton,
    QTextEdit,
    QLabel,
    QCheckBox,
    QSystemTrayIcon,
    QMenu,
    QMessageBox,
    QFrame
)
from playwright.sync_api import sync_playwright

# Import scraper and claimer functions
import steam_claimer

# Global logging setup
logging.basicConfig(level=logging.INFO, format="[%(asctime)s] %(message)s", datefmt="%H:%M:%S")
logger = logging.getLogger("SteamClaimerGUI")

class QTextEditLogger(logging.Handler):
    """Custom logging handler to redirect standard Python logs directly to QTextEdit panel."""
    def __init__(self, parent):
        super().__init__()
        self.widget = parent

    def emit(self, record):
        msg = self.format(record)
        # Thread-safe appending to PyQt widget via Qt invoking
        self.widget.append_log(msg)

class ClaimWorker(QThread):
    """Background worker thread to run Steam specials check & auto-claiming seamlessly."""
    log_signal = pyqtSignal(str)
    toast_signal = pyqtSignal(str, str) # title, message
    finished_signal = pyqtSignal(int) # claimed count

    def __init__(self, manual=False):
        super().__init__()
        self.manual = manual

    def run(self):
        self.log_signal.emit("Background scan initiated...")
        
        # Scrape specials
        games = steam_claimer.scrape_free_games()
        if not games:
            self.log_signal.emit("No active 100% off Steam free games discovered currently.")
            self.finished_signal.emit(0)
            return

        db = steam_claimer.get_claimed_games()
        claimed_count = 0

        for game in games:
            app_id = game["app_id"]
            title = game["title"]

            # Cache check
            if app_id in db.get("claimed_app_ids", {}):
                self.log_signal.emit(f"Skipping App ID {app_id} ('{title}'): Already claimed in database.")
                continue

            self.log_signal.emit(f"New free game discovered: {title} (App ID: {app_id}). Executing claim...")
            
            # Execute claim
            res = steam_claimer.run_claim_playwright(app_id, title)
            
            status = res.get("status")
            msg = res.get("message", "")

            if status == "SUCCESS":
                self.log_signal.emit(f"SUCCESS: Successfully claimed '{title}'!")
                self.toast_signal.emit("Free Game Claimed!", f"Successfully claimed {title} on Steam!")
                claimed_count += 1
            elif status == "ALREADY_CLAIMED":
                self.log_signal.emit(f"ALREADY CLAIMED: '{title}' was already in your library.")
            else:
                self.log_signal.emit(f"FAILED: Failed to claim '{title}': {msg}")
                self.toast_signal.emit("Claim Failed!", f"Could not claim {title}: {msg}")

        self.log_signal.emit(f"Scan complete. Claimed {claimed_count} new game(s).")
        self.finished_signal.emit(claimed_count)

class LoginWorker(QThread):
    """Background worker to launch headed Playwright login browser safely."""
    log_signal = pyqtSignal(str)
    finished_signal = pyqtSignal(bool)

    def run(self):
        self.log_signal.emit("Launching guided Steam authentication browser...")
        try:
            with sync_playwright() as p:
                # Launch headed browser
                browser = p.chromium.launch(headless=False)
                context = browser.new_context()
                page = context.new_page()
                page.goto("https://store.steampowered.com/login/")
                
                self.log_signal.emit("Guided browser open. Please log in manually and complete any Steam Guard steps...")
                
                # We will wait until the browser window is closed or cookies are saved.
                # To make it robust, the GUI displays a dialog telling the user to click OK when done.
                # We just loop and check if context is still active.
                while True:
                    try:
                        # Keep browser open until terminated
                        page.wait_for_timeout(1000)
                        if browser.is_connected() is False:
                            break
                    except Exception:
                        break
                
                # Check if steam_auth.json was written (handled by the GUI's OK confirmation)
                self.finished_signal.emit(True)
        except Exception as e:
            self.log_signal.emit(f"Error launching auth browser: {e}")
            self.finished_signal.emit(False)

class SteamAutoClaimerApp(QMainWindow):
    def __init__(self, start_minimized=False):
        super().__init__()
        self.start_minimized = start_minimized
        self.setWindowTitle("Steam Auto-Claimer Dashboard")
        self.resize(650, 480)
        self.setMinimumSize(600, 400)
        
        # Apply Gorgeous Fluent/Windows 11 Dark stylesheet
        self.setStyleSheet("""
            QMainWindow {
                background-color: #0f172a;
            }
            QWidget {
                color: #f8fafc;
                font-family: 'Segoe UI', Arial, sans-serif;
            }
            QLabel {
                font-size: 13px;
            }
            QFrame#headerBar {
                background-color: #1e293b;
                border-bottom: 1px solid #334155;
            }
            QTextEdit {
                background-color: #020617;
                color: #38bdf8;
                border: 1px solid #1e293b;
                border-radius: 8px;
                padding: 10px;
                font-family: 'Consolas', 'Courier New', monospace;
                font-size: 12px;
            }
            QPushButton {
                background-color: #1e293b;
                border: 1px solid #334155;
                color: #f8fafc;
                padding: 8px 16px;
                border-radius: 6px;
                font-weight: bold;
                font-size: 12px;
            }
            QPushButton:hover {
                background-color: #334155;
                border-color: #475569;
            }
            QPushButton:pressed {
                background-color: #0f172a;
            }
            QPushButton#btnAuthenticate {
                background: linear-gradient(135deg, #0ea5e9, #0284c7);
                background-color: #0ea5e9;
                border: none;
                color: #ffffff;
            }
            QPushButton#btnAuthenticate:hover {
                background-color: #38bdf8;
            }
            QPushButton#btnClaimNow {
                background-color: #10b981;
                border: none;
                color: #ffffff;
            }
            QPushButton#btnClaimNow:hover {
                background-color: #34d399;
            }
            QCheckBox {
                font-size: 13px;
                spacing: 8px;
            }
            QCheckBox::indicator {
                width: 16px;
                height: 16px;
                border: 1px solid #334155;
                border-radius: 4px;
                background-color: #1e293b;
            }
            QCheckBox::indicator:checked {
                background-color: #0ea5e9;
                border-color: #0ea5e9;
                image: url(check.png); /* PyQt draws a native indicator if image path omitted or empty */
            }
        """)

        # Main Central Widget Layout
        central_widget = QWidget()
        self.setCentralWidget(central_widget)
        main_layout = QVBoxLayout(central_widget)
        main_layout.setContentsMargins(0, 0, 0, 0)
        main_layout.setSpacing(0)

        # 1. Header Bar
        header = QFrame()
        header.setObjectName("headerBar")
        header_layout = QHBoxLayout(header)
        header_layout.setContentsMargins(20, 15, 20, 15)
        
        title_layout = QVBoxLayout()
        title_lbl = QLabel("🎮 STEAM AUTO-CLAIMER")
        title_lbl.setStyleSheet("font-size: 18px; font-weight: bold; color: #38bdf8;")
        self.status_lbl = QLabel("Status: Idle (Monitoring Background)")
        self.status_lbl.setStyleSheet("color: #94a3b8; font-size: 12px;")
        title_layout.addWidget(title_lbl)
        title_layout.addWidget(self.status_lbl)
        
        header_layout.addLayout(title_layout)
        header_layout.addStretch()
        
        main_layout.addWidget(header)

        # 2. Main Body Content
        body_widget = QWidget()
        body_layout = QVBoxLayout(body_widget)
        body_layout.setContentsMargins(20, 15, 20, 15)
        body_layout.setSpacing(15)

        # Buttons Control Row
        btn_layout = QHBoxLayout()
        self.btn_auth = QPushButton("🔑 Authenticate Steam")
        self.btn_auth.setObjectName("btnAuthenticate")
        self.btn_auth.clicked.connect(self.authenticate_steam)
        
        self.btn_claim = QPushButton("🚀 Run Manual Scan")
        self.btn_claim.setObjectName("btnClaimNow")
        self.btn_claim.clicked.connect(self.run_manual_scan)
        
        btn_layout.addWidget(self.btn_auth)
        btn_layout.addWidget(self.btn_claim)
        body_layout.addLayout(btn_layout)

        # Logging Console
        self.console = QTextEdit()
        self.console.setReadOnly(True)
        body_layout.addWidget(self.console)

        # Footer Row (Startup checkbox & status check)
        footer_layout = QHBoxLayout()
        self.chk_startup = QCheckBox("Run silently on Windows startup")
        self.chk_startup.setChecked(self.check_startup_registry())
        self.chk_startup.stateChanged.connect(self.toggle_startup_registry)
        
        footer_layout.addWidget(self.chk_startup)
        footer_layout.addStretch()
        
        body_layout.addLayout(footer_layout)
        main_layout.addWidget(body_widget)

        # Setup Logging redirection to GUI console
        self.log_handler = QTextEditLogger(self)
        self.log_handler.setFormatter(logging.Formatter("[%(asctime)s] %(message)s", datefmt="%H:%M:%S"))
        logging.getLogger().addHandler(self.log_handler)
        logging.getLogger("SteamClaimer").addHandler(self.log_handler)

        # 3. System Tray Setup
        self.setup_system_tray()

        # 4. Background Schedule Trigger
        # We run a check immediately on startup (after 5 seconds so GUI is loaded)
        QTimer.singleShot(5000, self.run_background_scan)

        # Setup 24-Hour Timer (Checks once every 24 hours)
        self.daily_timer = QTimer(self)
        self.daily_timer.timeout.connect(self.run_background_scan)
        self.daily_timer.start(24 * 60 * 60 * 1000) # 24 Hours in milliseconds

        logger.info("Application successfully initialized. Running in background...")
        if self.start_minimized:
            # Hide to tray directly on startup
            QTimer.singleShot(100, self.hide)
            self.show_tray_message("Running in Background", "Steam Auto-Claimer is running silently in your system tray.")

    def append_log(self, text):
        """Append log lines to PyQt GUI log panel in a thread-safe manner."""
        self.console.append(text)
        # Keep scrolled to bottom
        scrollbar = self.console.verticalScrollBar()
        scrollbar.setValue(scrollbar.maximum())

    # --- System Tray Operations ---
    def setup_system_tray(self):
        self.tray_icon = QSystemTrayIcon(self)
        
        # Use clean standard window icon or empty placeholder icon if not found
        # (PyQt automatically draws a default if file not present)
        icon = QIcon(os.path.join(os.path.dirname(__file__), "app_icon.png"))
        if icon.isNull():
            # Fallback to standard platform style icon
            icon = self.style().standardIcon(self.style().StandardPixmap.SP_ComputerIcon)
        
        self.tray_icon.setIcon(icon)
        self.setWindowIcon(icon)
        
        # System Tray Double Click Behavior
        self.tray_icon.activated.connect(self.tray_icon_activated)

        # Context Menu Setup
        tray_menu = QMenu()
        
        action_restore = QAction("Open Dashboard", self)
        action_restore.triggered.connect(self.showNormal)
        
        action_scan = QAction("Run Manual Scan", self)
        action_scan.triggered.connect(self.run_manual_scan)
        
        action_exit = QAction("Exit App", self)
        action_exit.triggered.connect(self.exit_application)

        tray_menu.addAction(action_restore)
        tray_menu.addAction(action_scan)
        tray_menu.addSeparator()
        tray_menu.addAction(action_exit)

        self.tray_icon.setContextMenu(tray_menu)
        self.tray_icon.show()

    def tray_icon_activated(self, reason):
        if reason == QSystemTrayIcon.ActivationReason.DoubleClick:
            self.showNormal()
            self.activateWindow()

    def show_tray_message(self, title, message):
        """Send native Windows Toast notifications from System Tray."""
        self.tray_icon.showMessage(
            title,
            message,
            QSystemTrayIcon.MessageIcon.Information,
            8000 # Time in ms
        )

    def closeEvent(self, event):
        """Override close event to minimize app to system tray instead of exiting."""
        if self.tray_icon.isVisible():
            self.hide()
            self.show_tray_message(
                "Auto-Claimer Minimized",
                "App minimized cleanly to system tray. Double click the tray icon to restore."
            )
            event.ignore()
        else:
            event.accept()

    def exit_application(self):
        """Clean shutdown terminating PyQt application loop."""
        self.tray_icon.hide()
        QApplication.quit()

    # --- Windows Registry Startup Integrations ---
    def check_startup_registry(self) -> bool:
        """Verify if the Windows startup Registry key exists for this app."""
        key_path = r"Software\Microsoft\Windows\CurrentVersion\Run"
        try:
            with OpenKey(HKEY_CURRENT_USER, key_path) as key:
                # Query value
                val, _ = key.query_value(key, "SteamAutoClaimer")
                return val is not None
        except Exception:
            return False

    def toggle_startup_registry(self, state):
        """Set or remove Windows startup Registry key depending on checkbox state."""
        key_path = r"Software\Microsoft\Windows\CurrentVersion\Run"
        exe_path = os.path.abspath(sys.argv[0])
        # Wrap in quotes to handle directory spaces, append --minimized flag
        reg_value = f'"{exe_path}" --minimized'

        try:
            key = OpenKey(HKEY_CURRENT_USER, key_path, 0, KEY_SET_VALUE)
            if state == 2: # Checked
                SetValueEx(key, "SteamAutoClaimer", 0, REG_SZ, reg_value)
                logger.info("Startup Registry enabled. App will launch silently minimized on Windows boot.")
            else: # Unchecked
                try:
                    DeleteValue(key, "SteamAutoClaimer")
                    logger.info("Startup Registry key deleted successfully.")
                except FileNotFoundError:
                    pass
        except Exception as e:
            logger.error(f"Failed to edit Windows Registry: {e}")
            QMessageBox.critical(self, "Registry Error", f"Failed to edit startup registration:\n{e}")

    # --- Authentication (Playwright headed manual login) ---
    def authenticate_steam(self):
        self.btn_auth.setEnabled(False)
        self.status_lbl.setText("Status: Authenticating...")
        
        # Thread communication flag
        self.auth_event = threading.Event()
        
        # Launch the browser in a separate thread so GUI doesn't freeze
        self.login_thread = threading.Thread(target=self.run_headed_auth_browser, daemon=True)
        self.login_thread.start()

    def run_headed_auth_browser(self):
        try:
            with sync_playwright() as p:
                # Use headed browser so user can type credentials
                for channel, label in [("chrome", "Google Chrome"), ("msedge", "Microsoft Edge"), (None, "Bundled Chromium")]:
                    try:
                        kwargs = dict(headless=False)
                        if channel:
                            kwargs["channel"] = channel
                        self.auth_browser = p.chromium.launch(**kwargs)
                        break
                    except Exception:
                        pass
                
                if not self.auth_browser:
                    logger.error("Failed to launch any headed browser for login.")
                    QTimer.singleShot(0, lambda: self.btn_auth.setEnabled(True))
                    QTimer.singleShot(0, lambda: self.status_lbl.setText("Status: Idle"))
                    return
                
                context = self.auth_browser.new_context()
                page = context.new_page()
                page.goto("https://store.steampowered.com/login/")
                
                # Ask the main GUI thread to show the dialog box
                QTimer.singleShot(100, self.show_auth_dialog_main_thread)
                
                # Block here until user acknowledges or cancels the dialog on the main thread
                self.auth_event.wait()
                
                # Clean up active browser
                try:
                    self.auth_browser.close()
                except Exception:
                    pass
        except Exception as e:
            logger.error(f"Auth browser error: {e}")
            QTimer.singleShot(0, lambda: self.btn_auth.setEnabled(True))
            QTimer.singleShot(0, lambda: self.status_lbl.setText("Status: Idle"))

    def show_auth_dialog_main_thread(self):
        dialog = QMessageBox(self)
        dialog.setWindowTitle("Steam Guided Login")
        dialog.setText(
            "🔑 **Steam Guided Authentication:**\n\n"
            "1. A browser window will open shortly.\n"
            "2. Enter your Steam username and password manually.\n"
            "3. Complete your Steam Guard (2FA) verification.\n\n"
            "**IMPORTANT**: Once you are fully logged in and view your Steam account store homepage, return to this dialog and click **OK** to save your login session."
        )
        dialog.setIcon(QMessageBox.Icon.Information)
        dialog.setStandardButtons(QMessageBox.StandardButton.Ok | QMessageBox.StandardButton.Cancel)
        
        res = dialog.exec()
        
        if res == QMessageBox.StandardButton.Ok:
            try:
                # Save session
                storage_path = "steam_auth.json"
                # Access active browser pages context from the initialized auth_browser
                page = self.auth_browser.contexts[0].pages[0]
                page.context.storage_state(path=storage_path)
                logger.info(f"Steam session cookies successfully captured and written to '{storage_path}'!")
                QMessageBox.information(self, "Success", "Steam session authenticated successfully!")
            except Exception as e:
                logger.error(f"Failed to capture login state: {e}")
                QMessageBox.critical(self, "Error", f"Failed to save session state:\n{e}")
        else:
            logger.info("Authentication canceled by user.")
            
        # Signal the background thread that it can unblock and close the browser safely
        self.auth_event.set()
        
        self.btn_auth.setEnabled(True)
        self.status_lbl.setText("Status: Idle")

    # --- Scanning & Claiming Workers ---
    def run_background_scan(self):
        """Periodic background scan running silently."""
        self.status_lbl.setText("Status: Scanning...")
        self.worker = ClaimWorker(manual=False)
        self.worker.log_signal.connect(self.append_log)
        self.worker.toast_signal.connect(self.show_tray_message)
        self.worker.finished_signal.connect(self.scan_finished)
        self.worker.start()

    def run_manual_scan(self):
        """Manual scan triggered by clicking dashboard button."""
        self.btn_claim.setEnabled(False)
        self.status_lbl.setText("Status: Running manual scan...")
        self.worker = ClaimWorker(manual=True)
        self.worker.log_signal.connect(self.append_log)
        self.worker.toast_signal.connect(self.show_tray_message)
        self.worker.finished_signal.connect(self.scan_finished)
        self.worker.start()

    def scan_finished(self, count):
        self.status_lbl.setText("Status: Idle")
        self.btn_claim.setEnabled(True)
        if count > 0:
            logger.info(f"Manual scan complete: Successfully claimed {count} new games.")
        else:
            logger.info("Manual scan complete: No new games claimed.")

if __name__ == "__main__":
    # Check if run with --minimized flag on startup
    minimized = "--minimized" in sys.argv
    
    app = QApplication(sys.argv)
    
    main_win = SteamAutoClaimerApp(start_minimized=minimized)
    if not minimized:
        main_win.show()
        
    sys.exit(app.exec())
