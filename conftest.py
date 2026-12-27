import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path[:0] = [str(ROOT / "engine"), str(ROOT / "research-center")]
# Tests assume the free limit; a value already in the environment wins over the developer's .env.
os.environ["GEMINI_DAILY_LIMIT"] = "20"
