from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
PLUGIN = ROOT / "plugins" / "local-tasks"
sys.path.insert(0, str(PLUGIN))
