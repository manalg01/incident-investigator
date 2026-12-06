"""Step 3: statistical anomaly detection and the statistics-only baseline (guide C4).

For each signal, the 10 minutes before the alert define "normal" (mean mu, std sigma).
After the alert the signal is smoothed with a 5-second rolling median and converted to
z = (value - mu) / sigma. |z| > 3 is abnormal (3-sigma rule); the first second where that
happens is the onset, which tells which service went wrong first.
"""
import numpy as np
import pandas as pd

Z_CAP = 9999.0
TRACE_BUCKET = 15  # seconds


# Absolute sigma floors for count-like signals. Without them a signal that is exactly 0 during
# the normal window (e.g. errors) gets sigma ~ 0, and a jump to 7 errors/s scores z = 7000.
ABS_SIGMA_FLOOR = {"error": 0.5, "errors": 1.0, "workload": 0.5, "disk": 1.0, "latency_p90": 0.1}  # metric latency is in seconds: no absolute floor


def signal_sigma(values, mu: float, signal: str = "") -> float:
    """Std of the normal window with floors: 5% of the mean (a flat signal such as 4 open
    sockets still gets a finite, meaningful z: 4 -> 6 sockets is z = 10) and an absolute floor."""
    base = signal.removeprefix("ext-")
    return max(float(np.std(values)), 0.05 * abs(mu), ABS_SIGMA_FLOOR.get(base, 1e-3))


def _round(x: float) -> float:
    return float(f"{x:.4g}") if np.isfinite(x) else 0.0


def metric_anomalies(metrics: pd.DataFrame, alert: float, threshold: float = 3.0,
                     normal_minutes: int = 10, after_minutes: int = 5, smooth: int = 5) -> list[dict]:
    if metrics.empty or "_time" not in metrics:
        return []
    t = metrics["_time"].to_numpy()
    normal_mask = (t >= alert - normal_minutes * 60) & (t < alert)
    post_mask = (t >= alert) & (t <= alert + after_minutes * 60)
    results = []
    for column in metrics.columns:
        if column == "_time" or "_" not in column:
            continue
        series = pd.to_numeric(metrics[column], errors="coerce")
        normal = series[normal_mask].dropna().to_numpy()
        smoothed = series.rolling(smooth, min_periods=1).median()
        post = smoothed[post_mask]
        post = post[post.notna()]
        if len(normal) < 30 or len(post) < 10:
            continue
        mu = float(normal.mean())
        sigma = signal_sigma(normal, mu, column.rsplit("_", 1)[1])
        z = ((post - mu) / sigma).clip(-Z_CAP, Z_CAP)
        peak_idx = z.abs().idxmax()
        peak_z = float(z[peak_idx])
        if abs(peak_z) < threshold:
            continue
        abnormal = z.index[z.abs() > threshold]
        service, signal = column.rsplit("_", 1)
        results.append({
            "service": service, "signal": signal,
            "normal": _round(mu), "peak": _round(float(post[peak_idx])), "z": round(peak_z, 1),
            "onset": int(round(t[abnormal[0]] - alert)) if len(abnormal) else 0,
            "direction": "up" if peak_z > 0 else "down",
        })
    results.sort(key=lambda x: abs(x["z"]), reverse=True)
    return results


def trace_table(traces: pd.DataFrame, alert: float) -> pd.DataFrame:
    """~390k spans -> per-service 15 s buckets: p90 latency (ms), error count, request count."""
    if traces.empty:
        return pd.DataFrame(columns=["service", "bucket", "latency_p90", "errors", "requests"])
    df = traces.copy()
    df["bucket"] = np.floor((df["_time"] - alert) / TRACE_BUCKET).astype(int)
    return df.groupby(["service", "bucket"]).agg(
        latency_p90=("duration_ms", lambda s: s.quantile(0.90)),
        errors=("error", "sum"),
        requests=("error", "size"),
    ).reset_index()


def trace_anomalies(table: pd.DataFrame, threshold: float = 3.0,
                    normal_minutes: int = 10, after_minutes: int = 5) -> list[dict]:
    if table.empty:
        return []
    n_normal = normal_minutes * 60 // TRACE_BUCKET
    n_post = after_minutes * 60 // TRACE_BUCKET
    results = []
    for service, group in table.groupby("service"):
        group = group.set_index("bucket").reindex(range(-n_normal, n_post + 1))
        for signal in ("latency_p90", "errors"):
            series = group[signal]
            if signal == "errors":
                series = series.fillna(0)
            normal = series.loc[-n_normal:-1].dropna().to_numpy()
            post = series.loc[0:n_post].dropna()
            if len(normal) < 8 or post.empty:
                continue
            mu = float(normal.mean())
            sigma = signal_sigma(normal, mu, signal)
            z = ((post - mu) / sigma).clip(-Z_CAP, Z_CAP)
            peak_b = z.abs().idxmax()
            peak_z = float(z[peak_b])
            if abs(peak_z) < threshold:
                continue
            abnormal = z.index[z.abs() > threshold]
            results.append({
                "service": str(service), "signal": signal,
                "normal": _round(mu), "peak": _round(float(post[peak_b])), "z": round(peak_z, 1),
                "onset": int(abnormal[0] * TRACE_BUCKET) if len(abnormal) else 0,
                "direction": "up" if peak_z > 0 else "down",
            })
    results.sort(key=lambda x: abs(x["z"]), reverse=True)
    return results


def stats_baseline_ranking(metric_items: list[dict], trace_items: list[dict], candidates: set[str]) -> list[dict]:
    """No-AI baseline: rank services by their single strongest anomaly."""
    best: dict[str, dict] = {}
    for item in metric_items + trace_items:
        service = item["service"]
        if service not in candidates:
            continue
        if service not in best or abs(item["z"]) > abs(best[service]["z"]):
            best[service] = item
    ranked = sorted(best.values(), key=lambda x: abs(x["z"]), reverse=True)
    return [{"service": i["service"], "signal": i["signal"], "z": i["z"], "onset": i["onset"]} for i in ranked]


# Which fault type a signal usually points to (used by the no-AI report and as an AI hint).
SIGNAL_TO_FAULT = {
    "cpu": "cpu", "mem": "mem", "disk": "disk", "socket": "socket",
    "latency": "delay", "latency_p90": "delay",
    "error": "loss", "errors": "loss",
}


def infer_fault(service: str, metric_items: list[dict], trace_items: list[dict]) -> str:
    """Pick the fault matching the service's own strongest *resource* signal, else its latency/errors."""
    own = [i for i in metric_items + trace_items if i["service"] == service]
    resource = [i for i in own if i["signal"] in ("cpu", "mem", "disk", "socket") and i["z"] > 0]
    pool = resource or [i for i in own if i["signal"] in SIGNAL_TO_FAULT]
    if not pool:
        return "unknown"
    return SIGNAL_TO_FAULT[max(pool, key=lambda i: abs(i["z"]))["signal"]]
