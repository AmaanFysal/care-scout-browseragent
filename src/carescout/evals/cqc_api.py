"""CQC Syndication API client. Used only to grade the agent, never by the agent.

Get a free key from api-portal.service.cqc.org.uk (subscribe to the Syndication
product). The current API (api.service.cqc.org.uk) authenticates with the
subscription key header and rejects the old `partnerCode` query parameter.
"""

import json
import os
from datetime import date
from pathlib import Path

import httpx
from pydantic import BaseModel

DEFAULT_BASE = "https://api.service.cqc.org.uk/public/v1"


class LocationTruth(BaseModel):
    location_id: str
    name: str
    registration_status: str | None
    is_care_home: bool
    overall_rating: str | None
    report_date: date | None
    last_inspection: date | None
    latitude: float | None
    longitude: float | None
    service_types: list[str]
    specialisms: list[str]


class CQCClient:
    def __init__(
        self,
        api_key: str | None = None,
        base_url: str | None = None,
        cache_dir: Path = Path("evals/cache"),
    ):
        self.api_key = api_key or os.getenv("CQC_API_KEY")
        self.base_url = (base_url or os.getenv("CQC_API_BASE", DEFAULT_BASE)).rstrip("/")
        if not self.api_key:
            raise RuntimeError("Set CQC_API_KEY to grade runs against the CQC API.")
        # Ratings change daily, so the cache is per day.
        self.cache_dir = cache_dir / date.today().isoformat()
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        self._http = httpx.Client(
            timeout=30,
            headers={"Ocp-Apim-Subscription-Key": self.api_key},
        )

    def location_raw(self, location_id: str) -> dict | None:
        cached = self.cache_dir / f"{location_id}.json"
        if cached.exists():
            data = json.loads(cached.read_text())
            return data or None
        resp = self._http.get(f"{self.base_url}/locations/{location_id}")
        if resp.status_code == 404:
            cached.write_text("{}")
            return None
        resp.raise_for_status()
        data = resp.json()
        cached.write_text(json.dumps(data))
        return data

    def location(self, location_id: str) -> LocationTruth | None:
        raw = self.location_raw(location_id)
        return parse_location(raw) if raw else None


def parse_location(raw: dict) -> LocationTruth:
    rating, report_date = current_rating(raw)
    return LocationTruth(
        location_id=raw["locationId"],
        name=raw.get("name", ""),
        registration_status=raw.get("registrationStatus"),
        is_care_home=str(raw.get("careHome", "")).upper() == "Y",
        overall_rating=rating,
        report_date=report_date,
        last_inspection=_date((raw.get("lastInspection") or {}).get("date")),
        latitude=_float(raw.get("onspdLatitude")),
        longitude=_float(raw.get("onspdLongitude")),
        # "description" holds "Care home service with/without nursing"; "name" is shorter.
        service_types=[
            t.get("description") or t.get("name", "") for t in raw.get("gacServiceTypes") or []
        ],
        specialisms=[s.get("name", "") for s in raw.get("specialisms") or []],
    )


def current_rating(raw: dict) -> tuple[str | None, date | None]:
    """The overall rating and 'Report published' date, as the profile page shows them.

    Ratings live in two places:
    - `currentRatings.overall`: inspections under the older framework.
    - `assessment[].ratings.asgRatings[]`: assessments under the newer single
      assessment framework, where `currentRatings` is usually null.
    The newest of the two wins. The published date is the latest of `lastReport`
    and any assessment, because a later report can leave the rating unchanged.
    """
    candidates: list[tuple[date, str]] = []
    published: list[date] = []

    overall = (raw.get("currentRatings") or {}).get("overall") or {}
    if overall.get("rating") and _date(overall.get("reportDate")):
        candidates.append((_date(overall["reportDate"]), overall["rating"]))

    for plan in raw.get("assessment") or []:
        when = _date(plan.get("assessmentPlanPublishedDateTime"))
        for asg in (plan.get("ratings") or {}).get("asgRatings") or []:
            if asg.get("status") == "Current" and asg.get("rating") and when:
                candidates.append((when, asg["rating"]))
                published.append(when)

    last_report = _date((raw.get("lastReport") or {}).get("publicationDate"))
    published += [d for d in (last_report, *(c[0] for c in candidates)) if d]

    rating = max(candidates)[1] if candidates else overall.get("rating")
    return _rating(rating), max(published) if published else None


def _rating(value: str | None) -> str | None:
    """The two frameworks capitalise differently ("Requires Improvement"); use the site's form."""
    return value[:1].upper() + value[1:].lower() if value else None


def _date(value: str | None) -> date | None:
    return date.fromisoformat(value[:10]) if value else None


def _float(value) -> float | None:
    try:
        return float(value)
    except (TypeError, ValueError):
        return None
