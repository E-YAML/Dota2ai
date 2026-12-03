"""Launch the Dota 2 AI Assistant web chat."""
import subprocess
import sys

from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent

if __name__ == "__main__":
    subprocess.run(
        [sys.executable, "-m", "streamlit", "run", "src/interfaces/web_chat.py",
         "--server.headless", "true"],
        cwd=str(BASE_DIR)
    )
