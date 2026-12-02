"""Grades one agent run against CQC API ground truth.

Goals like "any 5 Good homes within 10 miles" have many right answers, so each
returned home is checked on its own rather than matched against a fixed list.
"""

import re
from typing import Literal

from pydantic import BaseModel

from ..models import CareHome, Rating, RunResult
from .cqc_api import LocationTruth
from .geo import haversine_miles

# CQC measures distance from a point we can't see, so allow some slack.
DISTANCE_TOLERANCE_MILES = 0.5


class GoalSpec(BaseModel):
    """The machine-readable version of a goal, used only for grading."""

    town: str
    radius_miles: float
    ratings: list[Rating]
    count: int
    care_home_type: Literal["nursing", "residential"] | None = None
    specialism: str | None = None


class Goal(BaseModel):
    id: str
    goal: str
    spec: GoalSpec


class HomeScore(BaseModel):
    name: str
    profile_url: str
    # Does the home meet the goal's criteria, according to the API?
    criteria: dict[str, bool]
    # Did the agent report the fields correctly, according to the API?
    fields: dict[str, bool]
    true_distance_miles: float | None
    valid: bool
    failures: list[str]


class TaskScore(BaseModel):
    goal_id: str
    success: bool
    status: str
    required: int
    returned: int
    valid: int
    field_accuracy: float | None
    steps: int
    elapsed_s: float
    input_tokens: int
    output_tokens: int
    failure_reason: str | None
    homes: list[HomeScore]


def score_home(
    home: CareHome,
    truth: LocationTruth | None,
    spec: GoalSpec,
    centre: tuple[float, float],
) -> HomeScore:
    if truth is None:
        return HomeScore(
            name=home.name,
            profile_url=home.profile_url,
            criteria={"exists": False},
            fields={},
            true_distance_miles=None,
            valid=False,
            failures=["not found in API"],
        )

    distance = None
    if truth.latitude is not None and truth.longitude is not None:
        distance = round(haversine_miles(centre, (truth.latitude, truth.longitude)), 2)

    criteria = {
        "exists": True,
        "registered": truth.registration_status in (None, "Registered"),
        "care_home": truth.is_care_home,
        "rating_meets_goal": truth.overall_rating in spec.ratings,
        "within_radius": distance is not None
        and distance <= spec.radius_miles + DISTANCE_TOLERANCE_MILES,
    }
    if spec.care_home_type:
        # API service types: "Care home service with nursing" / "... without nursing".
        wanted = "with nursing" if spec.care_home_type == "nursing" else "without nursing"
        criteria["home_type"] = any(wanted in t.lower() for t in truth.service_types)
    if spec.specialism:
        criteria["specialism"] = any(
            spec.specialism.lower() in s.lower() for s in truth.specialisms
        )

    fields = {
        "name": _same_name(home.name, truth.name),
        "overall_rating": home.overall_rating == truth.overall_rating,
    }
    # A goal may not ask for the date, so an empty date is not graded as wrong.
    if home.report_published is not None:
        fields["report_published"] = home.report_published == truth.report_date
    if home.distance_miles is not None and distance is not None:
        fields["distance_miles"] = abs(home.distance_miles - distance) <= DISTANCE_TOLERANCE_MILES

    failures = [f"fails {k}" for k, ok in criteria.items() if not ok]
    return HomeScore(
        name=home.name,
        profile_url=home.profile_url,
        criteria=criteria,
        fields=fields,
        true_distance_miles=distance,
        valid=not failures,
        failures=failures,
    )


def score_task(
    goal: Goal,
    result: RunResult,
    truths: dict[str, LocationTruth | None],
    centre: tuple[float, float],
) -> TaskScore:
    homes = [score_home(h, truths.get(h.location_id), goal.spec, centre) for h in result.homes]
    valid = sum(h.valid for h in homes)
    checks = [ok for h in homes for ok in h.fields.values()]
    # Success: enough homes, and every home returned meets the criteria.
    success = valid >= goal.spec.count and valid == len(homes)
    return TaskScore(
        goal_id=goal.id,
        success=success,
        status=result.status,
        required=goal.spec.count,
        returned=len(homes),
        valid=valid,
        field_accuracy=round(sum(checks) / len(checks), 3) if checks else None,
        steps=result.steps,
        elapsed_s=result.elapsed_s,
        input_tokens=result.usage.input_tokens + result.usage.cache_read_tokens,
        output_tokens=result.usage.output_tokens,
        failure_reason=None if success else failure_category(result, homes, goal.spec.count),
        homes=homes,
    )


def failure_category(result: RunResult, homes: list[HomeScore], required: int) -> str:
    """A short, groupable label for why a task failed."""
    reason = result.reason.lower()
    if result.status == "incomplete":
        if "step limit" in reason:
            return "step limit reached"
        if "403" in reason or "blocked" in reason:
            return "blocked by site"
        if "loop" in reason:
            return "stuck in loop"
        if "declined" in reason:
            return "model refusal"
        if "claude api error" in reason:
            return "Claude API error"
    bad = [f for h in homes for f in h.failures]
    if bad:
        return f"returned invalid home ({bad[0]})"
    if len(homes) < required:
        return "too few homes returned"
    return "other"


def _same_name(a: str, b: str) -> bool:
    a, b = _norm(a), _norm(b)
    return bool(a and b) and (a == b or a in b or b in a)


def _norm(s: str) -> str:
    return re.sub(r"[^a-z0-9]", "", s.lower())
