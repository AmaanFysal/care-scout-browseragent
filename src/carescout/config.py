"""Runtime settings, read from the environment (and a local .env file)."""

import os
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv

load_dotenv()

START_URL = "https://www.cqc.org.uk/care-services"
CQC_HOSTS = ("www.cqc.org.uk", "cqc.org.uk")


def _flag(name: str, default: str) -> bool:
    return os.getenv(name, default).strip().lower() in ("1", "true", "yes")


@dataclass
class Settings:
    model: str = "claude-opus-5-5"
    effort: str = "medium"
    max_steps: int = 60
    # Pause after every browser action. Keeps load on the CQC site low.
    action_delay_s: float = 1.5
    headless: bool = True
    # Send a screenshot to the model with each observation (costs more tokens).
    screenshots_to_model: bool = False
    runs_dir: Path = Path("runs")
    start_url: str = START_URL
    # None disables the host allowlist (used by tests with local fixture pages).
    allowed_hosts: tuple[str, ...] | None = CQC_HOSTS

    @classmethod
    def from_env(cls) -> "Settings":
        # Re-read .env each time, so a long-running process (the Streamlit app)
        # picks up keys added after it started.
        load_dotenv()
        return cls(
            model=os.getenv("CARESCOUT_MODEL", cls.model),
            effort=os.getenv("CARESCOUT_EFFORT", cls.effort),
            max_steps=int(os.getenv("CARESCOUT_MAX_STEPS", cls.max_steps)),
            action_delay_s=float(os.getenv("CARESCOUT_ACTION_DELAY", cls.action_delay_s)),
            headless=_flag("CARESCOUT_HEADLESS", "1"),
            screenshots_to_model=_flag("CARESCOUT_SCREENSHOTS_TO_MODEL", "0"),
            runs_dir=Path(os.getenv("CARESCOUT_RUNS_DIR", "runs")),
        )
