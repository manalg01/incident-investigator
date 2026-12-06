from pathlib import Path

from .config import CONFIG
from .loader import read_inject_time, read_metrics, read_logs, read_traces, ground_truth
from .anomaly import metric_anomalies, trace_anomalies, stats_baseline_ranking
from .logparse import template_changes
from .evidence import build_evidence
from .llm import investigate, validate, rule_based_report


def analyze(case_dir: Path, provider: str = "none", sources: str = "metrics,logs,traces"):
    alert = read_inject_time(case_dir)
    metrics = read_metrics(case_dir)
    logs = read_logs(case_dir)
    traces = read_traces(case_dir)

    metric_items = metric_anomalies(metrics, alert)
    trace_items = trace_anomalies(traces, alert)
    log_items = template_changes(logs, alert)
    baseline = stats_baseline_ranking(metric_items, trace_items)

    candidate_services = set(metrics.columns)
    candidate_services = {str(c).rsplit("_", 1)[0].replace("frontendservice", "frontend") for c in candidate_services}
    candidate_services = {
        name for name in candidate_services
        if name and not name.startswith("gke-") and not name.startswith("node-") and name not in {"time", "_time"}
    }
    candidate_services.update(item["service"] for item in metric_items)
    candidate_services.update(item["service"] for item in trace_items)
    candidate_services.update(item["service"] for item in log_items)

    evidence = build_evidence(metric_items, trace_items, log_items, candidate_services, sources)
    for item in evidence["metrics"] + evidence["traces"] + evidence["logs"]:
        item["onset"] = item.get("onset", 0)

    guardrail_problems = []
    if provider.lower() in ("none", "rule", "statistics"):
        report = rule_based_report(baseline, evidence["metrics"], evidence["traces"], evidence["logs"])
    else:
        report = investigate(evidence, provider)
        guardrail_problems = validate(report, evidence)

    truth_service, truth_fault = ground_truth(case_dir)
    return {
        "case_dir": case_dir,
        "alert": alert,
        "metrics": metrics,
        "logs": logs,
        "traces": traces,
        "metric_items": evidence["metrics"],
        "trace_items": evidence["traces"],
        "log_items": evidence["logs"],
        "baseline": baseline,
        "evidence": evidence,
        "report": report,
        "guardrail_problems": guardrail_problems,
        "ground_truth": {"service": truth_service, "fault": truth_fault},
    }
