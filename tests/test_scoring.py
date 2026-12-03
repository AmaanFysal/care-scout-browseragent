from datetime import date

import pytest

from carescout.evals.cqc_api import LocationTruth, parse_location
from carescout.evals.geo import haversine_miles
from carescout.evals.runner import summarise
from carescout.evals.scoring import Goal, GoalSpec, score_task
from carescout.models import CareHome, RunResult, Usage

WATFORD = (51.6565, -0.3903)


def home(i: int, rating="Good", **kw) -> CareHome:
    return CareHome(
        name=f"Home {i}",
        address="Watford",
        overall_rating=rating,
        report_published=date(2024, 1, i),
        distance_miles=0.3,
        profile_url=f"https://www.cqc.org.uk/location/1-{i}",
        **kw,
    )


def truth(
    i: int, rating="Good", lat=51.66, lon=-0.39, services=("Care home service without nursing",)
):
    return LocationTruth(
        location_id=f"1-{i}",
        name=f"Home {i}",
        registration_status="Registered",
        is_care_home=True,
        overall_rating=rating,
        report_date=date(2024, 1, i),
        last_inspection=None,
        latitude=lat,
        longitude=lon,
        service_types=list(services),
        specialisms=["Dementia"],
    )


def run(homes, status="complete", reason="done") -> RunResult:
    return RunResult(
        goal="g",
        status=status,
        reason=reason,
        homes=homes,
        rejections=[],
        steps=10,
        elapsed_s=60,
        usage=Usage(),
        model="m",
    )


GOAL = Goal(
    id="g",
    goal="g",
    spec=GoalSpec(town="Watford", radius_miles=10, ratings=["Good", "Outstanding"], count=2),
)


def test_success_when_enough_valid_homes():
    s = score_task(GOAL, run([home(1), home(2)]), {"1-1": truth(1), "1-2": truth(2)}, WATFORD)
    assert s.success and s.valid == 2 and s.field_accuracy == 1.0


def test_home_outside_radius_fails_task():
    far = truth(2, lat=52.5, lon=-1.9)  # Birmingham
    s = score_task(GOAL, run([home(1), home(2)]), {"1-1": truth(1), "1-2": far}, WATFORD)
    assert not s.success
    assert s.failure_reason == "returned invalid home (fails within_radius)"


def test_wrong_rating_reported_hurts_field_accuracy_not_validity():
    s = score_task(
        GOAL,
        run([home(1, rating="Outstanding"), home(2)]),
        {"1-1": truth(1), "1-2": truth(2)},
        WATFORD,
    )
    assert s.success
    assert s.homes[0].fields["overall_rating"] is False


def test_missing_from_api_and_incomplete_runs():
    s = score_task(
        GOAL, run([home(1)], "incomplete", "Step limit of 60 reached."), {"1-1": None}, WATFORD
    )
    assert not s.success and s.failure_reason == "step limit reached"


def test_nursing_filter_does_not_match_without_nursing():
    spec = GOAL.spec.model_copy(update={"care_home_type": "nursing", "count": 1})
    goal = GOAL.model_copy(update={"spec": spec})
    s = score_task(goal, run([home(1)]), {"1-1": truth(1)}, WATFORD)
    assert s.homes[0].criteria["home_type"] is False


def test_profile_url_normalised_and_validated():
    assert home(5).location_id == "1-5"
    h = CareHome(
        name="x", address="y", overall_rating="Good", profile_url="/location/1-123?referer=search"
    )
    assert h.profile_url == "https://www.cqc.org.uk/location/1-123"
    with pytest.raises(ValueError):
        CareHome(name="x", address="y", overall_rating="Good", profile_url="https://example.com")


def test_parse_location():
    raw = {
        "locationId": "1-9",
        "name": "A Home",
        "registrationStatus": "Registered",
        "careHome": "Y",
        "onspdLatitude": 51.6,
        "onspdLongitude": -0.4,
        "currentRatings": {"overall": {"rating": "Good", "reportDate": "2023-05-04"}},
        "lastInspection": {"date": "2023-03-01"},
        "gacServiceTypes": [
            {"name": "Nursing homes", "description": "Care home service with nursing"}
        ],
        "specialisms": [{"name": "Dementia"}],
    }
    t = parse_location(raw)
    assert t.is_care_home and t.report_date == date(2023, 5, 4)
    assert t.last_inspection == date(2023, 3, 1) and t.service_types[0].endswith("with nursing")


def test_haversine_known_distance():
    # Watford to central London is roughly 15 miles.
    assert 14 < haversine_miles(WATFORD, (51.5074, -0.1278)) < 17


def test_summary_renders():
    s = score_task(GOAL, run([home(1)]), {"1-1": truth(1)}, WATFORD)
    md = summarise([s])
    assert "Task success rate: 0%" in md and "too few homes returned: 1" in md


def test_rating_from_newer_assessment_framework():
    # Shape seen for Prince Michael of Kent Court: no currentRatings, rating in assessment.
    raw = {
        "locationId": "1-1",
        "currentRatings": None,
        "lastReport": {"publicationDate": "2018-12-14"},
        "assessment": [
            {
                "assessmentPlanPublishedDateTime": "2025-03-20 13:57:55",
                "ratings": {
                    "asgRatings": [{"name": "Care Homes", "rating": "Good", "status": "Current"}]
                },
            }
        ],
    }
    t = parse_location(raw)
    assert t.overall_rating == "Good" and t.report_date == date(2025, 3, 20)


def test_later_report_without_rating_change_sets_published_date():
    # Shape seen for Tremona: rating from 2019, a later 2021 report kept it.
    raw = {
        "locationId": "1-2",
        "currentRatings": {"overall": {"rating": "Outstanding", "reportDate": "2019-03-28"}},
        "lastReport": {"publicationDate": "2021-04-23"},
    }
    t = parse_location(raw)
    assert t.overall_rating == "Outstanding" and t.report_date == date(2021, 4, 23)


def test_assessment_rating_capitalisation_is_normalised():
    # Shape seen for Moorland Gardens: the newer framework writes "Requires Improvement".
    raw = {
        "locationId": "1-3",
        "currentRatings": None,
        "assessment": [
            {
                "assessmentPlanPublishedDateTime": "2026-05-18 09:04:28",
                "ratings": {
                    "asgRatings": [
                        {
                            "name": "Care Homes",
                            "rating": "Requires Improvement",
                            "status": "Current",
                        }
                    ]
                },
            }
        ],
    }
    assert parse_location(raw).overall_rating == "Requires improvement"


def test_unreported_date_is_not_graded():
    h = home(1).model_copy(update={"report_published": None})
    s = score_task(GOAL, run([h]), {"1-1": truth(1)}, WATFORD)
    assert "report_published" not in s.homes[0].fields and s.field_accuracy == 1.0


def test_api_error_is_its_own_failure_and_stops_summary():
    s = score_task(
        GOAL, run([], "incomplete", "Claude API error: credit balance too low"), {}, WATFORD
    )
    assert s.failure_reason == "Claude API error"
    md = summarise([s], stopped="credits\n\nNot run: a, b")
    assert "## Stopped early" in md and "Not run: a, b" in md
