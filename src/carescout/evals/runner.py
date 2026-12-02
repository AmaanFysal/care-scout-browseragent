"""Runs the agent over the goal set, grades each run and writes a summary."""

import json
from collections import Counter
from datetime import datetime
from pathlib import Path

from ..agent import API_ERROR_PREFIX, Agent
from ..config import Settings
from ..models import RunResult
from .cqc_api import CQCClient
from .geo import town_centre
from .scoring import Goal, TaskScore, score_task

GOALS_FILE = Path("evals/goals.json")
RESULTS_DIR = Path("evals/results")


def load_goals(path: Path = GOALS_FILE) -> list[Goal]:
    return [Goal.model_validate(g) for g in json.loads(path.read_text())]


def grade(goal: Goal, result: RunResult, cqc: CQCClient) -> TaskScore:
    truths = {h.location_id: cqc.location(h.location_id) for h in result.homes}
    return score_task(goal, result, truths, town_centre(goal.spec.town))


def run_eval(goal_ids: list[str] | None = None, settings: Settings | None = None) -> Path:
    # Create the API client first so a missing key fails before any tokens are spent.
    cqc = CQCClient()
    goals = [g for g in load_goals() if not goal_ids or g.id in goal_ids]
    out = RESULTS_DIR / datetime.now().strftime("%Y%m%d-%H%M%S")
    out.mkdir(parents=True)

    scores = []
    stopped: str | None = None
    for i, goal in enumerate(goals):
        print(f"[{goal.id}] {goal.goal}")
        result = Agent(settings).run(goal.goal)
        if result.reason.startswith(API_ERROR_PREFIX):
            # Not the agent's failure: stop, and leave this goal out of the scores.
            not_run = [g.id for g in goals[i:]]
            stopped = f"{result.reason[:200]}\n\nNot run: {', '.join(not_run)}"
            print(f"  -> stopped: {result.reason[:200]}")
            break
        score = grade(goal, result, cqc)
        scores.append({"score": score.model_dump(mode="json"), "run_dir": result.run_dir})
        print(
            f"  -> success={score.success} valid={score.valid}/{score.required} "
            f"steps={score.steps} reason={score.failure_reason}"
        )
        (out / "results.json").write_text(json.dumps(scores, indent=2))

    (out / "summary.md").write_text(
        summarise([TaskScore(**s["score"]) for s in scores], stopped=stopped)
    )
    return out


def regrade(run_dir: Path, goal_id: str) -> TaskScore:
    """Grade a saved run again without re-running the agent."""
    goal = next(g for g in load_goals() if g.id == goal_id)
    result = RunResult.model_validate_json((run_dir / "result.json").read_text())
    return grade(goal, result, CQCClient())


def summarise(scores: list[TaskScore], stopped: str | None = None) -> str:
    note = f"\n## Stopped early\n\n{stopped}\n" if stopped else ""
    n = len(scores)
    if n == 0:
        return "No goals were run.\n" + note
    accs = [s.field_accuracy for s in scores if s.field_accuracy is not None]
    failures = Counter(s.failure_reason for s in scores if not s.success)
    lines = [
        "# CareScout eval",
        "",
        f"- Goals: {n}",
        f"- Task success rate: {sum(s.success for s in scores) / n:.0%}",
        f"- Field accuracy: {sum(accs) / len(accs):.0%}" if accs else "- Field accuracy: n/a",
        f"- Average steps: {sum(s.steps for s in scores) / n:.1f}",
        f"- Average time: {sum(s.elapsed_s for s in scores) / n:.0f}s",
        (
            f"- Average tokens in/out: {sum(s.input_tokens for s in scores) // n:,} / "
            f"{sum(s.output_tokens for s in scores) // n:,}"
        ),
        "",
        "## Failure reasons",
        "",
    ]
    lines += [f"- {reason}: {count}" for reason, count in failures.most_common()] or ["- none"]
    lines += [
        "",
        "## Per goal",
        "",
        "| Goal | Success | Valid / required | Returned | Field accuracy | Steps | Time (s) | Failure |",
        "|---|---|---|---|---|---|---|---|",
    ]
    for s in scores:
        acc = f"{s.field_accuracy:.0%}" if s.field_accuracy is not None else "n/a"
        lines.append(
            f"| {s.goal_id} | {'yes' if s.success else 'no'} | {s.valid}/{s.required} | "
            f"{s.returned} | {acc} | {s.steps} | {s.elapsed_s:.0f} | {s.failure_reason or ''} |"
        )
    return "\n".join(lines) + "\n" + note
