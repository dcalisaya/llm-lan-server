"""List configured models and whether their GGUF files are available locally."""

from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from src.server.config import ROOT_DIR, list_models
from src.server.files import usable_file


for name, config in list_models().items():
    path = ROOT_DIR / config["path"]
    mmproj = config.get("mmproj")
    projector_available = not mmproj or usable_file(ROOT_DIR / mmproj)
    draft_model = config.get("draft_model")
    draft_available = not draft_model or usable_file(ROOT_DIR / draft_model)
    ple_file = config.get("ple_file")
    ple_available = not ple_file or usable_file(ROOT_DIR / ple_file)
    state = (
        "available"
        if usable_file(path) and projector_available and draft_available and ple_available
        else "missing"
    )
    print(f"{name}: {config.get('alias', name)} — {state}")
