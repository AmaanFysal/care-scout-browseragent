"""Runs the real agent loop and browser against fixture pages, with a scripted
stand-in for the Claude API. No network or API key needed."""

import json
import re
from types import SimpleNamespace

from carescout.agent import Agent


def latest_observation(messages) -> str:
    content = messages[-1]["content"]
    block = content[0]
    if block.get("type") == "tool_result":
        block = block["content"][0]
    return block["text"]


def tool_call(name, args, n):
    return SimpleNamespace(
        content=[
            SimpleNamespace(type="thinking", thinking=f"thinking about step {n}"),
            SimpleNamespace(type="tool_use", id=f"tu_{n}", name=name, input=args),
        ],
        stop_reason="tool_use",
        usage=SimpleNamespace(
            input_tokens=100,
            output_tokens=20,
            cache_read_input_tokens=0,
            cache_creation_input_tokens=0,
        ),
    )


class ScriptedClient:
    """Plays the model: opens the first profile, records it, then finishes."""

    def __init__(self, plan):
        self.plan = plan
        self.calls = []
        self.beta = SimpleNamespace(messages=SimpleNamespace(create=self.create))

    def create(self, **kwargs):
        self.calls.append(kwargs)
        n = len(self.calls)
        return tool_call(*self.plan(n, latest_observation(kwargs["messages"])), n)


HOME = {
    "name": "Rosslyn Residential Care",
    "address": "6-8 Rosslyn Road, Watford, Hertfordshire, WD18 0JY",
    "overall_rating": "Good",
    "report_published": "2019-02-22",
    "distance_miles": 0.3,
    "profile_url": "/location/1-116838486",
}


def happy_path(n, obs):
    if n == 1:
        ref = int(re.search(r'\[(\d+)\] link "Full details"', obs).group(1))
        return "click", {"ref": ref}
    if n == 2:
        assert "Report published" in obs
        return "extract", HOME
    return "done", {"status": "complete", "reason": "Found 1 home."}


def test_agent_happy_path(local_settings):
    client = ScriptedClient(happy_path)
    steps = []
    result = Agent(local_settings, client=client, on_step=steps.append).run("Find 1 Good home")

    assert result.status == "complete"
    assert [h.profile_url for h in result.homes] == ["https://www.cqc.org.uk/location/1-116838486"]
    assert result.steps == 3
    assert [s.action for s in steps] == ["click", "extract", "done"]
    assert steps[0].thinking == "thinking about step 1"

    # The first observation carried the goal and the cookie notice.
    first = client.calls[0]["messages"][0]["content"][0]["text"]
    assert "GOAL: Find 1 Good home" in first and "Cookie banner dismissed" in first
    # Request shape: adaptive thinking, one action per turn, strict tools.
    req = client.calls[0]
    assert req["thinking"]["type"] == "adaptive"
    assert req["tool_choice"]["disable_parallel_tool_use"] is True
    assert all(t["strict"] for t in req["tools"])

    run_dir = local_settings.runs_dir.iterdir().__next__()
    assert len((run_dir / "steps.jsonl").read_text().splitlines()) == 3
    assert json.loads((run_dir / "result.json").read_text())["status"] == "complete"
    assert (run_dir / "step_001.jpg").exists()


def test_invalid_extract_is_reported_back_as_error(local_settings):
    def plan(n, obs):
        if n == 1:
            return "extract", {**HOME, "profile_url": "https://example.com/x"}
        assert "Not recorded" in obs
        return "done", {"status": "incomplete", "reason": "gave up"}

    result = Agent(local_settings, client=ScriptedClient(plan)).run("goal")
    assert result.homes == [] and result.status == "incomplete"


def test_repeated_action_warns_then_aborts(local_settings):
    seen = []

    def plan(n, obs):
        seen.append("Loop detected" in obs)
        return "scroll", {"direction": "down"}

    result = Agent(local_settings, client=ScriptedClient(plan)).run("goal")
    assert result.status == "incomplete" and "loop" in result.reason.lower()
    assert result.steps == 5
    assert any(seen)


def test_step_limit_returns_partial_results(local_settings):
    local_settings.max_steps = 2

    def plan(n, obs):
        return ("extract", HOME) if n == 1 else ("scroll", {"direction": "down"})

    result = Agent(local_settings, client=ScriptedClient(plan)).run("goal")
    assert result.status == "incomplete" and "Step limit" in result.reason
    assert len(result.homes) == 1


def test_api_error_ends_run_and_keeps_partial_results(local_settings):
    import anthropic
    import httpx2

    class FailingClient(ScriptedClient):
        def create(self, **kwargs):
            if self.calls:
                request = httpx2.Request("POST", "https://api.anthropic.com/v1/messages")
                raise anthropic.APIConnectionError(request=request)
            return super().create(**kwargs)

    result = Agent(local_settings, client=FailingClient(lambda n, obs: ("extract", HOME))).run("g")
    assert result.status == "incomplete" and "Claude API error" in result.reason
    assert len(result.homes) == 1 and result.steps == 1
    assert (local_settings.runs_dir.iterdir().__next__() / "result.json").exists()
