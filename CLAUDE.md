# Incident Investigator — context for Claude Code

College project: AI-assisted root-cause analysis on the RCAEval RE2-OB benchmark (90 cases =
5 services x 6 faults x 3 repetitions). The folder name `<service>_<fault>/<rep>` is the ground truth.

## Architecture (5-step pipeline)
- `src/loader.py` — read `simple_metrics.csv` (preferred; raw `metrics.csv` counters are converted),
  `logs.csv` (precise time is `timestamp` in ns), `traces.csv` (µs). Normalizes service names.
- `src/logparse.py` — Drain3 templates; new / spike / disappeared / service-quiet changes.
- `src/anomaly.py` — z-scores vs 10-min normal, 5 s rolling median, onset; `signal_sigma` floors;
  statistics-only baseline; `infer_fault` maps a service's strongest own signal to a fault.
- `src/evidence.py` — evidence pack with IDs M/T/L, relative times, `assert_no_leak`.
- `src/llm.py` — prompt, Google Gemini (REST `streamGenerateContent`, SSE, `GEMINI_API_KEY`,
  default `gemini-3.5-flash-lite`) and Ollama (`/api/chat`, JSON mode, streamed), `normalize_report`, `validate` guardrails, cache in `cache/`.
- `src/pipeline.py` — `prepare()` (steps 1-3, cached in `cache/prepared/`, bump PREPARE_VERSION when
  detection changes) and `analyze()`.
- `app.py` — FastAPI server; `web/` — single-page dashboard (vanilla JS + SVG charts, no build step).
- `snapshot/` + `scripts/make_snapshot.py` — hosted mode: used when `data/` is missing (`IS_SERVERLESS` →
  cache in /tmp, AI inline instead of background jobs). Re-run make_snapshot after bumping PREPARE_VERSION.
- `scripts/evaluate.py` — writes `results/eval_*.csv`, `by_fault_*.csv`, `summary_*.json`.

## Rules
- Never let ground truth reach the AI; keep `assert_no_leak` passing.
- After changing detection, bump `PREPARE_VERSION` and re-run `python scripts/evaluate.py --provider none`.
- Quick check after any change: `python scripts/run_case.py 0 --provider none`.
- `.env`, `data/`, `cache/`, `results/` are git-ignored. Never commit API keys.
