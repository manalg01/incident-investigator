import sys
from pathlib import Path
ROOT = Path(__file__).resolve().parents[0]
sys.path.insert(0, str(ROOT))

import pandas as pd
import streamlit as st

from src.config import CONFIG
from src.loader import list_cases
from src.pipeline import analyze

st.set_page_config(page_title="AI Incident Investigator", layout="wide")
st.title("AI-Powered Incident Investigation")

cases = list_cases(CONFIG.data_dir)
if not cases:
    st.error(f"No dataset found at {CONFIG.data_dir}. Extract RE2-OB.zip into data/RE2-OB.")
    st.stop()

labels = [f"{case.parent.name}/{case.name}" for case in cases]
with st.sidebar:
    selected = st.selectbox("Incident", labels)
    provider = st.selectbox("AI engine", ["anthropic", "ollama", "none"], index=2)
    reveal = st.toggle("Reveal ground truth")

case = cases[labels.index(selected)]

@st.cache_data(show_spinner=False)
def cached_analysis(case_string, provider):
    case_path = next(case for case in cases if f"{case.parent.name}/{case.name}" == case_string)
    return analyze(case_path, provider=provider)

with st.spinner("Investigating incident..."):
    result = cached_analysis(selected, provider)

tabs = st.tabs(["Overview", "Timeline", "Anomalies", "AI Report", "Evaluation"])

with tabs[0]:
    causes = result["report"].get("ranked_causes", [])
    top = causes[0] if causes else {}
    c1, c2, c3 = st.columns(3)
    c1.metric("Probable root cause", top.get("service", "unknown"))
    c2.metric("Fault type", top.get("fault", "unknown"))
    c3.metric("Statistics baseline", " / ".join(result["baseline"][:3]))
    st.subheader("Summary")
    st.write(result["report"].get("summary", ""))
    if reveal:
        truth = result["ground_truth"]
        st.success(f"Ground truth: {truth['service']} / {truth['fault']}")

with tabs[1]:
    alert = result["alert"]
    items = result["metric_items"]
    if items:
        chart = pd.DataFrame(items)
        st.bar_chart(chart.set_index("service")["z"])
    else:
        st.info("No metric anomalies crossed the z-score threshold.")
    st.caption("Abnormal metric items ranked by z-score")

with tabs[2]:
    st.subheader("Metric evidence")
    st.dataframe(pd.DataFrame(result["metric_items"]), use_container_width=True)
    st.subheader("Trace evidence")
    st.dataframe(pd.DataFrame(result["trace_items"]), use_container_width=True)
    st.subheader("Log evidence")
    st.dataframe(pd.DataFrame(result["log_items"]), use_container_width=True)

with tabs[3]:
    st.subheader("Ranked causes")
    for rank, cause in enumerate(causes, 1):
        with st.expander(f"#{rank} {cause.get('service')} - {cause.get('fault')}", expanded=rank == 1):
            st.write(cause.get("reasoning", ""))
            st.write("Evidence:", ", ".join(cause.get("evidence", [])))
    st.subheader("Timeline")
    for item in result["report"].get("timeline", []):
        st.write("- ", item)
    st.subheader("Suggested actions")
    for item in result["report"].get("suggested_actions", []):
        st.write("- ", item)
    st.subheader("How to confirm")
    st.write(result["report"].get("how_to_confirm", ""))
    markdown = f"# Incident Investigation\n\n## Summary\n{result['report'].get('summary', '')}\n"
    st.download_button("Download report (.md)", markdown, file_name="incident_report.md")

with tabs[4]:
    eval_files = sorted(CONFIG.results_dir.glob("eval_*.csv"))
    if not eval_files:
        st.info("No evaluation results yet. Run python scripts/evaluate.py.")
    else:
        eval_file = st.selectbox("Result file", [str(path) for path in eval_files])
        df = pd.read_csv(eval_file)
        numeric = [column for column in ("ac1", "ac3", "fault_ok", "baseline_ac1", "baseline_ac3") if column in df.columns]
        if numeric:
            st.dataframe(df[numeric].mean().to_frame("average"), use_container_width=True)
        if "truth_fault" in df.columns:
            st.bar_chart(df.groupby("truth_fault")["fault_ok"].mean())
