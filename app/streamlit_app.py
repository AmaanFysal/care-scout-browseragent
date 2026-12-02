"""CareScout UI: run a goal live, replay saved runs, and view eval results.

Start with: uv run streamlit run app/streamlit_app.py
"""

import json
import os
from pathlib import Path

import pandas as pd
import streamlit as st

from carescout.agent import Agent
from carescout.config import Settings
from carescout.models import RunResult, StepRecord

EXAMPLE_GOAL = (
    "Find 5 care homes within 10 miles of Watford rated Good or Outstanding by CQC. "
    "Return the name, address, overall rating, report published date and profile link."
)

st.set_page_config(page_title="CareScout", layout="wide")
st.title("CareScout")
st.caption("A goal-driven browser agent for the CQC website")

settings = Settings.from_env()
run_tab, replay_tab, eval_tab = st.tabs(["Run", "Replay", "Eval"])


def show_step(rec: StepRecord, run_dir: Path, container) -> None:
    with container.container(border=True):
        left, right = st.columns([3, 2])
        with left:
            st.markdown(f"**Step {rec.step}** · `{rec.action}` · {rec.url}")
            st.code(json.dumps(rec.action_input, indent=2), language="json")
            (st.error if rec.is_error else st.write)(rec.outcome)
            for n in rec.notices:
                st.warning(n)
            if rec.thinking:
                with st.expander("Reasoning summary"):
                    st.write(rec.thinking)
            st.caption(
                f"{rec.input_tokens:,} in · {rec.cache_read_tokens:,} cached · "
                f"{rec.output_tokens:,} out · {rec.elapsed_s}s"
            )
        with right:
            if rec.screenshot and (run_dir / rec.screenshot).exists():
                st.image(str(run_dir / rec.screenshot), caption="Page after this action")


def show_result(result: RunResult, tab: str) -> None:
    (st.success if result.status == "complete" else st.warning)(f"{result.status}: {result.reason}")
    a, b, c, d = st.columns(4)
    a.metric("Homes found", len(result.homes))
    b.metric("Steps", result.steps)
    c.metric("Time", f"{result.elapsed_s:.0f}s")
    d.metric("Output tokens", f"{result.usage.output_tokens:,}")
    if result.homes:
        st.dataframe(
            pd.DataFrame([h.model_dump(mode="json") for h in result.homes]),
            column_config={"profile_url": st.column_config.LinkColumn("profile_url")},
            hide_index=True,
        )
    if result.rejections:
        with st.expander(f"Skipped candidates ({len(result.rejections)})"):
            st.dataframe(pd.DataFrame([r.model_dump() for r in result.rejections]), hide_index=True)
    st.download_button(
        "Download JSON",
        json.dumps([h.model_dump(mode="json") for h in result.homes], indent=2),
        file_name="carescout_results.json",
        key=f"download-{tab}-{result.run_dir}",
    )


with run_tab:
    goal = st.text_area("Goal", EXAMPLE_GOAL, height=90)
    c1, c2, c3 = st.columns(3)
    max_steps = c1.number_input("Step limit", 5, 150, settings.max_steps)
    screenshots = c2.checkbox("Send screenshots to the model", settings.screenshots_to_model)
    headed = c3.checkbox("Show browser window", not settings.headless)
    has_key = bool(os.getenv("ANTHROPIC_API_KEY") or os.getenv("ANTHROPIC_AUTH_TOKEN"))
    if not has_key:
        st.error("No Anthropic API key found. Add ANTHROPIC_API_KEY to .env, then rerun the page.")
    if st.button("Run agent", type="primary", disabled=not (goal.strip() and has_key)):
        settings.max_steps = int(max_steps)
        settings.screenshots_to_model = screenshots
        settings.headless = not headed
        log = st.container()
        agent = Agent(settings, on_step=lambda rec: show_step(rec, agent.run_dir, log))
        with st.spinner("Agent is working..."):
            result = agent.run(goal)
        show_result(result, "run")

with replay_tab:
    runs = (
        sorted(
            (p for p in settings.runs_dir.glob("*") if (p / "result.json").exists()), reverse=True
        )
        if settings.runs_dir.exists()
        else []
    )
    if not runs:
        st.info("No saved runs yet.")
    else:
        run_dir = st.selectbox("Run", runs, format_func=lambda p: p.name)
        result = RunResult.model_validate_json((run_dir / "result.json").read_text())
        st.write(f"**Goal:** {result.goal}")
        show_result(result, "replay")
        steps = [
            StepRecord.model_validate_json(line)
            for line in (run_dir / "steps.jsonl").read_text().splitlines()
            if line.strip()
        ]
        if steps:
            n = st.slider("Step", 1, len(steps), 1) if len(steps) > 1 else 1
            show_step(steps[n - 1], run_dir, st)

with eval_tab:
    results_root = Path("evals/results")
    evals = sorted(results_root.glob("*/summary.md"), reverse=True) if results_root.exists() else []
    if not evals:
        st.info("No eval results yet. Run `uv run carescout eval`.")
    else:
        chosen = st.selectbox("Eval run", evals, format_func=lambda p: p.parent.name)
        st.markdown(chosen.read_text())
