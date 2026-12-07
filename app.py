"""Step 5: the investigation dashboard (guide B7 / C8).

  python app.py                  # opens http://localhost:8501
  python app.py --port 9000 --no-browser

A small FastAPI server runs the pipeline and serves a single-page dashboard from web/.
No build step and no internet needed (fonts, charts and icons are all local).
"""
import argparse
import collections
import csv
import json
import os
import queue
import subprocess
import sys
import threading
import time
import webbrowser
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))

import requests
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, PlainTextResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from src.config import CONFIG, PROVIDERS, FAULT_TYPES, IS_SERVERLESS, SNAPSHOT_DIR, canonical_sources, model_name
from src.loader import list_cases, case_label, ground_truth, dataset_mode
from src.pipeline import analyze
from src.llm import chat as llm_chat, chat_context, cached_investigation, CancelToken, LLMError, LLMCancelled

WEB = ROOT / "web"
app = FastAPI(title="Incident Investigator", docs_url="/api/docs")
app.mount("/static", StaticFiles(directory=WEB), name="static")

CASES = list_cases(CONFIG.data_dir)
DATASET = dataset_mode(CONFIG.data_dir)    # raw | snapshot (hosted demo) | none
# On a hosting service Ollama (a program on your own computer) cannot be reached, unless OLLAMA_URL
# points somewhere public; evaluations need the raw CSVs. Only offer what can actually work.
_LOCAL_OLLAMA = any(h in CONFIG.ollama_url for h in ("localhost", "127.0.0.1", "0.0.0.0", "[::1]"))
AVAILABLE = [p for p in PROVIDERS if p != "ollama" or not (IS_SERVERLESS and _LOCAL_OLLAMA)]
CAN_EVALUATE = DATASET == "raw" and not IS_SERVERLESS


def _default_provider() -> str:
    provider = CONFIG.llm_provider if CONFIG.llm_provider in AVAILABLE else "none"
    if provider == "none" and IS_SERVERLESS and CONFIG.gemini_api_key:
        provider = "gemini"                  # hosted with a key: show AI answers by default
    return provider


# ---------------------------------------------------------------- live-AI rate limit (hosted only)
# A public link would otherwise let anyone spend the Gemini quota. Cached answers are always free;
# only calls that reach the model count. Kept in memory, so the limit is per server instance: a
# speed bump, not a billing guarantee (for that, cap the quota in Google AI Studio / Cloud console).
#   AI_LIMIT_PER_HOUR  live AI calls per visitor (IP) per hour   (default 10; 0 = cached answers only)
#   AI_LIMIT_PER_DAY   live AI calls per server instance per day (default 200)
AI_LIMIT_PER_HOUR = int(os.getenv("AI_LIMIT_PER_HOUR", "10"))
AI_LIMIT_PER_DAY = int(os.getenv("AI_LIMIT_PER_DAY", "200"))
_ai_calls: dict[str, collections.deque] = collections.defaultdict(collections.deque)
_ai_calls_all: collections.deque = collections.deque()
_ai_calls_lock = threading.Lock()


def _client_ip(request: Request | None) -> str:
    if request is None:
        return "local"
    forwarded = request.headers.get("x-forwarded-for", "")
    return forwarded.split(",")[0].strip() or (request.client.host if request.client else "unknown")


def _take_ai_call(client: str) -> str | None:
    """Count one live AI call. Returns None when allowed, otherwise the reason it is refused."""
    if not IS_SERVERLESS:
        return None                          # your own computer: no limit
    if AI_LIMIT_PER_HOUR <= 0:
        return "Live AI calls are turned off on this demo: only saved answers are shown."
    now = time.time()
    with _ai_calls_lock:
        mine = _ai_calls[client]
        while mine and now - mine[0] > 3600:
            mine.popleft()
        while _ai_calls_all and now - _ai_calls_all[0] > 86400:
            _ai_calls_all.popleft()
        if len(_ai_calls_all) >= AI_LIMIT_PER_DAY:
            return "This demo has used its daily AI allowance: the statistics-only report is shown. Try again tomorrow."
        if len(mine) >= AI_LIMIT_PER_HOUR:
            wait = int((3600 - (now - mine[0])) // 60) + 1
            return (f"AI limit reached ({AI_LIMIT_PER_HOUR} live AI calls per hour per visitor): "
                    f"the statistics-only report is shown. Try again in about {wait} min.")
        mine.append(now)
        _ai_calls_all.append(now)
    return None


_results: dict[tuple, dict] = {}          # finished results, per (case, provider, model, sources)
_jobs: dict[tuple, dict] = {}             # background AI investigations
_jobs_lock = threading.Lock()
_ai_slot = threading.Lock()               # one local-model call at a time (it is CPU-bound)
_chat_waiting = [0]                       # chat questions waiting for the slot: they go first


def _case(index: int) -> Path:
    if not 0 <= index < len(CASES):
        raise HTTPException(404, f"No case #{index}; {len(CASES)} cases found under {CONFIG.data_dir}")
    return CASES[index]


def _key(index: int, provider: str, sources: str) -> tuple:
    provider = provider.lower()
    if provider not in PROVIDERS:
        raise HTTPException(400, f"provider must be one of {PROVIDERS}")
    try:
        sources = canonical_sources(sources)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    _case(index)
    return (index, provider, model_name(provider), sources)


def _job_slot() -> None:
    """Take the model slot for an investigation, but let waiting chat questions go first."""
    while True:
        _ai_slot.acquire()
        if not _chat_waiting[0]:
            return
        _ai_slot.release()
        time.sleep(0.25)


def _ai_worker(key: tuple, job: dict) -> None:
    index, provider, _, sources = key
    while True:
        _job_slot()                          # waits while an earlier job or a chat answer finishes
        try:
            if job.get("abandoned"):
                job["status"] = "cancelled"
                return
            job["status"], job["started"] = "running", time.time()
            try:
                result = analyze(CASES[index], provider=provider, sources=sources, fallback=True, cancel=job["cancel"])
            except LLMCancelled:
                if job.get("preempted") and not job.get("abandoned"):
                    # paused for a chat question: start over once the chat answer is done
                    job.update(status="queued", started=None, preempted=False, cancel=CancelToken(),
                               queued=time.time())
                    continue
                job["status"] = "cancelled"
                return
            except Exception as exc:
                job.update(status="error", error=f"{type(exc).__name__}: {exc}")
                return
        finally:
            _ai_slot.release()
        break
    if result["ai_error"]:
        job.update(status="error", error=result["ai_error"])
    else:
        _results[key] = result
        job.update(status="done", finished=time.time())


def _start_ai(key: tuple, retry: bool = False) -> dict:
    """Start (or reuse) the AI job for this key. The latest request wins: jobs for incidents the
    user has moved away from are cancelled, so they never queue up behind each other."""
    with _jobs_lock:
        for other_key, other in _jobs.items():
            if other_key != key and other["status"] in ("queued", "running"):
                other["abandoned"] = True
                other["cancel"].cancel()
                if other["status"] == "queued":       # never started: report it at once
                    other["status"] = "cancelled"
        job = _jobs.get(key)
        if job and (job["status"] in ("queued", "running", "done") or (job["status"] == "error" and not retry)):
            return job
        job = {"status": "queued", "queued": time.time(), "started": None, "error": None, "cancel": CancelToken()}
        _jobs[key] = job
        threading.Thread(target=_ai_worker, args=(key, job), daemon=True).start()
        return job


def _job_info(job: dict | None) -> dict:
    if not job:
        return {"status": "idle"}
    since = job["started"] or job["queued"]
    return {"status": job["status"], "error": job["error"], "elapsed": round(time.time() - since, 1)}


def _run(index: int, provider: str, sources: str, retry: bool = False, client: str = "local") -> dict:
    """Return immediately: the AI result if it is finished or cached, otherwise the statistics-only
    result marked mode='ai-pending' while the AI investigation runs in the background."""
    key = _key(index, provider, sources)
    if key in _results:
        return _results[key]
    provider, sources = key[1], key[3]
    stats = analyze(CASES[index], provider="none", sources=sources)        # fast: prepare() is cached
    if provider == "none":
        _results[key] = stats
        return stats
    if cached_investigation(stats["evidence"], provider) is not None:      # answered before: instant
        result = analyze(CASES[index], provider=provider, sources=sources, fallback=True)
        if not result["ai_error"]:
            _results[key] = result
            return result
    if IS_SERVERLESS:                       # no background work on serverless hosts: answer inline
        refused = _take_ai_call(client)
        if refused:                          # rate-limited: statistics-only report, not cached
            return {**stats, "provider": provider, "model": model_name(provider), "mode": "rules-fallback",
                    "ai_error": refused}
        result = analyze(CASES[index], provider=provider, sources=sources, fallback=True)
        if not result["ai_error"]:
            _results[key] = result
        return result
    job = _start_ai(key, retry)
    if job["status"] == "done" and key in _results:
        return _results[key]
    return {**stats, "provider": provider, "model": model_name(provider), "mode": "ai-pending",
            "ai_job": _job_info(job), "ai_error": job["error"] if job["status"] == "error" else None}


# ---------------------------------------------------------------- API

class AnalyzeRequest(BaseModel):
    case: int = 0
    provider: str = CONFIG.llm_provider
    sources: str = "metrics,traces,logs"
    retry: bool = False


class ChatRequest(AnalyzeRequest):
    question: str = Field(min_length=1, max_length=2000)
    history: list[dict] = []


@app.get("/")
def index():
    return FileResponse(WEB / "index.html")


@app.get("/api/config")
def config():
    return {
        "provider": _default_provider(),
        "providers": AVAILABLE,
        "all_providers": list(PROVIDERS),    # the UI shows the others greyed out, with the reason
        "models": {p: model_name(p) for p in AVAILABLE},
        "can_evaluate": CAN_EVALUATE,
        "ai_limit_per_hour": AI_LIMIT_PER_HOUR if IS_SERVERLESS else None,
        "gemini_key_set": bool(CONFIG.gemini_api_key),
        "sources": ["metrics", "traces", "logs"],
        "faults": list(FAULT_TYPES),
        "data_dir": str(CONFIG.data_dir),
        "case_count": len(CASES),
        "dataset": DATASET,
        "hosted": IS_SERVERLESS,
        "snapshot_dir": str(SNAPSHOT_DIR),
        "snapshot_found": (SNAPSHOT_DIR / "cases.json").exists(),
        "thresholds": {"z": CONFIG.z_threshold, "normal_minutes": CONFIG.normal_minutes,
                       "after_minutes": CONFIG.after_minutes, "smooth_seconds": CONFIG.smooth_seconds,
                       "log_spike_ratio": CONFIG.log_spike_ratio},
    }


@app.get("/api/health")
def health():
    ollama = {"reachable": False, "models": [], "available": "ollama" in AVAILABLE}
    if "ollama" not in AVAILABLE:
        return {"ollama": ollama, "ollama_model": CONFIG.ollama_model,
                "gemini_key_set": bool(CONFIG.gemini_api_key), "gemini_model": CONFIG.gemini_model}
    try:
        tags = requests.get(f"{CONFIG.ollama_url.rstrip('/')}/api/tags", timeout=2).json()
        ollama = {"reachable": True, "models": [m["name"] for m in tags.get("models", [])], "available": True}
    except Exception:
        pass
    return {"ollama": ollama, "ollama_model": CONFIG.ollama_model,
            "gemini_key_set": bool(CONFIG.gemini_api_key), "gemini_model": CONFIG.gemini_model}


@app.get("/api/cases")
def cases():
    out = []
    for i, case in enumerate(CASES):
        service, fault = ground_truth(case)
        out.append({"index": i, "label": case_label(case), "service": service, "fault": fault,
                    "repetition": int(case.name)})
    return out


@app.post("/api/analyze")
def api_analyze(body: AnalyzeRequest, request: Request):
    try:
        return _run(body.case, body.provider, body.sources, body.retry, client=_client_ip(request))
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(500, f"{type(exc).__name__}: {exc}") from exc


@app.get("/api/ai/status")
def ai_status(case: int = 0, provider: str = CONFIG.llm_provider, sources: str = "metrics,traces,logs"):
    """Polled by the dashboard while an AI investigation runs; includes the result once done."""
    key = _key(case, provider, sources)
    if key in _results:
        return {"status": "done", "result": _results[key]}
    return _job_info(_jobs.get(key))


@app.post("/api/chat")
def api_chat(body: ChatRequest, request: Request):
    """Streams the answer as NDJSON lines: {"type": "status" | "token" | "done" | "error", ...}.
    A chat question jumps ahead of a background AI investigation on the local model (which is paused
    and restarted afterwards), so the person asking never waits minutes for an unrelated job."""
    client = _client_ip(request)
    result = _run(body.case, body.provider, body.sources, client=client)
    if body.provider.lower() != "none" and (refused := _take_ai_call(client)):
        raise HTTPException(429, refused)
    context = chat_context(result["evidence"], result["baseline"], result["report"])
    provider = body.provider.lower()
    local = provider == "ollama"
    events: queue.Queue = queue.Queue()
    cancel = CancelToken()

    def work():
        took_slot = False
        try:
            if local:
                with _jobs_lock:
                    _chat_waiting[0] += 1
                    running = [j for k, j in _jobs.items() if k[1] == "ollama" and j["status"] == "running"]
                    for job in running:
                        job["preempted"] = True
                        job["cancel"].cancel()
                if running:
                    events.put({"type": "status", "text": "Pausing the background AI investigation…"})
                _ai_slot.acquire()
                took_slot = True
            events.put({"type": "status", "text": "Reading the evidence…" if local else "Asking the model…"})
            answer = llm_chat(body.question, body.history, context, provider,
                              on_token=lambda t: events.put({"type": "token", "text": t}), cancel=cancel)
            events.put({"type": "done", **answer})
        except LLMCancelled:
            pass
        except LLMError as exc:
            events.put({"type": "error", "text": str(exc)})
        except Exception as exc:
            events.put({"type": "error", "text": f"{type(exc).__name__}: {exc}"})
        finally:
            if took_slot:
                _ai_slot.release()
            if local:
                with _jobs_lock:
                    _chat_waiting[0] -= 1
            events.put(None)

    threading.Thread(target=work, daemon=True).start()

    def stream():
        try:
            while (item := events.get()) is not None:
                yield json.dumps(item) + "\n"
        finally:                              # browser went away: stop generating
            cancel.cancel()

    return StreamingResponse(stream(), media_type="application/x-ndjson",
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


def _usage_line(result: dict) -> str:
    usage = result.get("usage") or {}
    if result["mode"] != "ai":
        return "none (no AI call)"
    tokens_in, tokens_out = int(usage.get("input_tokens") or 0), int(usage.get("output_tokens") or 0)
    return (f"{tokens_in:,} in / {tokens_out:,} out ({tokens_in + tokens_out:,} total)"
            + (", served from cache" if result.get("cached") else ""))


def _markdown(result: dict, reveal: bool, index: int) -> str:
    report = result["report"]
    lines = [f"# Incident investigation report", "",
             f"- **Incident:** {result['case'] if reveal else f'case #{index}'}",
             f"- **Engine:** {result['provider']} ({result['model']}), mode `{result['mode']}`",
             f"- **Data sources:** {result['sources']}",
             f"- **Tokens:** {_usage_line(result)}",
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
              reveal: bool = False, request: Request = None):
    result = _run(case, provider, sources, client=_client_ip(request))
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


def _results_dir() -> Path:
    """results/ when it has runs, otherwise the copy shipped in snapshot/ (hosted demo)."""
    if any(CONFIG.results_dir.glob("eval_*.csv")):
        return CONFIG.results_dir
    return SNAPSHOT_DIR / "results"


@app.get("/api/evaluations")
def evaluations():
    runs = []
    results_dir = _results_dir()
    for path in sorted(results_dir.glob("eval_*.csv"), key=lambda p: p.stat().st_mtime, reverse=True):
        name = path.stem[len("eval_"):]
        rows = _read_csv(path)
        if not rows:
            continue
        summary_path = results_dir / f"summary_{name}.json"
        if summary_path.exists():
            summary = json.loads(summary_path.read_text(encoding="utf-8"))
        else:  # results from an older evaluate.py: compute what we can
            mean = lambda k: round(sum(float(r.get(k) or 0) for r in rows) / len(rows), 3)
            summary = {"name": name, "cases": len(rows),
                       **{k: mean(k) for k in ("ac1", "ac3", "fault_ok", "baseline_ac1", "baseline_ac3") if k in rows[0]}}
        by_fault_path = results_dir / f"by_fault_{name}.csv"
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
    if not CAN_EVALUATE:
        raise HTTPException(400, "Evaluations need the raw dataset, so they run only on your own computer "
                                 "(python scripts/evaluate.py). The hosted demo shows the saved results.")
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


def _launched_by_streamlit() -> bool:
    if "streamlit" not in sys.modules:
        return False
    try:
        from streamlit.runtime import exists
        return exists()
    except Exception:
        return False


if __name__ == "__main__" and _launched_by_streamlit():
    # `streamlit run app.py` (the old way) would quietly start a second, stale copy of the server
    import streamlit as st
    st.error("This dashboard is no longer a Streamlit app. Close this tab, stop Streamlit (Ctrl+C) "
             "and run:  python app.py  — then open the address it prints.")
    st.stop()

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
