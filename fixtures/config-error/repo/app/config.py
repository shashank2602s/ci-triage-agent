import json
from pathlib import Path


def load_settings(path=None):
    path = Path(path) if path else Path(__file__).resolve().parent.parent / "settings.json"
    with open(path, encoding="utf-8") as fh:
        data = json.load(fh)
    return {"retries": data["retries"], "timeout": data["timeout_seconds"]}
