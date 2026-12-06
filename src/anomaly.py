import numpy as np
import pandas as pd


def metric_anomalies(metrics: pd.DataFrame, alert_time: float, threshold: float = 3.0) -> list[dict]:
    if metrics.empty or "_time" not in metrics:
        return []
    normal = metrics[(metrics["_time"] >= alert_time - 600) & (metrics["_time"] < alert_time)]
    incident = metrics[(metrics["_time"] >= alert_time) & (metrics["_time"] <= alert_time + 300)]
    results = []
    ignored = {"_time", "time", "timestamp", "date"}
    for column in metrics.columns:
        if column in ignored:
            continue
        values = pd.to_numeric(normal[column], errors="coerce").dropna()
        post = pd.to_numeric(incident[column], errors="coerce").dropna()
        if len(values) < 5 or len(post) < 5:
            continue
        mu, sigma = float(values.mean()), float(values.std(ddof=0))
        if sigma < 1e-9:
            continue
        peak = float(post.max())
        z = (peak - mu) / sigma
        if abs(z) < threshold:
            continue
        post_window = incident.loc[incident[column].notna()]
        abnormal = post_window[pd.to_numeric(post_window[column], errors="coerce").sub(mu).div(sigma).abs() > threshold]
        onset = int(abnormal["_time"].min() - alert_time) if not abnormal.empty else 0
        parts = str(column).lower().rsplit("_", 1)
        service = parts[0].replace("service", "service")
        signal = parts[1] if len(parts) == 2 else str(column)
        results.append({"service": service, "signal": signal, "normal": mu, "peak": peak, "z": z, "onset": onset})
    results.sort(key=lambda x: abs(x["z"]), reverse=True)
    return results


def trace_anomalies(traces: pd.DataFrame, alert_time: float, threshold: float = 3.0) -> list[dict]:
    if traces.empty:
        return []
    df = traces.copy()
    df["_duration"] = pd.to_numeric(df["duration"], errors="coerce")
    df["_error"] = df["statusCode"].map(lambda code: 1 if code >= 400 or 1 < code <= 16 else 0)
    df["_bucket"] = ((df["_time"] - alert_time) // 15).astype(int)
    grouped = df.groupby(["serviceName", "_bucket"]).agg(
        p90=("_duration", lambda s: s.quantile(0.90)),
        errors=("_error", "sum"),
    ).reset_index()
    results = []
    for (service, metric), group in grouped.groupby(["serviceName", "errors"]):
        pass
    for service in grouped["serviceName"].unique():
        for metric in ("p90", "errors"):
            series = grouped[grouped["serviceName"] == service].set_index("_bucket")[metric].fillna(0)
            normal = series[(series.index >= -40) & (series.index < 0)]
            post = series[(series.index >= 0) & (series.index <= 20)]
            if len(normal) < 3 or post.empty:
                continue
            mu, sigma = float(normal.mean()), float(normal.std(ddof=0))
            if sigma < 1e-9:
                continue
            peak = float(post.max())
            z = (peak - mu) / sigma
            if abs(z) >= threshold:
                buckets = post.index[post.values - mu > threshold * sigma]
                onset = int((buckets.min() * 15)) if len(buckets) else 0
                results.append({"service": str(service), "signal": metric, "normal": mu, "peak": peak, "z": z, "onset": onset})
    results.sort(key=lambda x: abs(x["z"]), reverse=True)
    return results


def stats_baseline_ranking(metric_items: list[dict], trace_items: list[dict]) -> list[str]:
    scores = {}
    for item in metric_items + trace_items:
        service = item["service"]
        scores[service] = max(scores.get(service, 0.0), abs(float(item["z"])))
    return [service for service, _ in sorted(scores.items(), key=lambda pair: pair[1], reverse=True)]
