# AI-Powered Incident Investigator

A local RCA pipeline for the RCAEval RE2-OB benchmark. It loads metrics, logs, and traces,
detects abnormal signals, builds an evidence-only prompt, optionally asks an LLM for a diagnosis,
and validates all responses before display.

## Setup

```powershell
py -3.12 -m venv .venv
.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
Copy-Item .env.example .env
```

Place the extracted RCAEval data in `data/RE2-OB`.

## Commands

```powershell
python scripts/check_setup.py
python scripts/explore.py
python scripts/run_case.py 0 --provider none
streamlit run app.py
python scripts/evaluate.py --provider none
python scripts/evaluate.py --limit 10
python scripts/evaluate.py
```
