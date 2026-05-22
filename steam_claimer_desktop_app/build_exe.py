import os
import sys
import subprocess

def build():
    print("=== Steam Auto-Claimer Executable Builder ===")
    
    # 1. Ensure pyinstaller is installed
    try:
        import PyInstaller
        print("PyInstaller is already installed.")
    except ImportError:
        print("PyInstaller not found. Installing via pip...")
        subprocess.check_call([sys.executable, "-m", "pip", "install", "pyinstaller"])
    
    # 2. Check if PyQt6 and Playwright are installed
    try:
        import PyQt6
        print("PyQt6 is installed.")
    except ImportError:
        print("PyQt6 not found. Installing via pip...")
        subprocess.check_call([sys.executable, "-m", "pip", "install", "PyQt6"])
        
    try:
        import playwright
        print("Playwright is installed.")
    except ImportError:
        print("Playwright not found. Installing via pip...")
        subprocess.check_call([sys.executable, "-m", "pip", "install", "playwright"])
        
    try:
        import httpx
        print("httpx is installed.")
    except ImportError:
        print("httpx not found. Installing via pip...")
        subprocess.check_call([sys.executable, "-m", "pip", "install", "httpx"])

    # 3. Build command
    cmd = [
        "pyinstaller",
        "--clean",
        "--onefile",
        "--noconsole",
        "--name=SteamAutoClaimer",
        "--hidden-import=playwright",
        "--hidden-import=PyQt6",
        "--hidden-import=httpx",
        "gui.py"
    ]
    
    print(f"Running build command: {' '.join(cmd)}")
    try:
        subprocess.check_call(cmd)
        print("\n==============================================")
        print("Build Succeeded!")
        print("The standalone executable is located in the 'dist' directory:")
        print(f" -> {os.path.abspath(os.path.join('dist', 'SteamAutoClaimer.exe'))}")
        print("==============================================")
    except subprocess.CalledProcessError as e:
        print(f"\nBuild failed with exit code: {e.returncode}")
        sys.exit(e.returncode)

if __name__ == "__main__":
    build()
