from pathlib import Path
import runpy
import sys

ROOT = Path(__file__).resolve().parent
APP_FILE = ROOT / "streamlit_app.py"
CORE_FILE = ROOT / "orb_core.py"

missing = [p.name for p in (APP_FILE, CORE_FILE) if not p.is_file()]
if missing:
    raise FileNotFoundError(
        "Missing Streamlit source file(s): "
        + ", ".join(missing)
        + ". Upload streamlit_app.py and orb_core.py to the repository root."
    )

sys.path.insert(0, str(ROOT))
runpy.run_path(str(APP_FILE), run_name="__main__")
