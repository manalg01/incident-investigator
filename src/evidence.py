"""Step 4a: compress ~560,000 raw records into a small evidence pack with IDs (guide C5).

Each item gets an ID (M1, T1, L1) the AI must cite. Times are relative to the alert
(T+16s), never absolute, and assert_no_leak guarantees the answer cannot reach the AI.
"""
import json
import re
from pathlib import Path

from .config import CONFIG, FAULT_TYPES, canonical_sources

_LABEL = re.compile(r"[a-z\-]+_(?:%s)\b" % "|".join(FAULT_TYPES))
_TEN_DIGITS = re.compile(r"(?<!\d)\d{10}(?:\.\d+)?(?!\d)")


def rel(seconds) -> str | None:
    if seconds is None:
        return None
    seconds = int(seconds)
    return f"T+{seconds}s" if seconds >= 0 else f"T{seconds}s"


def build_evidence(metric_items, trace_items, log_items, candidate_services,
                   sources: str = "metrics,traces,logs", case_dir: Path | None = None,
                   alert: float | None = None) -> dict:
    chosen = set(canonical_sources(sources).split(","))
    keep = ("service", "signal", "normal", "peak", "z")
    metrics = [{"id": f"M{i + 1}", **{k: item[k] for k in keep}, "onset": rel(item["onset"])}
               for i, item in enumerate(metric_items[:CONFIG.top_metrics])] if "metrics" in chosen else []
    traces = [{"id": f"T{i + 1}", **{k: item[k] for k in keep}, "onset": rel(item["onset"])}
              for i, item in enumerate(trace_items[:CONFIG.top_traces])] if "traces" in chosen else []
    logs = [{"id": f"L{i + 1}", "service": item["service"], "kind": item["kind"], "template": item["template"],
             "before_per_min": item["before_per_min"], "after_per_min": item["after_per_min"],
             "onset": rel(item["onset"])}
            for i, item in enumerate(log_items[:CONFIG.top_logs])] if "logs" in chosen else []
    evidence = {
        "note": "All times are relative to the alert (T+0s). z = standard deviations from the "
                "10-minute pre-alert normal. Trace signals use 15 s buckets.",
        "candidate_services": sorted(set(candidate_services)),
        "metrics": metrics,
        "traces": traces,
        "logs": logs,
    }
    assert_no_leak(evidence, case_dir, alert)
    return evidence


def assert_no_leak(evidence: dict, case_dir: Path | None = None, alert: float | None = None) -> None:
    """Raise if the ground truth or an absolute timestamp could reach the AI."""
    text = json.dumps(evidence)
    problems = []
    if case_dir is not None and case_dir.parent.name in text:
        problems.append(f"case folder name '{case_dir.parent.name}'")
    label = _LABEL.search(text)
    if label:
        problems.append(f"ground-truth style label '{label.group(0)}'")
    if alert is not None:
        for match in _TEN_DIGITS.findall(text):
            if abs(float(match) - alert) < 86400:
                problems.append(f"absolute timestamp {match}")
                break
    for word in ("inject_time", "ground_truth", "case_id"):
        if word in text:
            problems.append(word)
    if problems:
        raise ValueError("Evidence pack leaks ground truth: " + "; ".join(problems))


def evidence_ids(evidence: dict) -> set[str]:
    return {item["id"] for key in ("metrics", "traces", "logs") for item in evidence.get(key, [])}
