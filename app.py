"""Step 5: the investigation dashboard (guide B7 / C8).

  python app.py                  # opens http://localhost:8501
  python app.py --port 9000 --no-browser

A small FastAPI server runs the pipeline and serves a single-page dashboard from web/.
No build step and no internet needed (fonts, charts and icons are all local).
"""
import argparse
import csv
import json
import subprocess
import sys
import threading
import time
import webbrowser
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))

import requests
from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse, PlainTextResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from src.config import CONFIG, PROVIDERS, FAULT_TYPES, canonical_sources, model_name
from src.loader import list_cases, case_label, ground_truth
from src.pipeline import analyze
from src.llm import chat as llm_chat, LLMError

WEB = ROOT / "web"
app = FastAPI(title="Incident Investigator", docs_url="/api/docs")
app.mount("/static", StaticFiles(directory=WEB), name="static")

CASES = list_cases(CONFIG.data_dir)
_results: dict[tuple, dict] = {}
_locks: dict[tuple, threading.Lock] = {}
_locks_guard = threading.Lock()


def _case(index: int) -> Path:
    if not 0 <= index < len(CASES):
        raise HTTPException(404, f"No case #{index}; {len(CASES)} cases found under {CONFIG.data_dir}")
    return CASES[index]


def _run(index: int, provider: str, sources: str) -> dict:
    """Analyze once per (case, provider, model, sources); concurrent requests wait for the first."""
    provider = provider.lower()
    if provider not in PROVIDERS:
        raise HTTPException(400, f"provider must be one of {PROVIDERS}")
    try:
        sources = canonical_sources(sources)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    key = (index, provider, model_name(provider), sources)
    with _locks_guard:
        lock = _locks.setdefault(key, threading.Lock())
    with lock:
        if key not in _results:
            result = analyze(_case(index), provider=provider, sources=sources, fallback=True)
            # An AI failure is shown but not cached, so a retry (e.g. after starting Ollama) works.
            if result["ai_error"]:
                return result
            _results[key] = result
        return _results[key]


# ---------------------------------------------------------------- API

class AnalyzeRequest(BaseModel):
    case: int = 0
    provider: str = CONFIG.llm_provider
    sources: str = "metrics,traces,logs"


class ChatRequest(AnalyzeRequest):
    question: str = Field(min_length=1, max_length=2000)
    history: list[dict] = []


@app.get("/")
def index():
    return FileResponse(WEB / "index.html")


@app.get("/api/config")
def config():
    return {
        "provider": CONFIG.llm_provider if CONFIG.llm_provider in PROVIDERS else "none",
        "providers": list(PROVIDERS),
        "models": {p: model_name(p) for p in PROVIDERS},
        "anthropic_key_set": bool(CONFIG.anthropic_api_key),
        "sources": ["metrics", "traces", "logs"],
        "faults": list(FAULT_TYPES),
        "data_dir": str(CONFIG.data_dir),
        "case_count": len(CASES),
        "thresholds": {"z": CONFIG.z_threshold, "normal_minutes": CONFIG.normal_minutes,
                       "after_minutes": CONFIG.after_minutes, "smooth_seconds": CONFIG.smooth_seconds,
                       "log_spike_ratio": CONFIG.log_spike_ratio},
    }


@app.get("/api/health")
def health():
    ollama = {"reachable": False, "models": []}
    try:
        tags = requests.get(f"{CONFIG.ollama_url.rstrip('/')}/api/tags", timeout=2).json()
        ollama = {"reachable": True, "models": [m["name"] for m in tags.get("models", [])]}
    except Exception:
        pass
    return {"ollama": ollama, "ollama_model": CONFIG.ollama_model,
            "anthropic_key_set": bool(CONFIG.anthropic_api_key), "anthropic_model": CONFIG.anthropic_model}


@app.get("/api/cases")
def cases():
    out = []
    for i, case in enumerate(CASES):
        service, fault = ground_truth(case)
        out.append({"index": i, "label": case_label(case), "service": service, "fault": fault,
                    "repetition": int(case.name)})
    return out


@app.post("/api/analyze")
def api_analyze(body: AnalyzeRequest):
    try:
        return _run(body.case, body.provider, body.sources)
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(500, f"{type(exc).__name__}: {exc}") from exc


@app.post("/api/chat")
def api_chat(body: ChatRequest):
    result = _run(body.case, body.provider, body.sources)
    context = {"evidence_pack": result["evidence"],
               "statistics_only_ranking": result["baseline"][:5],
               "diagnosis": result["report"]}
    try:
        return llm_chat(body.question, body.history, context, body.provider)
    except LLMError as exc:
        raise HTTPException(400, str(exc)) from exc
    except Exception as exc:
        raise HTTPException(500, f"{type(exc).__name__}: {exc}") from exc


def _markdown(result: dict, reveal: bool, index: int) -> str:
    report = result["report"]
    lines = [f"# Incident investigation report", "",
             f"- **Incident:** {result['case'] if reveal else f'case #{index}'}",
             f"- **Engine:** {result['provider']} ({result['model']}), mode `{result['mode']}`",
             f"- **Data sources:** {result['sources']}",
             f"- **Generated:** {time.strftime('%Y-%m-%d %H:%M')}", "",
             "## Summary", "", report.get("summary", ""), "", "## Ranked root causes", ""]
    for rank, cause in enumerate(report.get("ranked_causes", []), 1):
        conf = cause.get("confidence")
        conf = f"{conf:.0%}" if isinstance(conf, (int, float)) else "n/a"
        lines += [f"### {rank}. {cause['service']} — {cause['fault']} (confidence {conf})", "",
                  cause.get("reasoning", ""), "", f"Evidence: {', '.join(cause.get('evidence', [])) or 'none'}", ""]
    lines += ["## Timeline", ""] + [f"- **{t.get('time', '')}** {t.get('event', '')}" for t in report.get("timeline", [])]
    lines += ["", "## Suggested actions", ""] + [f"- {a}" for a in report.get("suggested_actions", [])]
    lines += ["", "## How to confirm", ""] + [f"- {a}" for a in report.get("how_to_confirm", [])]
    lines += ["", "## Statistics-only baseline", ""] + [
        f"{i}. {b['service']} ({b['signal']}, z = {b['z']:g}, onset T+{b['onset']}s)" for i, b in enumerate(result["baseline"][:5], 1)]
    lines += ["", "## Guardrails", ""] + ([f"- {p}" for p in result["guardrail_problems"]] or ["- No problems found"])
    if result.get("ai_error"):
        lines += ["", f"> AI call failed, rule-based report shown instead: {result['ai_error']}"]
    if reveal:
        gt = result["ground_truth"]
        lines += ["", "## Ground truth (evaluation only)", "", f"{gt['service']} / {gt['fault']}"]
    lines += ["", "## Evidence pack (exactly what the AI received)", "", "```json",
              json.dumps(result["evidence"], indent=2), "```", ""]
    return "\n".join(lines)


@app.get("/api/report.md")
def report_md(case: int = 0, provider: str = CONFIG.llm_provider, sources: str = "metrics,traces,logs",
              reveal: bool = False):
    result = _run(case, provider, sources)
    name = f"incident_report_{case_label(CASES[case]).replace('/', '_') if reveal else 'case' + str(case)}.md"
    return PlainTextResponse(_markdown(result, reveal, case), media_type="text/markdown",
                             headers={"Content-Disposition": f'attachment; filename="{name}"'})


# ---------------------------------------------------------------- evaluation results

def _num(value):
    try:
        number = float(value)
        return int(number) if number.is_integer() else number
    except (TypeError, ValueError):
        return value


def _read_csv(path: Path) -> list[dict]:
    with path.open(encoding="utf-8") as handle:
        return [{k: _num(v) for k, v in row.items()} for row in csv.DictReader(handle)]


@app.get("/api/evaluations")
def evaluations():
    runs = []
    for path in sorted(CONFIG.results_dir.glob("eval_*.csv"), key=lambda p: p.stat().st_mtime, reverse=True):
        name = path.stem[len("eval_"):]
        rows = _read_csv(path)
        if not rows:
            continue
        summary_path = CONFIG.results_dir / f"summary_{name}.json"
        if summary_path.exists():
            summary = json.loads(summary_path.read_text(encoding="utf-8"))
        else:  # results from an older evaluate.py: compute what we can
            mean = lambda k: round(sum(float(r.get(k) or 0) for r in rows) / len(rows), 3)
            summary = {"name": name, "cases": len(rows),
                       **{k: mean(k) for k in ("ac1", "ac3", "fault_ok", "baseline_ac1", "baseline_ac3") if k in rows[0]}}
        by_fault_path = CONFIG.results_dir / f"by_fault_{name}.csv"
        runs.append({"name": name, "summary": summary, "rows": rows,
                     "by_fault": _read_csv(by_fault_path) if by_fault_path.exists() else []})
    return runs


class EvalRequest(BaseModel):
    provider: str = "none"
    sources: str = "metrics,traces,logs"
    limit: int | None = None
    filter: str | None = None


_eval = {"process": None, "lines": [], "command": None, "started": None, "returncode": None}


def _pump(process):
    for raw in process.stdout:
        _eval["lines"].append(raw.rstrip())
        del _eval["lines"][:-400]
    _eval["returncode"] = process.wait()


@app.post("/api/evaluations/run")
def run_evaluation(body: EvalRequest):
    if _eval["process"] is not None and _eval["process"].poll() is None:
        raise HTTPException(409, "An evaluation is already running")
    if body.provider not in PROVIDERS:
        raise HTTPException(400, f"provider must be one of {PROVIDERS}")
    command = [sys.executable, "-u", str(ROOT / "scripts" / "evaluate.py"), "--provider", body.provider,
               "--sources", canonical_sources(body.sources)]
    if body.limit:
        command += ["--limit", str(int(body.limit))]
    if body.filter:
        command += ["--filter", body.filter]
    process = subprocess.Popen(command, cwd=ROOT, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                               text=True, encoding="utf-8", errors="replace")
    _eval.update(process=process, lines=[], command=" ".join(command[2:]).replace(str(ROOT) + "\\", ""),
                 started=time.time(), returncode=None)
    threading.Thread(target=_pump, args=(process,), daemon=True).start()
    return {"started": True}


@app.get("/api/evaluations/status")
def evaluation_status():
    process = _eval["process"]
    running = process is not None and process.poll() is None
    done = total = 0
    for line in reversed(_eval["lines"]):
        if line.startswith("[") and "/" in line.split("]")[0]:
            done, total = (int(x) for x in line[1:line.index("]")].split("/"))
            break
    return {"running": running, "command": _eval["command"], "lines": _eval["lines"][-60:],
            "done": done, "total": total, "returncode": _eval["returncode"],
            "elapsed": round(time.time() - _eval["started"], 1) if _eval["started"] else 0}


@app.post("/api/evaluations/stop")
def stop_evaluation():
    process = _eval["process"]
    if process is not None and process.poll() is None:
        process.terminate()
    return {"stopped": True}


if __name__ == "__main__":
    import uvicorn

    parser = argparse.ArgumentParser()
    parser.add_argument("--port", type=int, default=8501)
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--no-browser", action="store_true")
    args = parser.parse_args()
    if not CASES:
        print(f"WARNING: no dataset found at {CONFIG.data_dir}. Extract RE2-OB.zip into data/RE2-OB.")

    def port_free(port: int) -> bool:
        # Something already answering on the port (e.g. an old Streamlit dashboard) means busy.
        # A connect probe is used because on Windows a second bind can succeed alongside it.
        import socket
        for family, host in ((socket.AF_INET, "127.0.0.1"), (socket.AF_INET6, "::1")):
            with socket.socket(family, socket.SOCK_STREAM) as probe:
                probe.settimeout(0.3)
                try:
                    if probe.connect_ex((host, port)) == 0:
                        return False
                except OSError:
                    pass
        return True

    requested = args.port
    while not port_free(args.port) and args.port < requested + 20:
        args.port += 1
    if args.port != requested:
        print(f"Port {requested} is busy (another app is using it), using {args.port} instead.", flush=True)
    url = f"http://localhost:{args.port}"
    print(f"Incident Investigator dashboard: {url}  (Ctrl+C to stop)", flush=True)
    if not args.no_browser:
        threading.Timer(1.5, lambda: webbrowser.open(url)).start()
    uvicorn.run(app, host=args.host, port=args.port, log_level="warning")
