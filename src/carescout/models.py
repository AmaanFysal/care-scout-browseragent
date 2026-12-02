"""Data shapes shared by the agent, the UI and the eval harness."""

import re
from datetime import date
from typing import Literal

from pydantic import BaseModel, Field, field_validator

Rating = Literal["Outstanding", "Good", "Requires improvement", "Inadequate", "Not rated"]

CQC_ORIGIN = "https://www.cqc.org.uk"
PROFILE_URL_RE = re.compile(r"^https://www\.cqc\.org\.uk/location/(1-\d+)$")


class CareHome(BaseModel):
    """One care home the agent has verified against the goal."""

    name: str
    address: str
    overall_rating: Rating
    # The profile page shows "Report published", not an inspection date.
    report_published: date | None = None
    distance_miles: float | None = None
    profile_url: str

    @field_validator("profile_url")
    @classmethod
    def normalise_profile_url(cls, v: str) -> str:
        v = v.strip()
        if v.startswith("/"):
            v = CQC_ORIGIN + v
        v = v.split("?")[0].split("#")[0].rstrip("/")
        v = v.replace("https://cqc.org.uk/", f"{CQC_ORIGIN}/")
        if not PROFILE_URL_RE.match(v):
            raise ValueError(f"not a CQC location profile URL: {v!r}")
        return v

    @property
    def location_id(self) -> str:
        match = PROFILE_URL_RE.match(self.profile_url)
        assert match
        return match.group(1)


class Rejection(BaseModel):
    """A candidate the agent looked at and skipped, with the reason."""

    name: str
    profile_url: str | None = None
    reason: str


class StepRecord(BaseModel):
    """One turn of the observe, think, act loop, saved for replay."""

    step: int
    url: str
    thinking: str = ""
    action: str
    action_input: dict
    outcome: str
    is_error: bool = False
    notices: list[str] = Field(default_factory=list)
    screenshot: str | None = None
    input_tokens: int = 0
    output_tokens: int = 0
    cache_read_tokens: int = 0
    elapsed_s: float = 0.0


class Usage(BaseModel):
    input_tokens: int = 0
    output_tokens: int = 0
    cache_read_tokens: int = 0
    cache_write_tokens: int = 0


class RunResult(BaseModel):
    goal: str
    status: Literal["complete", "incomplete"]
    reason: str
    homes: list[CareHome]
    rejections: list[Rejection]
    steps: int
    elapsed_s: float
    usage: Usage
    model: str
    run_dir: str | None = None
