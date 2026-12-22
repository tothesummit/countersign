"""Where Countersign keeps its files. Nothing credential-shaped is ever written here."""
import os
from pathlib import Path


def home() -> Path:
    """COUNTERSIGN_HOME, else ~/.countersign. Demo mode points this at its own folder."""
    p = Path(os.environ.get("COUNTERSIGN_HOME") or Path.home() / ".countersign")
    p.mkdir(parents=True, exist_ok=True)
    return p


def rules_file() -> Path:
    return home() / "rules.yaml"


def journal_file() -> Path:
    return home() / "journal.jsonl"


def agents_file() -> Path:
    return home() / "agents.json"


def alerts_file() -> Path:
    return home() / "alerts.json"


def watchlists_file() -> Path:
    return home() / "watchlists.json"


def library_file() -> Path:
    """The user's own studies and columns."""
    return home() / "library.json"
