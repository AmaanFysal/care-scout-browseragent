"""Command line entry point: `carescout run`, `carescout eval`, `carescout regrade`."""

import argparse
import json
from pathlib import Path

from .config import Settings
from .models import StepRecord


def _print_step(rec: StepRecord) -> None:
    flag = " (error)" if rec.is_error else ""
    print(f"[{rec.step:02d}] {rec.action} {json.dumps(rec.action_input)}{flag}")
    print(f"     {rec.outcome}")
    for n in rec.notices:
        print(f"     ! {n}")


def main() -> None:
    parser = argparse.ArgumentParser(prog="carescout")
    sub = parser.add_subparsers(dest="cmd", required=True)

    run = sub.add_parser("run", help="Run the agent on one goal")
    run.add_argument("goal")
    run.add_argument("--headed", action="store_true", help="Show the browser window")
    run.add_argument("--screenshots", action="store_true", help="Send screenshots to the model")
    run.add_argument("--max-steps", type=int)

    ev = sub.add_parser("eval", help="Run and grade the goal set in evals/goals.json")
    ev.add_argument("--goal", action="append", help="Only run this goal id (repeatable)")

    rg = sub.add_parser("regrade", help="Grade a saved run again")
    rg.add_argument("run_dir", type=Path)
    rg.add_argument("goal_id")

    args = parser.parse_args()
    settings = Settings.from_env()

    if args.cmd == "run":
        from .agent import Agent

        if args.headed:
            settings.headless = False
        if args.screenshots:
            settings.screenshots_to_model = True
        if args.max_steps:
            settings.max_steps = args.max_steps
        result = Agent(settings, on_step=_print_step).run(args.goal)
        print(result.model_dump_json(indent=2, include={"status", "reason", "homes", "steps"}))
        print(f"Run saved to {result.run_dir}")
    elif args.cmd == "eval":
        from .evals.runner import run_eval

        out = run_eval(args.goal, settings)
        print((out / "summary.md").read_text())
    elif args.cmd == "regrade":
        from .evals.runner import regrade

        print(regrade(args.run_dir, args.goal_id).model_dump_json(indent=2))


if __name__ == "__main__":
    main()
