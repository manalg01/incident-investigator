import argparse
import csv
import sys
import time
from pathlib import Path
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from src.config import CONFIG
from src.loader import list_cases
from src.pipeline import analyze

parser = argparse.ArgumentParser()
parser.add_argument("--provider", default=None)
parser.add_argument("--sources", default="metrics,logs,traces")
parser.add_argument("--limit", type=int, default=None)
parser.add_argument("--filter", dest="case_filter", default=None)
args = parser.parse_args()

cases = list_cases(CONFIG.data_dir)
if args.case_filter:
    needle = args.case_filter.replace("\\", "").replace("/", "")
    cases = [case for case in cases if case.name == needle]
if args.limit:
    cases = cases[:args.limit]
if not cases:
    raise SystemExit("No cases matched")

provider = (args.provider or CONFIG.llm_provider).lower()
name = f"{provider}_{args.sources.replace(',', '+')}"
CONFIG.results_dir.mkdir(parents=True, exist_ok=True)
rows = []
started = time.time()

for index, case in enumerate(cases, 1):
    try:
        result = analyze(case, provider=provider, sources=args.sources)
        causes = result["report"].get("ranked_causes", [])
        predicted_services = [cause["service"] for cause in causes]
        predicted_fault = causes[0]["fault"] if causes else "unknown"
        truth = result["ground_truth"]
        ac1 = int(predicted_services[:1] == [truth["service"]])
        ac3 = int(truth["service"] in predicted_services[:3])
        baseline = result["baseline"]
        row = {
            "case": f"{case.parent.name}/{case.name}",
            "truth_service": truth["service"],
            "truth_fault": truth["fault"],
            "predicted_service": predicted_services[0] if predicted_services else "",
            "predicted_fault": predicted_fault,
            "ac1": ac1,
            "ac3": ac3,
            "fault_ok": int(predicted_fault == truth["fault"]),
            "baseline_ac1": int(baseline[:1] == [truth["service"]]),
            "baseline_ac3": int(truth["service"] in baseline[:3]),
            "guardrail_problems": len(result["guardrail_problems"]),
        }
    except Exception as exc:
        row = {"case": f"{case.parent.name}/{case.name}", "error": str(exc),
               "ac1": 0, "ac3": 0, "fault_ok": 0, "baseline_ac1": 0, "baseline_ac3": 0,
               "guardrail_problems": 1}
    rows.append(row)
    print(f"[{index}/{len(cases)}] {row['case']}")

csv_path = CONFIG.results_dir / f"eval_{name}.csv"
with csv_path.open("w", newline="", encoding="utf-8") as handle:
    writer = csv.DictWriter(handle, fieldnames=sorted(set().union(*(row.keys() for row in rows))))
    writer.writeheader()
    writer.writerows(rows)

valid = [row for row in rows if "error" not in row]
count = len(valid)
def avg(field):
    return sum(row.get(field, 0) for row in valid) / count if count else 0

print(f"\n=== {len(cases)} cases | provider={provider}_{args.sources} ===")
print(f"ac1                    {avg('ac1'):.3f}")
print(f"ac3                    {avg('ac3'):.3f}")
print(f"fault_ok               {avg('fault_ok'):.3f}")
print(f"baseline_ac1           {avg('baseline_ac1'):.3f}")
print(f"baseline_ac3           {avg('baseline_ac3'):.3f}")
print(f"guardrail problems in  {sum(row.get('guardrail_problems', 0) for row in valid)} cases")
print(f"Elapsed                {time.time()-started:.1f}s")
print("Saved", csv_path)
