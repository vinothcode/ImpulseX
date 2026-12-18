from pathlib import Path
import runpy, sys, zipfile

root = Path(__file__).resolve().parent
bundle = root / "streamlit_source.zip"
runtime = root / ".streamlit_runtime"
with zipfile.ZipFile(bundle) as archive:
    archive.extractall(runtime)
sys.path.insert(0, str(runtime))
runpy.run_path(str(runtime / "streamlit_app.py"), run_name="__main__")
