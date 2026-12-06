import argparse
import json
import sys
from pathlib import Path
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from src.config import CONFIG
from src.loader import list_cases
from src.pipeline import analyze

parser = argparse.ArgumentParser()
parser.add_argument("index", nargs="?", type=int, default=0)
parser.add_argument("--provider", default=None)
parser.add_argument("--sources", default="metrics,logs,traces")
parser.add_argument("--show-evidence", action="store_true")
args = parser.parse_args()

cases = list_cases(CONFIG.data_dir)
if not cases:
    raise SystemExit(f"No cases found under {CONFIG.data_dir}")
result = analyze(cases[args.index], provider=args.provider or CONFIG.llm_provider, sources=args.sources)

if args.show_evidence:
    print(json.dumps(result["evidence"], indent=2))
else:
    print("\n--- Diagnosis ---")
    print(result["report"].get("summary", ""))
    causes = result["report"].get("ranked_causes", [])
    for rank, cause in enumerate(causes, 1):
        print(f"#{rank} {cause.get('service', '-'):<20} {cause.get('fault', '-'):12} conf={cause.get('confidence', '-')}")
        print(f" evidence={cause.get('evidence', [])}")
    print("Stats baseline top-3:", result["baseline"][:3])
    print("Guardrail problems:", result["guardrail_problems"])
    truth = result["ground_truth"]
    print(f"Ground truth: {truth['service']} / {truth['fault']}")
