"""Drives the Streamlit app headlessly, with the agent replaced by a stub."""

from pathlib import Path

from streamlit.testing.v1 import AppTest

from carescout.agent import Agent
from carescout.models import CareHome, RunResult, Usage

APP = str(Path(__file__).parents[1] / "app" / "streamlit_app.py")


def test_run_then_replay_same_run_renders_without_errors(tmp_path, monkeypatch):
    runs = tmp_path / "runs"
    monkeypatch.setenv("CARESCOUT_RUNS_DIR", str(runs))
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test-key")

    def fake_run(self, goal):
        run_dir = runs / "20260101-000000-test"
        run_dir.mkdir(parents=True)
        (run_dir / "steps.jsonl").write_text("")
        result = RunResult(
            goal=goal,
            status="complete",
            reason="ok",
            rejections=[],
            steps=1,
            elapsed_s=1,
            usage=Usage(),
            model="m",
            run_dir=str(run_dir),
            homes=[
                CareHome(
                    name="A",
                    address="B",
                    overall_rating="Good",
                    profile_url="https://www.cqc.org.uk/location/1-1",
                )
            ],
        )
        (run_dir / "result.json").write_text(result.model_dump_json())
        return result

    monkeypatch.setattr(Agent, "run", fake_run)
    at = AppTest.from_file(APP, default_timeout=30).run()
    next(b for b in at.button if b.label == "Run agent").click().run()

    assert not at.exception, at.exception
