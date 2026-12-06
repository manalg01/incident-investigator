"""Step 1 (collect) and step 2 (normalize) of the pipeline (guide C2).

Every data source is put on one clock (Unix seconds) and one service naming scheme,
which is what makes cross-source correlation possible.
"""
from pathlib import Path
import json
import re

import numpy as np
import pandas as pd

from .config import FAULT_TYPES

# Kubernetes nodes and infrastructure are not candidate root-cause services.
_NOT_A_SERVICE = re.compile(r"^(gke-|node-|istio|kube|time$|_time$|traceservice)")
_POD_SUFFIX = re.compile(r"-[a-z0-9]{6,10}-[a-z0-9]{5}$|-[a-z0-9]{5}$")


def list_cases(data_dir: Path) -> list[Path]:
    """Every <service>_<fault>/<repetition>/ folder with an inject_time.txt is one incident.
    Without the raw dataset (e.g. on a hosting service), the incidents in snapshot/ are used."""
    cases = []
    if Path(data_dir).exists():
        cases = [
            case for case in Path(data_dir).glob("*/*")
            if case.is_dir() and case.name.isdigit() and (case / "inject_time.txt").exists()
        ]
    if not cases:
        cases = [Path(data_dir) / label for label in snapshot_cases()]
    return sorted(cases, key=lambda c: (c.parent.name, int(c.name)))


def snapshot_cases() -> list[str]:
    """Case labels ('checkoutservice_cpu/1', ...) stored in snapshot/cases.json, if present."""
    from .config import SNAPSHOT_DIR
    index = SNAPSHOT_DIR / "cases.json"
    if not index.exists():
        return []
    return json.loads(index.read_text(encoding="utf-8"))["cases"]


def dataset_mode(data_dir: Path) -> str:
    """'raw' when the CSVs are on disk, 'snapshot' when only precomputed results are, else 'none'."""
    if Path(data_dir).exists() and any(Path(data_dir).glob("*/*/inject_time.txt")):
        return "raw"
    return "snapshot" if snapshot_cases() else "none"


def case_label(case_dir: Path) -> str:
    return f"{case_dir.parent.name}/{case_dir.name}"


def read_inject_time(case_dir: Path) -> float:
    return float((case_dir / "inject_time.txt").read_text().strip())


def ground_truth(case_dir: Path) -> tuple[str, str]:
    """The folder name is the answer. Used for evaluation only, never shown to the AI."""
    parts = case_dir.parent.name.rsplit("_", 1)
    if len(parts) == 2 and parts[1] in FAULT_TYPES:
        return parts[0], parts[1]
    return "unknown", "unknown"


def to_seconds(series: pd.Series) -> pd.Series:
    """Auto-detect s / ms / us / ns timestamps and convert them to Unix seconds."""
    values = pd.to_numeric(series, errors="coerce").astype("float64")
    median = values.dropna().abs().median() if values.notna().any() else 0
    if median >= 1e17:
        return values / 1e9
    if median >= 1e14:
        return values / 1e6
    if median >= 1e11:
        return values / 1e3
    return values


def normalize_service(name: object) -> str:
    """frontendservice / frontend-external / cartservice-7d9f8-x2kq9 -> one canonical name."""
    text = str(name).lower().strip()
    text = text.split(".", 1)[0]
    text = _POD_SUFFIX.sub("", text) if not text.startswith("gke-") else text
    if text in {"frontendservice", "frontend-external"}:
        return "frontend"
    return text


def is_service(name: str) -> bool:
    return bool(name) and not _NOT_A_SERVICE.match(name)


# ---------------------------------------------------------------- metrics

def _simple_signal(column: str) -> tuple[str, str] | None:
    """'checkoutservice_latency-90' -> ('checkoutservice', 'latency')."""
    if "_" not in column:
        return None
    service, signal = column.rsplit("_", 1)
    if signal == "latency-50":
        return None                       # keep p90 latency, drop p50 (guide C2)
    signal = {"diskio": "disk", "latency-90": "latency"}.get(signal, signal)
    if service == "frontend-external":
        service, signal = "frontend", f"ext-{signal}"
    return service, signal


# Raw Prometheus names in metrics.csv -> (signal, is_cumulative_counter)
_RAW_SIGNALS = {
    "container-cpu-usage-seconds-total": ("cpu", True),
    "container-memory-working-set-bytes": ("mem", False),
    "container-sockets": ("socket", False),
    "container-fs-writes-bytes-total": ("disk", True),
    "istio-latency-90": ("latency", False),
    "istio-request-total": ("workload", True),
    "istio-error-total": ("error", True),
}


def _from_raw_metrics(df: pd.DataFrame) -> pd.DataFrame:
    """Fallback for cases without simple_metrics.csv: pick and convert the useful raw signals."""
    out = {"_time": df["_time"]}
    for column in df.columns:
        if "_" not in column:
            continue
        service, raw = column.rsplit("_", 1)
        if raw not in _RAW_SIGNALS or not is_service(service):
            continue
        signal, counter = _RAW_SIGNALS[raw]
        values = pd.to_numeric(df[column], errors="coerce")
        if counter:  # cumulative counters always rise; their per-second rate is what matters
            values = values.diff().clip(lower=0)
            if signal == "cpu":
                values = values * 100
        out[f"{normalize_service(service)}_{signal}"] = values
    return pd.DataFrame(out)


def read_metrics(case_dir: Path) -> pd.DataFrame:
    """One row per second, one column per '<service>_<signal>'."""
    # Prefer RCAEval's preprocessed simple_metrics.csv (cpu %, mem, latency...) over raw counters.
    candidates = (("simple_metrics.csv", pd.read_csv), ("metrics.parquet", pd.read_parquet),
                  ("metrics.json", pd.read_json), ("metrics.csv", pd.read_csv))
    found = next(((case_dir / name, reader) for name, reader in candidates if (case_dir / name).exists()), None)
    if found is None:
        raise FileNotFoundError(f"No metrics file in {case_dir}")
    df = found[1](found[0])

    time_col = next((c for c in df.columns if str(c).lower() in {"time", "timestamp", "date"}), None)
    df["_time"] = to_seconds(df[time_col]) if time_col else np.arange(len(df), dtype=float)
    if time_col:
        df = df.drop(columns=[time_col])

    if any(str(c).endswith("-total") or "_container-" in str(c) for c in df.columns):
        df = _from_raw_metrics(df)
    else:
        rename, keep = {}, ["_time"]
        for column in df.columns:
            parsed = _simple_signal(str(column)) if column != "_time" else None
            if parsed and is_service(parsed[0]):
                rename[column] = f"{parsed[0]}_{parsed[1]}"
                keep.append(column)
        df = df[keep].rename(columns=rename)

    df = df.loc[:, ~df.columns.duplicated()].sort_values("_time").reset_index(drop=True)
    for column in df.columns:
        if column != "_time":
            df[column] = pd.to_numeric(df[column], errors="coerce").interpolate(limit=3, limit_area="inside")
    return df


def metric_services(metrics: pd.DataFrame) -> set[str]:
    return {c.rsplit("_", 1)[0] for c in metrics.columns if c != "_time" and "_" in c}


# ---------------------------------------------------------------- logs & traces

def read_logs(case_dir: Path) -> pd.DataFrame:
    path = case_dir / "logs.csv"
    columns = ["_time", "service", "message", "level"]
    if not path.exists():
        return pd.DataFrame(columns=columns)
    df = pd.read_csv(path, low_memory=False)
    lower = {c.lower(): c for c in df.columns}
    # RCAEval's 'time' column is only hour:minute; the precise clock is 'timestamp' in ns.
    stamp = lower.get("timestamp") or lower.get("timestamp(ns)") or lower.get("time")
    container = lower.get("container_name") or lower.get("service") or lower.get("pod_name")
    message = lower.get("message") or lower.get("log")
    level = lower.get("level") or lower.get("severity")
    out = pd.DataFrame({
        "_time": to_seconds(df[stamp]) if stamp else 0.0,
        "service": df[container].map(normalize_service) if container else "unknown",
        "message": df[message].fillna("").astype(str) if message else "",
        "level": df[level].fillna("").astype(str).str.lower() if level else "",
    })
    return out.dropna(subset=["_time"])


def read_traces(case_dir: Path) -> pd.DataFrame:
    path = case_dir / "traces.csv"
    columns = ["_time", "service", "duration_ms", "error"]
    if not path.exists():
        return pd.DataFrame(columns=columns)
    header = pd.read_csv(path, nrows=0).columns
    lower = {c.lower(): c for c in header}
    start = lower.get("starttime") or lower.get("start_time") or lower.get("starttimemillis") or lower.get("timestamp")
    duration = lower.get("duration") or lower.get("duration_us")
    service = lower.get("servicename") or lower.get("service_name") or lower.get("service")
    status = lower.get("statuscode") or lower.get("status_code")
    wanted = [c for c in (start, duration, service, status) if c]
    df = pd.read_csv(path, usecols=wanted)
    code = pd.to_numeric(df[status], errors="coerce").fillna(0) if status else pd.Series(0, index=df.index)
    out = pd.DataFrame({
        "_time": to_seconds(df[start]) if start else 0.0,
        "service": df[service].map(normalize_service) if service else "unknown",
        # startTime and duration are in microseconds in RCAEval
        "duration_ms": pd.to_numeric(df[duration], errors="coerce") / 1000.0 if duration else np.nan,
        # gRPC status 1-16 or HTTP >= 400 counts as an error
        "error": (((code >= 1) & (code <= 16)) | (code >= 400)).astype(int),
    })
    return out.dropna(subset=["_time"])
