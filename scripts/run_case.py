"""Investigate one incident in the terminal (guide B6).

  python scripts/run_case.py 0 --provider none
  python scripts/run_case.py 0 --provider none --show-evidence
  python scripts/run_case.py 0
"""
import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from src.config import CONFIG
from src.loader import list_cases, case_label
from src.pipeline import analyze

parser = argparse.ArgumentParser()
parser.add_argument("index", nargs="?", type=int, default=0)
parser.add_argument("--provider", default=None)
parser.add_argument("--sources", default="metrics,traces,logs")
parser.add_argument("--show-evidence", action="store_true", help="print exactly what the AI receives")
args = parser.parse_args()

cases = list_cases(CONFIG.data_dir)
if not cases:
    raise SystemExit(f"No cases found under {CONFIG.data_dir}")
case = cases[args.index]
result = analyze(case, provider=args.provider or CONFIG.llm_provider, sources=args.sources)

if args.show_evidence:
    print(json.dumps(result["evidence"], indent=2))
    raise SystemExit(0)

print(f"=== {case_label(case)} | provider={result['provider']} ({result['model']}) | sources={result['sources']} ===")
print("\n--- Diagnosis ---")
print(result["report"].get("summary", ""))
for rank, cause in enumerate(result["report"].get("ranked_causes", []), 1):
    conf = cause.get("confidence")
    conf = f"{conf:.2f}" if isinstance(conf, (int, float)) else "-"
    print(f"  #{rank} {cause.get('service', '-'):<24} {cause.get('fault', '-'):<8} conf={conf:<5} evidence={cause.get('evidence', [])}")
    if cause.get("reasoning") and result["mode"] == "ai":
        print(f"      {cause['reasoning']}")
print("Stats baseline top-3:", [b["service"] for b in result["baseline"][:3]])
print("Guardrail problems:", result["guardrail_problems"] or "none")
if result["usage"]:
    print(f"Tokens: {result['usage'].get('input_tokens', 0)} in / {result['usage'].get('output_tokens', 0)} out"
          f"{' (cached)' if result['cached'] else ''}")
truth = result["ground_truth"]
print(f"Ground truth: {truth['service']} / {truth['fault']}")
