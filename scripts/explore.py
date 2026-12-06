"""Look inside one case of the dataset (guide B5).

  python scripts/explore.py        # first case
  python scripts/explore.py 40     # another case
"""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from src.config import CONFIG
from src.loader import (list_cases, case_label, read_inject_time, read_metrics, read_logs, read_traces,
                        ground_truth, metric_services)

index = int(sys.argv[1]) if len(sys.argv) > 1 else 0
cases = list_cases(CONFIG.data_dir)
if not cases:
    raise SystemExit(f"No cases found under {CONFIG.data_dir}")
case = cases[index]
alert = read_inject_time(case)
metrics = read_metrics(case)
logs = read_logs(case)
traces = read_traces(case)
service, fault = ground_truth(case)

before = (alert - metrics["_time"].min()) / 60
after = (metrics["_time"].max() - alert) / 60
per_service_logs = ", ".join(f"{k} {v}" for k, v in logs["service"].value_counts().head(4).items())
print(f"=== Case {case_label(case)} ({index + 1} of {len(cases)}) ===")
print(f"Ground truth (hidden from AI): {service} / {fault}")
print(f"Services: {sorted(metric_services(metrics) | set(traces['service'].unique()))}")
print(f"Metrics: {len(metrics)} rows x {metrics.shape[1] - 1} signals, {before:.1f} min before alert, {after:.1f} min after")
print(f"Signals per service: {sorted({c.rsplit('_', 1)[1] for c in metrics.columns if c != '_time'})}")
print(f"Logs: {len(logs):,} lines; per service: {per_service_logs}, ...")
print(f"Traces: {len(traces):,} spans; error spans: {int(traces['error'].sum()) if len(traces) else 0}")
