"""The observe, think, act, check loop.

The loop is written directly on the Messages API so every guardrail is visible:
cookie banners, element-not-found recovery, loop detection, host allowlist,
blocked pages and the step limit.
"""

import base64
import json
import re
import time
from collections.abc import Callable
from datetime import datetime
from pathlib import Path
from typing import Any

import anthropic
from pydantic import ValidationError

from .browser import ActionError, Browser, Observation
from .config import Settings
from .guardrails import LoopDetector
from .models import CareHome, Rejection, RunResult, StepRecord, Usage
from .prompts import SYSTEM_PROMPT
from .tools import BROWSER_ACTIONS, TOOLS

BETAS = ["context-management-2025-06-27", "server-side-fallback-2026-07-01"]

# Old observations are the bulk of the context. Once the conversation passes the
# trigger, the API clears all but the most recent tool results. The scratchpad
# in each new observation keeps the agent's progress visible after clearing.
CONTEXT_MANAGEMENT = {
    "edits": [
        {
            "type": "clear_tool_uses_20250919",
            "trigger": {"type": "input_tokens", "value": 60_000},
            "keep": {"type": "tool_uses", "value": 6},
        }
    ]
}

# Prefix of RunResult.reason when the Claude API fails (credits, limits, outages).
API_ERROR_PREFIX = "Claude API error"

# Stop after this many consecutive 403 pages.
MAX_BLOCKED = 2


class Scratchpad:
    def __init__(self) -> None:
        self.homes: list[CareHome] = []
        self.rejections: list[Rejection] = []

    def add_home(self, home: CareHome) -> str:
        if any(h.profile_url == home.profile_url for h in self.homes):
            return f"{home.name} is already recorded; not added again."
        self.homes.append(home)
        return f"Recorded {home.name}. {len(self.homes)} home(s) recorded so far."

    def render(self) -> str:
        lines = [f"SCRATCHPAD: {len(self.homes)} recorded, {len(self.rejections)} skipped."]
        lines += [f"- recorded: {h.name} ({h.overall_rating}, {h.profile_url})" for h in self.homes]
        lines += [f"- skipped: {r.name}: {r.reason}" for r in self.rejections[-10:]]
        return "\n".join(lines)


class Agent:
    def __init__(
        self,
        settings: Settings | None = None,
        client: Any = None,
        on_step: Callable[[StepRecord], None] | None = None,
    ):
        self.settings = settings or Settings.from_env()
        self.client = client or anthropic.Anthropic()
        self.on_step = on_step
        self.run_dir: Path | None = None

    # ---- public ----------------------------------------------------------

    def run(self, goal: str) -> RunResult:
        s = self.settings
        started = time.monotonic()
        run_dir = self.run_dir = _new_run_dir(s.runs_dir, goal)
        pad = Scratchpad()
        loops = LoopDetector()
        usage = Usage()
        steps_log = (run_dir / "steps.jsonl").open("w")
        status, reason, step = "incomplete", "", 0

        try:
            with Browser(s) as browser:
                browser.goto(s.start_url)
                obs = browser.observe()
                shot = browser.screenshot(run_dir / "step_000.jpg")
                intro = f"GOAL: {goal}\n\nThe browser is open on the start page."
                messages: list[dict] = [
                    {"role": "user", "content": self._observation_blocks(intro, obs, pad, shot)}
                ]
                blocked_streak = 1 if obs.blocked else 0

                while True:
                    if step >= s.max_steps:
                        reason = f"Step limit of {s.max_steps} reached."
                        break
                    step += 1
                    t0 = time.monotonic()
                    try:
                        response = self._call_model(messages)
                    except anthropic.APIError as e:
                        # The SDK has already retried rate limits and server errors.
                        # Stop here but keep the homes found so far.
                        step -= 1
                        reason = f"{API_ERROR_PREFIX}: {getattr(e, 'message', e)}"
                        break
                    _add_usage(usage, response.usage)
                    messages.append({"role": "assistant", "content": response.content})

                    if response.stop_reason == "refusal":
                        reason = "The model declined the request."
                        break
                    tool_use = next((b for b in response.content if b.type == "tool_use"), None)
                    if tool_use is None:
                        reason = "The agent stopped without calling done."
                        break

                    url_before = browser.page.url
                    outcome, is_error, finished = self._execute(tool_use, browser, pad)

                    obs = browser.observe()
                    if tool_use.name in BROWSER_ACTIONS:
                        verdict = loops.check(url_before, tool_use.name, tool_use.input)
                        if verdict == "warn":
                            obs.notices.append(
                                "Loop detected: you have repeated this exact action on this "
                                "page several times. Try a different element or route."
                            )
                        elif verdict == "abort":
                            finished = ("incomplete", "Stuck in a loop repeating the same action.")
                    blocked_streak = blocked_streak + 1 if obs.blocked else 0
                    if blocked_streak >= MAX_BLOCKED and not finished:
                        finished = ("incomplete", "Blocked by the CQC website (HTTP 403).")

                    shot_path = run_dir / f"step_{step:03d}.jpg"
                    shot = browser.screenshot(shot_path)
                    record = StepRecord(
                        step=step,
                        url=url_before,
                        thinking=_thinking_text(response.content),
                        action=tool_use.name,
                        action_input=dict(tool_use.input),
                        outcome=outcome,
                        is_error=is_error,
                        notices=list(obs.notices),
                        screenshot=shot_path.name,
                        input_tokens=response.usage.input_tokens,
                        output_tokens=response.usage.output_tokens,
                        cache_read_tokens=response.usage.cache_read_input_tokens or 0,
                        elapsed_s=round(time.monotonic() - t0, 2),
                    )
                    steps_log.write(record.model_dump_json() + "\n")
                    steps_log.flush()
                    if self.on_step:
                        self.on_step(record)

                    if finished:
                        status, reason = finished
                        break
                    messages.append(
                        {
                            "role": "user",
                            "content": [
                                {
                                    "type": "tool_result",
                                    "tool_use_id": tool_use.id,
                                    "is_error": is_error,
                                    "content": self._observation_blocks(outcome, obs, pad, shot),
                                }
                            ],
                        }
                    )
        finally:
            steps_log.close()

        result = RunResult(
            goal=goal,
            status=status,
            reason=reason,
            homes=pad.homes,
            rejections=pad.rejections,
            steps=step,
            elapsed_s=round(time.monotonic() - started, 1),
            usage=usage,
            model=s.model,
            run_dir=str(run_dir),
        )
        (run_dir / "result.json").write_text(result.model_dump_json(indent=2))
        return result

    # ---- internals -------------------------------------------------------

    def _call_model(self, messages: list[dict]):
        return self.client.beta.messages.create(
            model=self.settings.model,
            max_tokens=16_000,
            system=SYSTEM_PROMPT,
            tools=TOOLS,
            tool_choice={"type": "auto", "disable_parallel_tool_use": True},
            thinking={"type": "adaptive", "display": "summarized"},
            output_config={"effort": self.settings.effort},
            cache_control={"type": "ephemeral"},
            context_management=CONTEXT_MANAGEMENT,
            fallbacks="default",
            betas=BETAS,
            messages=messages,
        )

    def _execute(self, tool_use, browser: Browser, pad: Scratchpad):
        """Run one tool call. Returns (outcome text, is_error, finished or None)."""
        name, args = tool_use.name, tool_use.input
        try:
            match name:
                case "navigate":
                    return browser.goto(args["url"]), False, None
                case "click":
                    return browser.click(args["ref"]), False, None
                case "type":
                    return browser.type(args["ref"], args["text"], args["submit"]), False, None
                case "select":
                    return browser.select(args["ref"], args["option"]), False, None
                case "scroll":
                    return browser.scroll(args["direction"]), False, None
                case "back":
                    return browser.back(), False, None
                case "extract":
                    return pad.add_home(CareHome.model_validate(args)), False, None
                case "skip":
                    pad.rejections.append(Rejection.model_validate(args))
                    return f"Skipped {args['name']}.", False, None
                case "done":
                    return "Finished.", False, (args["status"], args["reason"])
                case _:
                    return f"Unknown action {name!r}.", True, None
        except ActionError as e:
            return f"{e} The page has been observed again below.", True, None
        except ValidationError as e:
            problems = "; ".join(err["msg"] for err in e.errors())
            return f"Not recorded, the values are invalid: {problems}", True, None

    def _observation_blocks(
        self, outcome: str, obs: Observation, pad: Scratchpad, shot: bytes
    ) -> list[dict]:
        text = f"{outcome}\n\n{pad.render()}\n\n{obs.render()}"
        blocks: list[dict] = [{"type": "text", "text": text}]
        if self.settings.screenshots_to_model:
            blocks.append(
                {
                    "type": "image",
                    "source": {
                        "type": "base64",
                        "media_type": "image/jpeg",
                        "data": base64.standard_b64encode(shot).decode(),
                    },
                }
            )
        return blocks


def _thinking_text(content) -> str:
    return "\n".join(b.thinking for b in content if b.type == "thinking" and b.thinking).strip()


def _add_usage(total: Usage, u) -> None:
    total.input_tokens += u.input_tokens
    total.output_tokens += u.output_tokens
    total.cache_read_tokens += u.cache_read_input_tokens or 0
    total.cache_write_tokens += u.cache_creation_input_tokens or 0


def _new_run_dir(root: Path, goal: str) -> Path:
    slug = re.sub(r"[^a-z0-9]+", "-", goal.lower()).strip("-")[:40]
    path = root / f"{datetime.now():%Y%m%d-%H%M%S}-{slug}"
    path.mkdir(parents=True, exist_ok=True)
    (path / "goal.json").write_text(json.dumps({"goal": goal}))
    return path
