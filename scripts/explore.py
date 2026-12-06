import sys
from pathlib import Path
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from src.config import CONFIG
from src.loader import list_cases, read_inject_time, read_metrics, read_logs, read_traces, ground_truth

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
print(f"=== Case {case.parent.name}/{case.name} ===")
print(f"Ground truth (hidden from AI): {service} / {fault}")
print(f"Services: {sorted(set(str(c).rsplit('_', 1)[0].replace('frontendservice', 'frontend') for c in metrics.columns))}")
print(f"Metrics: {metrics.shape[0]} rows x {metrics.shape[1]-1} signals")
print(f"Logs: {len(logs):,} lines")
print(f"Traces: {len(traces):,} spans")
