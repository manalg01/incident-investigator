from pathlib import Path
from typing import Iterator
import json
import pandas as pd


def list_cases(data_dir: Path) -> list[Path]:
    if not data_dir.exists():
        return []
    cases = []
    for case in data_dir.glob("*/*"):
        if not case.is_dir() or not (case / "inject_time.txt").exists():
            continue
        if case.name not in {"1", "2", "3"}:
            continue
        cases.append(case)
    return sorted(cases)


def read_inject_time(case_dir: Path) -> float:
    value = (case_dir / "inject_time.txt").read_text().strip()
    return float(value)


def ground_truth(case_dir: Path) -> tuple[str, str]:
    parts = case_dir.parent.name.rsplit("_", 1)
    return (parts[0], parts[1]) if len(parts) == 2 else ("unknown", "unknown")


def to_seconds(series: pd.Series) -> pd.Series:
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
    text = str(name).lower().strip()
    text = text.split(".", 1)[0]
    if text in {"frontendservice", "frontend-external"}:
        return "frontend"
    text = text.split("-", 1)[0] if text.endswith(("service", "database")) else text
    return text


def read_metrics(case_dir: Path) -> pd.DataFrame:
    csv_path = case_dir / "metrics.csv"
    json_path = case_dir / "metrics.json"
    parquet_path = case_dir / "metrics.parquet"
    if csv_path.exists():
        df = pd.read_csv(csv_path)
    elif json_path.exists():
        df = pd.read_json(json_path)
    elif parquet_path.exists():
        df = pd.read_parquet(parquet_path)
    else:
        raise FileNotFoundError(f"No metrics file in {case_dir}")

    time_col = next((c for c in df.columns if c.lower() in {"time", "timestamp", "date"}), None)
    if time_col:
        df["_time"] = to_seconds(df[time_col])
    else:
        df["_time"] = pd.RangeIndex(len(df)).astype(float)

    drop = {"time", "timestamp", "date", "_time"}
    rename = {c: c for c in df.columns if c not in drop}
    df = df.rename(columns=rename)
    numeric = df.columns[df.dtypes.apply(lambda d: pd.api.types.is_numeric_dtype(d))]
    for c in numeric:
        df[c] = pd.to_numeric(df[c], errors="coerce").interpolate(limit=3)
    return df


def read_logs(case_dir: Path) -> pd.DataFrame:
    path = case_dir / "logs.csv"
    if not path.exists():
        return pd.DataFrame(columns=["_time", "container_name", "message", "level"])
    df = pd.read_csv(path)
    lower = {c.lower(): c for c in df.columns}
    timestamp = lower.get("timestamp") or lower.get("timestamp(ns)") or lower.get("time")
    container = lower.get("container_name") or lower.get("service") or lower.get("pod_name")
    message = lower.get("message") or lower.get("log")
    level = lower.get("level") or lower.get("severity")
    if timestamp:
        df["_time"] = to_seconds(df[timestamp])
    else:
        df["_time"] = 0.0
    if container:
        df["container_name"] = df[container]
    else:
        df["container_name"] = "unknown"
    df["message"] = df[message].fillna("") if message else ""
    df["level"] = df[level].fillna("") if level else ""
    df["service"] = df["container_name"].map(normalize_service)
    return df


def read_traces(case_dir: Path) -> pd.DataFrame:
    path = case_dir / "traces.csv"
    if not path.exists():
        return pd.DataFrame(columns=["_time", "serviceName", "duration", "statusCode"])
    df = pd.read_csv(path)
    lower = {c.lower(): c for c in df.columns}
    start = lower.get("starttime") or lower.get("start_time") or lower.get("timestamp")
    duration = lower.get("duration") or lower.get("durationtime") or lower.get("duration_us")
    service = lower.get("servicename") or lower.get("service_name") or lower.get("service")
    status = lower.get("statuscode") or lower.get("status_code")
    df["_time"] = to_seconds(df[start]) if start else 0.0
    df["duration"] = pd.to_numeric(df[duration], errors="coerce") if duration else 0
    df["serviceName"] = df[service].map(normalize_service) if service else "unknown"
    df["statusCode"] = pd.to_numeric(df[status], errors="coerce") if status else 0
    if df["duration"].median() > 1e6:
        df["duration"] = df["duration"] / 1e6
    elif df["duration"].median() > 1e3:
        df["duration"] = df["duration"] / 1e3
    return df
