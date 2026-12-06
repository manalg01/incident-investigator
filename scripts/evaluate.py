"""Evaluate the investigator over many incidents (guide B8 / C9).

Metrics: AC@1 (true service ranked first), AC@3 (in top 3), fault-type accuracy,
the same for the statistics-only baseline, guardrail problems, tokens and time.

  python scripts/evaluate.py --provider none                 # statistics-only baseline
  python scripts/evaluate.py --limit 10                      # quick AI check
  python scripts/evaluate.py                                 # full AI run
  python scripts/evaluate.py --sources metrics               # ablation
  python scripts/evaluate.py --filter /2                     # only repetition 2 (test split)
  python scripts/evaluate.py --provider anthropic --model claude-haiku-5-5
"""
import argparse
import csv
import json
import os
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
parser.add_argument("--provider", default=None, help="anthropic | ollama | none (default: LLM_PROVIDER in .env)")
parser.add_argument("--model", default=None, help="override ANTHROPIC_MODEL / OLLAMA_MODEL for this run")
parser.add_argument("--sources", default="metrics,traces,logs", help="comma list for ablation")
parser.add_argument("--limit", type=int, default=None, help="only the first N cases")
parser.add_argument("--filter", dest="case_filter", default=None,
                    help="'/2' or '\\2' = repetition 2; any other text = substring of the case name")
args = parser.parse_args()

if args.model:  # must be set before src.config is imported
    provider_hint = (args.provider or os.getenv("LLM_PROVIDER", "none")).lower()
    os.environ["OLLAMA_MODEL" if provider_hint == "ollama" else "ANTHROPIC_MODEL"] = args.model

from src.config import CONFIG, canonical_sources, run_name, model_name  # noqa: E402
from src.loader import list_cases, case_label  # noqa: E402
from src.pipeline import analyze  # noqa: E402
from src.anomaly import infer_fault  # noqa: E402

cases = list_cases(CONFIG.data_dir)
if args.case_filter:
    needle = args.case_filter.strip()
    if needle.lstrip("/\\").isdigit() and needle[0] in "/\\":
        cases = [c for c in cases if c.name == needle.lstrip("/\\")]
    else:
        cases = [c for c in cases if needle in case_label(c)]
if args.limit:
    cases = cases[:args.limit]
if not cases:
    raise SystemExit("No cases matched")

provider = (args.provider or CONFIG.llm_provider).lower()
sources = canonical_sources(args.sources)
name = run_name(provider, sources)
if args.case_filter or args.limit:
    tag = (args.case_filter or "").strip("/\\").replace("/", "-").replace("\\", "-")
    name += f"__{('f' + tag) if tag else ''}{('n' + str(args.limit)) if args.limit else ''}"
CONFIG.results_dir.mkdir(parents=True, exist_ok=True)

print(f"Evaluating {len(cases)} cases | provider={provider} model={model_name(provider)} sources={sources}", flush=True)
rows, started = [], time.time()
for index, case in enumerate(cases, 1):
    t0 = time.time()
    label = case_label(case)
    try:
        result = analyze(case, provider=provider, sources=sources)
        causes = result["report"].get("ranked_causes", [])
        predicted = [c["service"] for c in causes]
        truth = result["ground_truth"]
        baseline = [b["service"] for b in result["baseline"]]
        baseline_fault = infer_fault(baseline[0], result["metric_items"], result["trace_items"]) if baseline else "unknown"
        row = {
            "case": label,
            "truth_service": truth["service"],
            "truth_fault": truth["fault"],
            "predicted_service": predicted[0] if predicted else "",
            "predicted_fault": causes[0]["fault"] if causes else "unknown",
            "predicted_top3": " ".join(predicted[:3]),
            "confidence": causes[0].get("confidence") if causes else None,
            "ac1": int(predicted[:1] == [truth["service"]]),
            "ac3": int(truth["service"] in predicted[:3]),
            "fault_ok": int(bool(causes) and causes[0]["fault"] == truth["fault"]),
            "baseline_top3": " ".join(baseline[:3]),
            "baseline_ac1": int(baseline[:1] == [truth["service"]]),
            "baseline_ac3": int(truth["service"] in baseline[:3]),
            "baseline_fault_ok": int(baseline_fault == truth["fault"]),
            "guardrail_problems": len(result["guardrail_problems"]),
            "guardrail_detail": " | ".join(result["guardrail_problems"]),
            "input_tokens": result["usage"].get("input_tokens", 0),
            "output_tokens": result["usage"].get("output_tokens", 0),
            "cached": int(result["cached"]),
            "seconds": round(time.time() - t0, 2),
            "error": "",
        }
    except Exception as exc:  # counted as a miss, never silently dropped
        from src.loader import ground_truth
        service, fault = ground_truth(case)
        row = {"case": label, "truth_service": service, "truth_fault": fault, "predicted_service": "",
               "predicted_fault": "", "predicted_top3": "", "confidence": None, "ac1": 0, "ac3": 0, "fault_ok": 0,
               "baseline_top3": "", "baseline_ac1": 0, "baseline_ac3": 0, "baseline_fault_ok": 0,
               "guardrail_problems": 0, "guardrail_detail": "", "input_tokens": 0, "output_tokens": 0,
               "cached": 0, "seconds": round(time.time() - t0, 2), "error": f"{type(exc).__name__}: {exc}"}
    rows.append(row)
    mark = "ERR" if row["error"] else ("ok " if row["ac1"] else "-- ")
    print(f"[{index}/{len(cases)}] {mark} {label:<32} -> {row['predicted_service'] or row['error'][:60]}", flush=True)

fields = list(rows[0].keys())
csv_path = CONFIG.results_dir / f"eval_{name}.csv"
with csv_path.open("w", newline="", encoding="utf-8") as handle:
    writer = csv.DictWriter(handle, fieldnames=fields)
    writer.writeheader()
    writer.writerows(rows)


def mean(items, field):
    return round(sum(r[field] for r in items) / len(items), 3) if items else 0.0


by_fault = []
for fault in sorted({r["truth_fault"] for r in rows}):
    group = [r for r in rows if r["truth_fault"] == fault]
    by_fault.append({"fault": fault, "cases": len(group),
                     **{k: mean(group, k) for k in ("ac1", "ac3", "fault_ok", "baseline_ac1", "baseline_ac3", "baseline_fault_ok")}})
fault_path = CONFIG.results_dir / f"by_fault_{name}.csv"
with fault_path.open("w", newline="", encoding="utf-8") as handle:
    writer = csv.DictWriter(handle, fieldnames=list(by_fault[0].keys()))
    writer.writeheader()
    writer.writerows(by_fault)

ai_rows = [r for r in rows if not r["cached"] and not r["error"]]
tokens_in, tokens_out = sum(r["input_tokens"] for r in rows), sum(r["output_tokens"] for r in rows)
summary = {
    "name": name, "provider": provider, "model": model_name(provider), "sources": sources,
    "cases": len(rows), "errors": sum(1 for r in rows if r["error"]),
    **{k: mean(rows, k) for k in ("ac1", "ac3", "fault_ok", "baseline_ac1", "baseline_ac3", "baseline_fault_ok")},
    "guardrail_cases": sum(1 for r in rows if r["guardrail_problems"]),
    "input_tokens": tokens_in, "output_tokens": tokens_out,
    "tokens_per_case": round((tokens_in + tokens_out) / len(rows), 1),
    "seconds": round(time.time() - started, 1),
    "finished_at": time.strftime("%Y-%m-%d %H:%M:%S"),
    "filter": args.case_filter, "limit": args.limit,
}
(CONFIG.results_dir / f"summary_{name}.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")

print(f"\n=== {len(rows)} cases | {name} ===")
print(f"ac1                {summary['ac1']:.3f}   <- AI: true service ranked #1")
print(f"ac3                {summary['ac3']:.3f}   <- AI: true service in top 3")
print(f"fault_ok           {summary['fault_ok']:.3f}   <- AI: fault type correct")
print(f"baseline_ac1       {summary['baseline_ac1']:.3f}   <- statistics only")
print(f"baseline_ac3       {summary['baseline_ac3']:.3f}")
print(f"baseline_fault_ok  {summary['baseline_fault_ok']:.3f}")
print("By fault type:")
for f in by_fault:
    print(f"  {f['fault']:<7} n={f['cases']:<3} ac1={f['ac1']:.2f} ac3={f['ac3']:.2f} fault={f['fault_ok']:.2f} "
          f"| baseline ac1={f['baseline_ac1']:.2f}")
print(f"Tokens: {tokens_in:,} in / {tokens_out:,} out; guardrail problems in {summary['guardrail_cases']} cases; "
      f"errors {summary['errors']}")
print(f"Elapsed {summary['seconds']}s")
print("Saved", csv_path)
