"""Glue: one function runs the whole 5-step diagram for one incident (guide C7).

prepare() = steps 1-3 (load, normalize, detect). It is deterministic and slow-ish (~5 s per case),
so its JSON-safe result is cached under cache/prepared/.
analyze() = prepare + step 4 (evidence pack, leak check, AI or rules, guardrails).
"""
import json
import time
from pathlib import Path

import numpy as np
import pandas as pd

from .config import CONFIG, SNAPSHOT_DIR, canonical_sources, model_name
from .loader import (read_inject_time, read_metrics, read_logs, read_traces, ground_truth,
                     metric_services, is_service, case_label)
from .anomaly import (metric_anomalies, trace_table, trace_anomalies, stats_baseline_ranking,
                      signal_sigma, TRACE_BUCKET)
from .logparse import template_changes, log_volume
from .evidence import build_evidence
from .llm import investigate, validate, rule_based_report, LLMError, LLMCancelled

PREPARE_VERSION = "5"   # bump when detection logic changes, to invalidate cache/prepared
CHART_STEP = 5          # seconds between points in dashboard charts
CHART_SIGNALS = 8


def _clean(values) -> list:
    return [None if v is None or not np.isfinite(v) else float(f"{v:.4g}") for v in values]


def _metric_charts(metrics: pd.DataFrame, alert: float, items: list[dict]) -> dict:
    """z-score and raw series for the strongest abnormal signals (dashboard timeline)."""
    start, end = alert - CONFIG.normal_minutes * 60, alert + CONFIG.after_minutes * 60
    window = metrics[(metrics["_time"] >= start) & (metrics["_time"] <= end)]
    normal = metrics[(metrics["_time"] >= start) & (metrics["_time"] < alert)]
    sampled = window.iloc[::CHART_STEP]
    series = []
    for item in items[:CHART_SIGNALS]:
        column = f"{item['service']}_{item['signal']}"
        if column not in metrics:
            continue
        raw = pd.to_numeric(metrics[column], errors="coerce")
        smooth = raw.rolling(CONFIG.smooth_seconds, min_periods=1).median()
        base = pd.to_numeric(normal[column], errors="coerce").dropna()
        mu = float(base.mean())
        sigma = signal_sigma(base.to_numpy(), mu, item["signal"])
        z = ((smooth - mu) / sigma).clip(-9999, 9999)
        series.append({"key": column, "service": item["service"], "signal": item["signal"],
                       "z": _clean(z.loc[sampled.index].to_numpy()),
                       "raw": _clean(raw.loc[sampled.index].to_numpy())})
    return {"t": [int(round(x - alert)) for x in sampled["_time"]], "series": series}


def _trace_charts(table: pd.DataFrame) -> dict:
    n_normal = CONFIG.normal_minutes * 60 // TRACE_BUCKET
    n_post = CONFIG.after_minutes * 60 // TRACE_BUCKET
    buckets = list(range(-n_normal, n_post + 1))
    out = {"t": [b * TRACE_BUCKET for b in buckets], "latency": {}, "errors": {}, "requests": {}}
    for service, group in table.groupby("service"):
        group = group.set_index("bucket").reindex(buckets)
        out["latency"][service] = _clean(group["latency_p90"].to_numpy(dtype=float))
        out["errors"][service] = [int(x) for x in group["errors"].fillna(0)]
        out["requests"][service] = [int(x) for x in group["requests"].fillna(0)]
    return out


def prepare(case_dir: Path, use_cache: bool = True) -> dict:
    """Steps 1-3 for one case. JSON-safe, so it can be cached and served to the dashboard."""
    case_dir = Path(case_dir)
    name = f"{case_dir.parent.name}_{case_dir.name}_v{PREPARE_VERSION}.json"
    cache_file = CONFIG.cache_dir / "prepared" / name
    if use_cache and cache_file.exists():
        return json.loads(cache_file.read_text(encoding="utf-8"))
    snapshot_file = SNAPSHOT_DIR / "prepared" / name
    if not (case_dir / "inject_time.txt").exists():
        if snapshot_file.exists():           # hosted demo: no raw CSVs, precomputed result instead
            return json.loads(snapshot_file.read_text(encoding="utf-8"))
        raise FileNotFoundError(f"No data for {case_label(case_dir)}: neither the raw dataset nor a "
                                f"snapshot (run scripts/make_snapshot.py after a full evaluation)")

    started = time.time()
    alert = read_inject_time(case_dir)
    metrics = read_metrics(case_dir)
    logs = read_logs(case_dir)
    traces = read_traces(case_dir)
    loaded = time.time()

    metric_items = metric_anomalies(metrics, alert, CONFIG.z_threshold, CONFIG.normal_minutes,
                                    CONFIG.after_minutes, CONFIG.smooth_seconds)
    table = trace_table(traces, alert)
    trace_items = trace_anomalies(table, CONFIG.z_threshold, CONFIG.normal_minutes, CONFIG.after_minutes)
    log_items, template_count = template_changes(logs, alert, CONFIG.normal_minutes, CONFIG.after_minutes,
                                                 CONFIG.log_spike_ratio, limit=CONFIG.top_logs)

    candidates = metric_services(metrics) | set(traces["service"].unique()) | set(logs["service"].unique())
    candidates = sorted(s for s in candidates if is_service(str(s)))
    metric_items = [i for i in metric_items if i["service"] in candidates]
    trace_items = [i for i in trace_items if i["service"] in candidates]
    log_items = [i for i in log_items if i["service"] in candidates]
    baseline = stats_baseline_ranking(metric_items, trace_items, set(candidates))

    start, end = alert - CONFIG.normal_minutes * 60, alert + CONFIG.after_minutes * 60
    prepared = {
        "version": PREPARE_VERSION,
        "case": case_label(case_dir),
        "alert": alert,
        "candidates": candidates,
        "metric_items": metric_items,
        "trace_items": trace_items,
        "log_items": log_items,
        "baseline": baseline,
        "stats": {
            "metric_rows": int(len(metrics)),
            "metric_signals": int(metrics.shape[1] - 1),
            "minutes_before": round(float(alert - metrics["_time"].min()) / 60, 1) if len(metrics) else 0,
            "minutes_after": round(float(metrics["_time"].max() - alert) / 60, 1) if len(metrics) else 0,
            "log_lines": int(len(logs)),
            "log_templates": template_count,
            "logs_per_service": {k: int(v) for k, v in logs["service"].value_counts().items()},
            "spans": int(len(traces)),
            "error_spans": int(traces["error"].sum()) if len(traces) else 0,
            "spans_per_service": {k: int(v) for k, v in traces["service"].value_counts().items()},
            "abnormal_metrics": len(metric_items),
            "abnormal_traces": len(trace_items),
            "log_changes": len(log_items),
            "load_seconds": round(loaded - started, 2),
            "detect_seconds": round(time.time() - loaded, 2),
        },
        "charts": {
            "metrics": _metric_charts(metrics, alert, metric_items),
            "traces": _trace_charts(table),
            "logs": log_volume(logs, alert, start, end, bucket=15),
        },
    }
    cache_file.parent.mkdir(parents=True, exist_ok=True)
    cache_file.write_text(json.dumps(prepared), encoding="utf-8")
    return prepared


def analyze(case_dir: Path, provider: str = "none", sources: str = "metrics,traces,logs",
            fallback: bool = False, use_cache: bool = True, cancel=None) -> dict:
    """The full pipeline for one incident.

    fallback=True (dashboard): if the AI call fails, show the rule-based report plus the error.
    fallback=False (evaluation): AI failures raise, so they are counted honestly.
    """
    case_dir = Path(case_dir)
    provider = (provider or "none").lower()
    sources = canonical_sources(sources)
    prepared = prepare(case_dir, use_cache=use_cache)

    evidence = build_evidence(prepared["metric_items"], prepared["trace_items"], prepared["log_items"],
                              prepared["candidates"], sources, case_dir, prepared["alert"])
    started = time.time()
    usage, cached, ai_error, mode = {}, False, None, "ai"
    guardrail_problems: list[str] = []
    if provider == "none":
        mode = "rules"
        report = rule_based_report(prepared["baseline"], evidence, prepared["metric_items"], prepared["trace_items"])
    else:
        try:
            result = investigate(evidence, provider, cancel)
            report, usage, cached = result["report"], result["usage"], result["cached"]
            guardrail_problems = validate(report, evidence)
        except LLMCancelled:
            raise
        except (LLMError, OSError, ValueError) as exc:
            if not fallback:
                raise
            ai_error, mode = str(exc), "rules-fallback"
            report = rule_based_report(prepared["baseline"], evidence, prepared["metric_items"], prepared["trace_items"])

    truth_service, truth_fault = ground_truth(case_dir)
    return {
        **prepared,
        "provider": provider,
        "model": model_name(provider),
        "sources": sources,
        "mode": mode,
        "evidence": evidence,
        "report": report,
        "guardrail_problems": guardrail_problems,
        "usage": usage,
        "cached": cached,
        "ai_error": ai_error,
        "ai_seconds": round(time.time() - started, 2),
        "ground_truth": {"service": truth_service, "fault": truth_fault},
    }
