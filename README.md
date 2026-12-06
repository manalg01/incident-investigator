# AI-Powered Incident Investigator

Automated root-cause analysis (RCA) for microservice incidents, evaluated on the public
**RCAEval RE2-OB** benchmark (90 injected failures in Google's Online Boutique, ground truth known).

The pipeline collects metrics, logs and traces, puts them on one timeline, detects what became
abnormal with statistics, compresses that into a small evidence pack, and asks an LLM
(Google Gemini or a local Ollama model) to reason about cause vs. symptom. Every claim must cite an
evidence ID, and guardrails reject made-up services or evidence.

```
1 Collect        src/loader.py       metrics (simple_metrics.csv), logs, traces, alert time
2 Normalize      src/loader.py       one clock (Unix s), one service naming scheme
                 src/logparse.py     ~170k log lines -> a few dozen Drain3 templates
3 Detect         src/anomaly.py      z-score vs the 10-min pre-alert normal (5 s rolling median)
                                     + statistics-only baseline ranking
4 Investigate    src/evidence.py     ~2-4K-char evidence pack with IDs, leak check
                 src/llm.py          Gemini / Ollama, JSON answer, guardrails, cache
5 Report         app.py + web/       dashboard, Markdown report, integrated chat
                 scripts/evaluate.py AC@1, AC@3, fault-type accuracy vs ground truth
```

## Setup (Windows PowerShell)

```powershell
py -3.12 -m venv .venv
.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
Copy-Item .env.example .env        # then pick LLM_PROVIDER = gemini | ollama | none
```

Extract `RE2-OB.zip` (Zenodo record 14590730) so that
`data/RE2-OB/checkoutservice_cpu/1/inject_time.txt` exists.

## Commands

```powershell
python scripts/check_setup.py              # add --ping for one tiny real AI call
python scripts/explore.py 0                # look inside a case
python scripts/run_case.py 0 --provider none
python scripts/run_case.py 0 --provider none --show-evidence   # exactly what the AI sees
python scripts/run_case.py 0               # with the AI from .env
python app.py                              # dashboard at http://localhost:8501
python scripts/evaluate.py --provider none # statistics-only baseline, all 90 cases
python scripts/evaluate.py --limit 10      # quick AI check
python scripts/evaluate.py                 # full AI run
python scripts/evaluate.py --sources metrics          # ablation
python scripts/evaluate.py --sources metrics,logs
python scripts/evaluate.py --filter /2     # repetition 2 only (honest test split)
python scripts/evaluate.py --provider gemini --model gemini-3.1-flash-lite
```

If port 8501 is taken (for example by an old Streamlit app), `app.py` picks the next free port
and prints it.

## Deploying (Vercel or similar)

The raw dataset (8 GB) cannot go to a hosting service, so the app ships a small `snapshot/`
(~4 MB: the precomputed steps 1-3 for all 90 incidents, saved AI answers and evaluation results)
and uses it automatically when `data/` is missing.

```powershell
python scripts/make_snapshot.py    # re-run after new AI runs or evaluations
git add snapshot; git commit -m "Update snapshot"; git push
```

On the host: set `GEMINI_API_KEY` (and optionally `LLM_PROVIDER=gemini`) as environment
variables for live AI answers and chat. Ollama runs only on your own computer, and evaluations need
the raw dataset, so both are local-only; the hosted dashboard says so instead of failing.

## Dashboard

Dark operator-style single-page app (FastAPI + vanilla JS, no build step, works offline):

| View | Shows |
|---|---|
| 1 Overview | probable root cause, fault, confidence, agreement with baseline, ground-truth check, data volumes |
| 2 Timeline | z-scores of the strongest signals around the alert, who-broke-first onsets, raw values, trace latency, log volume |
| 3 Anomalies | metric / trace / log evidence tables (cited rows marked) and the raw evidence pack |
| 4 AI Report | ranked causes with reasoning and evidence chips, timeline, actions, how to confirm, guardrails, Markdown download |
| 5 Evaluation | results table across runs, per-fault chart, service x fault result matrix, per-case table, run evaluations from the UI |
| 6 Pipeline | the 5-step diagram with live numbers for the current incident |

Top bar: incident picker (`[` `]`), AI engine, data sources (ablation), ground-truth toggle (`g`,
keep it off for a blind demo). `c` opens the integrated chat, which answers questions about the
current incident using only its evidence pack. Keys `1`-`6` switch views.

## Results

| Method | Data | AC@1 | AC@3 | Fault-type acc. |
|---|---|---|---|---|
| Statistics-only baseline | M+T+L | 72.2% | 98.9% | 40.0% |
| Llama 3.1 8B (Ollama) | M+T+L | run `python scripts/evaluate.py --provider ollama` | | |
| Gemini 3.5 Flash-Lite | M+T+L | run `python scripts/evaluate.py --provider gemini` | | |

The Evaluation view in the dashboard builds this table automatically from `results/`.

## Honest-evaluation rules

- The AI never sees the folder name, case ID or absolute timestamps (`assert_no_leak`).
- AI failures during evaluation count as misses; they are never dropped.
- If you tune the prompt, tune on repetition 1 and report on repetitions 2 and 3 (`--filter /2`).

## Data citation

L. Pham et al. *RCAEval: A Benchmark for Root Cause Analysis of Microservice Systems with
Telemetry Data.* WWW 2025. Dataset: Zenodo 10.5281/zenodo.14590730 (CC BY 4.0).
