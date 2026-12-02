from pathlib import Path

import pytest

from carescout.config import Settings

FIXTURES = Path(__file__).parent / "fixtures"


@pytest.fixture
def local_settings(tmp_path) -> Settings:
    """Settings that point the browser at local fixture pages, with no delays."""
    return Settings(
        start_url=(FIXTURES / "search.html").as_uri(),
        allowed_hosts=None,
        action_delay_s=0,
        runs_dir=tmp_path / "runs",
        max_steps=10,
    )
