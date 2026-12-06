"""Step 2 for logs: template mining with Drain3 and pattern-change detection (guide C3).

~170,000 log lines collapse into a few dozen templates. A new error pattern, a template
that suddenly spikes, or a service that stops logging is strong evidence.
"""
import math
import re

import numpy as np
import pandas as pd

_MASKS = (
    (re.compile(r"\b[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\b", re.I), "<UUID>"),
    (re.compile(r"\b(?:\d{1,3}\.){3}\d{1,3}(?::\d+)?\b"), "<IP>"),
    (re.compile(r"\b0x[0-9a-f]+\b|\b[0-9a-f]{12,}\b", re.I), "<HEX>"),
    (re.compile(r"\b(?=[\w-]*\d)[\w-]+\b"), "<NUM>"),   # any token containing a digit
)
_ERROR_WORDS = ("error", "timeout", "timed out", "refused", "fail", "exception", "unavailable",
                "deadline", "reset", "panic", "denied", "cannot", "unable")


def mask(text: str) -> str:
    """Replace variable parts (UUIDs, IPs, hex IDs, numbers) with placeholders."""
    text = str(text)
    for pattern, token in _MASKS:
        text = pattern.sub(token, text)
    return re.sub(r"\s+", " ", text).strip()[:300]


def _miner():
    from drain3 import TemplateMiner
    from drain3.template_miner_config import TemplateMinerConfig
    config = TemplateMinerConfig()
    config.drain_sim_th = 0.4
    config.drain_depth = 4
    config.profiling_enabled = False
    return TemplateMiner(config=config)


def add_templates(logs: pd.DataFrame) -> pd.DataFrame:
    """Adds a '_template' column. Each distinct masked message is mined only once (fast)."""
    df = logs.copy()
    if df.empty:
        df["_template"] = pd.Series(dtype=str)
        return df
    masked = df["message"].map(mask)
    distinct = masked.unique()
    try:
        miner = _miner()
        cluster_of = {msg: miner.add_log_message(msg)["cluster_id"] for msg in distinct}
        final = {c.cluster_id: c.get_template() for c in miner.drain.clusters}
        lookup = {msg: final.get(cid, msg) for msg, cid in cluster_of.items()}
    except ImportError:          # drain3 missing: masked text is still a usable template
        lookup = {msg: msg for msg in distinct}
    df["_template"] = masked.map(lookup)
    return df


def _is_error(template: str, levels: str = "") -> bool:
    text = template.lower()
    return any(w in text for w in _ERROR_WORDS) or levels in {"error", "fatal", "critical", "warning", "warn"}


def template_changes(logs: pd.DataFrame, alert: float, normal_minutes: int = 10,
                     after_minutes: int = 5, spike_ratio: float = 5.0, limit: int = 15) -> tuple[list[dict], int]:
    """Compare each (service, template) rate per minute before vs after the alert.

    Returns (changes, template_count). Kinds: new, spike, disappeared, service-quiet;
    templates containing error-like words get a score boost.
    """
    if logs.empty:
        return [], 0
    df = add_templates(logs)
    before = df[(df["_time"] >= alert - normal_minutes * 60) & (df["_time"] < alert)]
    after = df[(df["_time"] >= alert) & (df["_time"] <= alert + after_minutes * 60)]
    b_counts = before.groupby(["service", "_template"]).size()
    a_counts = after.groupby(["service", "_template"]).size()
    first_seen = after.groupby(["service", "_template"])["_time"].min()
    level_of = df.groupby(["service", "_template"])["level"].agg(lambda s: s.mode().iat[0] if len(s) else "")

    changes = []
    for key in set(b_counts.index) | set(a_counts.index):
        b, a = int(b_counts.get(key, 0)), int(a_counts.get(key, 0))
        b_rate, a_rate = b / normal_minutes, a / after_minutes
        ratio = (a_rate + 0.5) / (b_rate + 0.5)
        service, template = key
        error = _is_error(template, str(level_of.get(key, "")))
        kind, score = None, 0.0
        if b == 0 and a >= 3:
            kind, score = "new", 3 + math.log2(a + 1)
        elif a >= 3 and ratio >= spike_ratio:
            kind, score = "spike", 2 + math.log2(ratio)
        elif a == 0 and b_rate >= 2:
            kind, score = "disappeared", 2 + math.log2(b_rate + 1)
        elif error and a >= 3 and ratio >= 2:
            kind, score = "error-rise", 1 + math.log2(ratio)
        if kind is None:
            continue
        if error:
            score += 3
        onset = int(first_seen.get(key, alert) - alert) if a else None
        changes.append({"service": service, "kind": kind, "template": template[:160],
                        "before_per_min": round(b_rate, 2), "after_per_min": round(a_rate, 2),
                        "ratio": round(ratio, 2), "error_like": error, "onset": onset, "score": round(score, 2)})

    # A whole service going quiet (crash / unreachable) is reported once per service.
    b_svc = before.groupby("service").size() / normal_minutes
    a_svc = after.groupby("service").size() / after_minutes
    for service, b_rate in b_svc.items():
        a_rate = float(a_svc.get(service, 0.0))
        if b_rate >= 5 and a_rate < 0.3 * b_rate:
            changes.append({"service": service, "kind": "service-quiet", "template": "(all log lines of this service)",
                            "before_per_min": round(float(b_rate), 2), "after_per_min": round(a_rate, 2),
                            "ratio": round((a_rate + 0.5) / (b_rate + 0.5), 2), "error_like": False,
                            "onset": None, "score": round(4 + math.log2(b_rate / (a_rate + 1)), 2)})

    changes.sort(key=lambda x: x["score"], reverse=True)
    return changes[:limit], int(df["_template"].nunique())


def log_volume(logs: pd.DataFrame, alert: float, start: float, end: float, bucket: int = 15) -> dict:
    """Log lines per service per bucket, for the dashboard timeline."""
    if logs.empty:
        return {"t": [], "series": {}}
    df = logs[(logs["_time"] >= start) & (logs["_time"] <= end)]
    edges = np.arange(start - alert, end - alert + bucket, bucket)
    rel = (df["_time"] - alert)
    idx = np.floor((rel - edges[0]) / bucket).astype(int)
    table = pd.crosstab(idx, df["service"]).reindex(range(len(edges) - 1), fill_value=0)
    return {"t": [int(x) for x in edges[:-1]],
            "series": {svc: table[svc].astype(int).tolist() for svc in table.columns}}
