"""Step 4b: AI investigation with guardrails (guide C6).

The model only sees the evidence pack. It must cite evidence IDs, choose services from the
candidate list and a fault from a fixed list, and reply in JSON. validate() rejects anything
made up. Responses are cached (hash of provider + model + prompt), so repeats are free.
"""
import hashlib
import http.client
import json
import re
import socket
import threading
import time
from urllib.parse import urlparse

import requests


from .config import CONFIG, FAULT_TYPES, model_name, SNAPSHOT_DIR, IS_SERVERLESS
from .anomaly import infer_fault
from .evidence import evidence_ids
from .loader import normalize_service

ALLOWED_FAULTS = set(FAULT_TYPES) | {"unknown"}

SYSTEM_PROMPT = """You are a senior Site Reliability Engineer investigating an incident in a microservice
e-commerce application (frontend, cart, checkout, payment, currency, email, shipping, recommendation,
ad, product catalog, redis). Exactly one service had one injected fault. Find it.

Rules:
1. Use ONLY the evidence pack. Never invent services, signals or evidence IDs.
2. Every ranked cause must cite evidence IDs from the pack (M = metric, T = trace, L = log).
3. Failures propagate: callers of a broken service also look abnormal, often with a BIGGER z-score.
   The largest number is not automatically the culprit. Prefer the service whose OWN resource signals
   (cpu, mem, disk, socket) explain the others, or whose anomaly has the EARLIEST onset.
   frontend calls almost every service, so frontend latency is usually a symptom.
4. Choose services only from candidate_services.
5. fault must be one of: cpu, mem, disk, socket, delay, loss, unknown.
   Hints: cpu = the service's own cpu rises sharply; mem = its own mem climbs steadily;
   disk = its own disk I/O rises; socket = its own open-socket count rises;
   delay = its own latency rises (and its callers' latency) while its cpu/mem/disk stay normal;
   loss = errors, failed or retried calls, latency spikes and lower throughput without resource changes.
6. Give EXACTLY 3 ranked causes, three different services, most likely first, each with a confidence
   between 0 and 1. Even when you are sure about #1, still rank the next two most likely services
   (fewer than 3 only if candidate_services has fewer than 3 services).

Reply with JSON only, no prose and no markdown fences, in exactly this shape:
{
  "summary": "2-3 sentences in plain English",
  "ranked_causes": [
    {"service": "...", "fault": "...", "confidence": 0.0, "evidence": ["M1", "T2"],
     "reasoning": "why this is the cause and not a symptom"}
  ],
  "timeline": [{"time": "T+16s", "event": "..."}],
  "suggested_actions": ["..."],
  "how_to_confirm": ["..."]
}"""

CHAT_PROMPT = """You are the incident-investigation assistant inside an SRE dashboard. Answer the
engineer's question about THIS incident using only the evidence pack, the statistics-only ranking and the
diagnosis below. Cite evidence IDs (M1, T2, L3) for every factual claim. If the evidence cannot answer
the question, say so plainly. Be concise: short paragraphs or bullets, at most about 150 words.
Do not guess at the ground truth; you do not know it."""

_FAULT_SYNONYMS = {
    "memory": "mem", "memory leak": "mem", "oom": "mem", "cpu hog": "cpu", "cpu exhaustion": "cpu",
    "disk io": "disk", "disk i/o": "disk", "diskio": "disk", "io": "disk",
    "sockets": "socket", "socket exhaustion": "socket",
    "latency": "delay", "network delay": "delay", "network latency": "delay",
    "packet loss": "loss", "network loss": "loss", "errors": "loss",
}

class LLMError(RuntimeError):
    pass


class LLMCancelled(LLMError):
    """The dashboard moved on to another incident, so this AI call was abandoned."""


class CancelToken:
    """Lets another thread abort a running model call. Shutting the socket down wakes a read that is
    blocked while Ollama is still processing the prompt, and Ollama stops when the client disconnects."""

    def __init__(self):
        self._event = threading.Event()
        self.sock = None

    @property
    def cancelled(self) -> bool:
        return self._event.is_set()

    def cancel(self) -> None:
        self._event.set()
        sock = self.sock
        if sock is not None:
            try:
                sock.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass

    def check(self) -> None:
        if self.cancelled:
            raise LLMCancelled("cancelled")


# ---------------------------------------------------------------- providers

GEMINI_URL = "https://generativelanguage.googleapis.com/v1beta/models/{model}:streamGenerateContent"
# Google answers 500/502/503/504 when the model is overloaded ("high demand"): temporary, so retry.
GEMINI_RETRY_STATUS = {500, 502, 503, 504}
GEMINI_RETRY_WAITS = (2, 4, 8)          # seconds between attempts: 4 attempts, at most ~14 s of waiting


class _GeminiBusy(Exception):
    def __init__(self, status: int, body: str):
        super().__init__(status)
        self.status, self.body = status, body


def _gemini_error(status: int, body: str) -> LLMError:
    try:
        error = json.loads(body).get("error", {})
        message, reason = error.get("message", body[:300]), error.get("status", "")
    except ValueError:
        message, reason = body[:300], ""
    where = "the hosting settings (e.g. Vercel → Settings → Environment Variables)" if IS_SERVERLESS else ".env"
    if status in (400, 401, 403) and ("API key" in message or reason in ("UNAUTHENTICATED", "PERMISSION_DENIED")):
        return LLMError(f"Gemini rejected the API key: check GEMINI_API_KEY in {where}. ({message[:160]})")
    if status == 404:
        return LLMError(f"Gemini model '{CONFIG.gemini_model}' is not available: set GEMINI_MODEL in {where}. "
                        f"({message[:200]})")
    if status == 429:
        return LLMError("Gemini rate limit / free-tier quota hit: wait a minute and retry "
                        "(finished cases are cached).")
    if status in GEMINI_RETRY_STATUS:
        return LLMError(f"Gemini is overloaded right now (Google returned {status}: '{message[:120]}'), "
                        f"even after {len(GEMINI_RETRY_WAITS)} retries. This is on Google's side and usually "
                        "passes within a minute or two: press Retry. If it keeps happening, set GEMINI_MODEL "
                        f"to another model in {where}.")
    return LLMError(f"Gemini API error {status}: {message[:300]}")


def gemini_request(system: str, messages: list[dict], json_mode: bool = True,
                   cancel: CancelToken | None = None, on_token=None) -> tuple[str, dict]:
    """Google Gemini API (AI Studio key), streamed over server-sent events."""
    if not CONFIG.gemini_api_key:
        where = "the hosting settings (e.g. Vercel → Settings → Environment Variables)" if IS_SERVERLESS else ".env"
        raise LLMError(f"No Gemini API key: set GEMINI_API_KEY in {where}, or pick 'none'.")
    config = {"temperature": 0, "maxOutputTokens": 8192}
    if json_mode:
        config["responseMimeType"] = "application/json"
    payload = {
        "systemInstruction": {"parts": [{"text": system}]},
        "contents": [{"role": "model" if m["role"] == "assistant" else "user", "parts": [{"text": m["content"]}]}
                     for m in messages],
        "generationConfig": config,
    }

    def attempt():
        try:
            response = requests.post(GEMINI_URL.format(model=CONFIG.gemini_model), params={"alt": "sse"},
                                     headers={"x-goog-api-key": CONFIG.gemini_api_key}, json=payload,
                                     stream=True, timeout=(10, 180))
        except requests.RequestException as exc:
            raise LLMError(f"Could not reach the Gemini API: {type(exc).__name__}") from exc
        parts, usage, finish, blocked = [], {"input_tokens": 0, "output_tokens": 0}, None, None
        with response:
            if response.status_code in GEMINI_RETRY_STATUS:
                raise _GeminiBusy(response.status_code, response.text)
            if response.status_code >= 400:
                raise _gemini_error(response.status_code, response.text)
            try:
                for line in response.iter_lines(decode_unicode=True):
                    if cancel:
                        cancel.check()
                    if not line or not line.startswith("data:"):
                        continue
                    chunk = json.loads(line[5:])
                    if chunk.get("error"):
                        code = int(chunk["error"].get("code", 500))
                        if code in GEMINI_RETRY_STATUS and not parts:    # nothing shown yet: safe to retry
                            raise _GeminiBusy(code, json.dumps(chunk))
                        raise _gemini_error(code, json.dumps(chunk))
                    blocked = chunk.get("promptFeedback", {}).get("blockReason") or blocked
                    for candidate in chunk.get("candidates", [])[:1]:
                        finish = candidate.get("finishReason") or finish
                        for part in candidate.get("content", {}).get("parts", []):
                            if part.get("text") and not part.get("thought"):
                                parts.append(part["text"])
                                if on_token:
                                    on_token(part["text"])
                    meta = chunk.get("usageMetadata")
                    if meta:
                        # thinking tokens are billed as output, so they count towards the cost
                        usage = {"input_tokens": meta.get("promptTokenCount", 0),
                                 "output_tokens": meta.get("candidatesTokenCount", 0) + meta.get("thoughtsTokenCount", 0)}
            except requests.RequestException as exc:
                raise LLMError(f"The Gemini stream broke off: {type(exc).__name__}") from exc
        return parts, usage, finish, blocked

    for wait in (*GEMINI_RETRY_WAITS, None):
        try:
            parts, usage, finish, blocked = attempt()
            break
        except _GeminiBusy as busy:
            if wait is None:
                raise _gemini_error(busy.status, busy.body) from None
            if cancel:                          # wait, but give up at once if the user moves on
                if cancel._event.wait(wait):
                    raise LLMCancelled("cancelled")
            else:
                time.sleep(wait)
    if blocked or finish in ("SAFETY", "PROHIBITED_CONTENT", "BLOCKLIST", "SPII"):
        raise LLMError(f"Gemini declined this request ({blocked or finish})")
    return "".join(parts), usage


def ollama_request(system: str, messages: list[dict], json_mode: bool = True,
                   cancel: CancelToken | None = None, on_token=None) -> tuple[str, dict]:
    """Streams the answer over a socket we control, so a call can be cancelled at any moment."""
    payload = {
        "model": CONFIG.ollama_model,
        "messages": [{"role": "system", "content": system}] + messages,
        "stream": True,
        "options": {"temperature": 0, "num_ctx": 8192},
    }
    if json_mode:
        payload["format"] = "json"
    url = urlparse(CONFIG.ollama_url)
    conn_cls = http.client.HTTPSConnection if url.scheme == "https" else http.client.HTTPConnection
    conn = conn_cls(url.hostname or "localhost", url.port or (443 if url.scheme == "https" else 11434), timeout=900)
    try:
        conn.connect()
    except OSError as exc:
        if IS_SERVERLESS:
            raise LLMError("Ollama runs on your own computer, so it is not available in the hosted demo "
                           "(answers saved before deploying still show). Pick 'gemini' (set "
                           "GEMINI_API_KEY in the hosting settings) or 'none'.") from exc
        raise LLMError(f"Ollama is not reachable at {CONFIG.ollama_url}: start the Ollama app") from exc
    if cancel:
        cancel.sock = conn.sock
    parts, usage = [], {"input_tokens": 0, "output_tokens": 0}
    try:
        if cancel:
            cancel.check()
        conn.request("POST", (url.path.rstrip("/") or "") + "/api/chat", body=json.dumps(payload),
                     headers={"Content-Type": "application/json"})
        response = conn.getresponse()
        if response.status == 404:
            raise LLMError(f"Ollama model '{CONFIG.ollama_model}' not found: run `ollama pull {CONFIG.ollama_model}`")
        if response.status >= 400:
            raise LLMError(f"Ollama HTTP {response.status}: {response.read()[:300].decode(errors='replace')}")
        for line in response:
            if cancel:
                cancel.check()
            line = line.strip()
            if not line:
                continue
            chunk = json.loads(line)
            if chunk.get("error"):
                raise LLMError(f"Ollama error: {chunk['error']}")
            piece = chunk.get("message", {}).get("content", "")
            parts.append(piece)
            if piece and on_token:
                on_token(piece)
            if chunk.get("done"):
                usage = {"input_tokens": chunk.get("prompt_eval_count", 0), "output_tokens": chunk.get("eval_count", 0)}
    except LLMError:
        raise
    except Exception as exc:                    # socket shut down by cancel(), or a real failure
        if cancel and cancel.cancelled:
            raise LLMCancelled("cancelled") from exc
        raise LLMError(f"Ollama request failed: {exc}") from exc
    finally:
        conn.close()
    if cancel:
        cancel.check()
    return "".join(parts), usage


def _call(provider: str, system: str, messages: list[dict], json_mode: bool = True,
          cancel: CancelToken | None = None, on_token=None) -> tuple[str, dict]:
    """on_token(text) receives the answer as it is generated (both providers stream)."""
    if cancel:
        cancel.check()
    if provider == "gemini":
        return gemini_request(system, messages, json_mode, cancel, on_token)
    if provider == "ollama":
        return ollama_request(system, messages, json_mode, cancel, on_token)
    raise LLMError(f"Unknown AI provider '{provider}'")


# ---------------------------------------------------------------- parsing & guardrails

def extract_json(text: str) -> dict:
    text = re.sub(r"^```(?:json)?|```$", "", text.strip(), flags=re.M).strip()
    start, end = text.find("{"), text.rfind("}")
    if start < 0 or end <= start:
        raise ValueError("Model response did not contain JSON")
    return json.loads(text[start:end + 1])


def _as_list(value) -> list:
    if value is None:
        return []
    if isinstance(value, list):
        return value
    if isinstance(value, str):
        return [value] if value.strip() else []
    return [value]


def normalize_report(report: dict) -> dict:
    """Tidy the model's JSON into one shape (lists stay lists, synonyms map to fault names)."""
    causes = []
    for cause in _as_list(report.get("ranked_causes")):
        if not isinstance(cause, dict):
            continue
        fault = str(cause.get("fault", "unknown")).strip().lower()
        fault = _FAULT_SYNONYMS.get(fault, fault)
        cited = cause.get("evidence", [])
        if isinstance(cited, str):
            cited = re.findall(r"[MTL]\d+", cited.upper())
        cited = [str(c).strip().upper() for c in _as_list(cited) if str(c).strip()]
        confidence = cause.get("confidence")
        try:
            confidence = float(confidence)
            confidence = confidence / 100 if confidence > 1 else confidence
        except (TypeError, ValueError):
            confidence = None
        causes.append({"service": normalize_service(cause.get("service", "")), "fault": fault,
                       "confidence": confidence, "evidence": cited,
                       "reasoning": str(cause.get("reasoning", "")).strip()})
    timeline = []
    for item in _as_list(report.get("timeline")):
        if isinstance(item, dict):
            when = item.get("time") or item.get("onset") or item.get("t") or ""
            what = item.get("event") or item.get("description") or item.get("signal") or json.dumps(item)
            timeline.append({"time": str(when), "event": str(what)})
        else:
            timeline.append({"time": "", "event": str(item)})
    return {
        "summary": str(report.get("summary", "")).strip(),
        "ranked_causes": causes,
        "timeline": timeline,
        "suggested_actions": [str(a) for a in _as_list(report.get("suggested_actions"))],
        "how_to_confirm": [str(a) for a in _as_list(report.get("how_to_confirm"))],
    }


def validate(report: dict, evidence: dict) -> list[str]:
    """Guardrails: flag made-up services, unknown evidence IDs, missing citations, invalid faults."""
    problems = []
    services = set(evidence["candidate_services"])
    ids = evidence_ids(evidence)
    causes = report.get("ranked_causes", [])
    if not causes:
        problems.append("no ranked causes returned")
    elif len(causes) < min(3, len(services)):
        problems.append(f"only {len(causes)} ranked cause(s) returned, 3 requested")
    named = [c.get("service") for c in causes]
    for name in sorted({n for n in named if named.count(n) > 1}):
        problems.append(f"service ranked more than once: {name}")
    for cause in causes:
        name = cause.get("service") or "?"
        if name not in services:
            problems.append(f"hallucinated service: {name}")
        if cause.get("fault") not in ALLOWED_FAULTS:
            problems.append(f"invalid fault for {name}: {cause.get('fault')}")
        if not cause.get("evidence"):
            problems.append(f"no evidence cited for {name}")
        for evidence_id in cause.get("evidence", []):
            if evidence_id not in ids:
                problems.append(f"unknown evidence ID: {evidence_id}")
    return problems


# ---------------------------------------------------------------- reports

_ACTIONS = {
    "cpu": ("Check {s} CPU throttling and recent busy loops; scale out or raise its CPU limit.",
            "Compare {s} CPU usage against its quota (kubectl top pod) and profile the hot path."),
    "mem": ("Restart or scale {s} to relieve memory pressure; look for a leak in recent changes.",
            "Watch {s} working-set memory over time; a steady climb without release confirms a leak."),
    "disk": ("Find the process doing heavy disk I/O in {s}; move or throttle it.",
             "Check {s} disk read/write bytes per second and I/O wait on its node."),
    "socket": ("Look for connection leaks in {s}; check connection pooling and timeouts.",
               "Count open sockets / file descriptors in {s} (ss -s, lsof)."),
    "delay": ("Inspect network latency to and from {s} (service mesh, tc rules, node network).",
              "Compare {s} server-side latency with its callers' client-side latency in traces."),
    "loss": ("Check packet loss and retransmits on {s}'s network path; look at mesh retries and errors.",
             "Look for TCP retransmits and failed/retried calls to {s} in traces and mesh metrics."),
    "unknown": ("Inspect the top-ranked service {s} first and verify the signal source.",
                "Compare pre- and post-alert metrics and logs of {s}."),
}


def rule_based_report(baseline: list[dict], evidence: dict, metric_items: list[dict], trace_items: list[dict]) -> dict:
    """Report built from statistics only (AI disabled), so the dashboard always has something to show."""
    items = evidence["metrics"] + evidence["traces"] + evidence["logs"]
    causes = []
    for entry in baseline[:3]:
        service = entry["service"]
        cited = [i["id"] for i in items if i["service"] == service][:5]
        fault = infer_fault(service, metric_items, trace_items)
        causes.append({"service": service, "fault": fault, "confidence": None, "evidence": cited,
                       "reasoning": f"Strongest statistical anomaly: {entry['signal']} at z = {entry['z']:g} "
                                    f"(onset T+{entry['onset']}s). Fault guessed from the service's own strongest signal."})
    ordered = sorted((i for i in evidence["metrics"] + evidence["traces"] if i.get("onset")),
                     key=lambda i: int(i["onset"].replace("T", "").replace("s", "")))
    timeline = [{"time": i["onset"], "event": f"{i['service']} {i['signal']} abnormal (z = {i['z']:g}, {i['id']})"}
                for i in ordered[:6]]
    top = causes[0] if causes else {"service": "unknown", "fault": "unknown"}
    act, confirm = _ACTIONS.get(top["fault"], _ACTIONS["unknown"])
    summary = (f"Statistics-only ranking: {top['service']} shows the strongest anomaly"
               + (f", pointing to a {top['fault']} fault." if top["fault"] != "unknown" else ".")
               if causes else "No signal crossed the anomaly threshold.")
    return {"summary": summary, "ranked_causes": causes, "timeline": timeline,
            "suggested_actions": [act.format(s=top["service"])],
            "how_to_confirm": [confirm.format(s=top["service"])]}


def _cache_key(*parts: str) -> str:
    return hashlib.sha256("\n\x1e".join(parts).encode()).hexdigest()


def _cache_file(evidence: dict, provider: str):
    provider = provider.lower()
    user = "EVIDENCE PACK:\n" + json.dumps(evidence, indent=1)
    return CONFIG.cache_dir / f"{_cache_key(provider, model_name(provider), SYSTEM_PROMPT, user)}.json", user


def cached_investigation(evidence: dict, provider: str) -> dict | None:
    """The cached diagnosis for this exact evidence pack, or None. Never calls a model.
    Looks in cache/ first, then in the answers shipped with snapshot/ (hosted demo)."""
    cache_file, _ = _cache_file(evidence, provider)
    if not cache_file.exists():
        cache_file = SNAPSHOT_DIR / "ai" / cache_file.name
    if not cache_file.exists():
        return None
    stored = json.loads(cache_file.read_text(encoding="utf-8"))
    return {"report": normalize_report(stored["report"]), "usage": stored.get("usage", {}),
            "cached": True, "model": model_name(provider)}


def investigate(evidence: dict, provider: str, cancel: CancelToken | None = None) -> dict:
    """Ask the model for a diagnosis. Returns {report, usage, cached, model}."""
    provider = provider.lower()
    model = model_name(provider)
    cached = cached_investigation(evidence, provider)
    if cached:
        return cached
    cache_file, user = _cache_file(evidence, provider)

    messages = [{"role": "user", "content": user}]
    usage_total = {"input_tokens": 0, "output_tokens": 0}
    last_error = None
    for attempt in range(2):                      # retry once if the JSON is invalid
        text, usage = _call(provider, SYSTEM_PROMPT, messages, cancel=cancel)
        for key in usage_total:
            usage_total[key] += int(usage.get(key) or 0)
        try:
            raw = extract_json(text)
            break
        except (ValueError, json.JSONDecodeError) as exc:
            last_error = exc
            messages = messages + [{"role": "assistant", "content": text[:4000]},
                                   {"role": "user", "content": "That was not valid JSON. Reply again with the JSON object only."}]
    else:
        raise LLMError(f"Model returned invalid JSON twice: {last_error}")

    CONFIG.cache_dir.mkdir(parents=True, exist_ok=True)
    cache_file.write_text(json.dumps({"provider": provider, "model": model, "report": raw,
                                      "usage": usage_total}, indent=2), encoding="utf-8")
    return {"report": normalize_report(raw), "usage": usage_total, "cached": False, "model": model}


def chat_context(evidence: dict, baseline: list[dict], report: dict) -> str:
    """Compact JSON context for the chat. A local model reads the prompt at ~20 tokens/s on a CPU, so
    every token counts: no indentation, and only the parts of the diagnosis a question can be about."""
    diagnosis = {
        "summary": report.get("summary", ""),
        "ranked_causes": [{k: c.get(k) for k in ("service", "fault", "confidence", "evidence", "reasoning")}
                          for c in report.get("ranked_causes", [])[:3]],
        "timeline": report.get("timeline", [])[:6],
    }
    ranking = [f"{b['service']} {b['signal']} z={b['z']:g} onset T+{b['onset']}s" for b in baseline[:5]]
    return json.dumps({"evidence_pack": evidence, "statistics_only_ranking": ranking, "diagnosis": diagnosis},
                      separators=(",", ":"), ensure_ascii=False)


def chat(question: str, history: list[dict], context: str, provider: str,
         on_token=None, cancel: CancelToken | None = None) -> dict:
    """Grounded Q&A about one incident for the dashboard's chat panel. The system prompt is identical
    for every question about the same incident, so Ollama reuses its prompt cache for follow-ups."""
    provider = provider.lower()
    if provider == "none":
        raise LLMError("The AI engine is set to 'none'. Pick gemini or ollama in the top bar to chat.")
    system = CHAT_PROMPT + "\n\nCONTEXT:\n" + context
    messages = [{"role": m["role"], "content": str(m["content"])[:4000]}
                for m in history[-8:] if m.get("role") in ("user", "assistant") and m.get("content")]
    while messages and messages[0]["role"] != "user":
        messages.pop(0)
    messages.append({"role": "user", "content": question[:2000]})
    text, usage = _call(provider, system, messages, json_mode=False, cancel=cancel, on_token=on_token)
    text = text.strip()
    if not text:
        raise LLMError("The model returned an empty answer; try asking again.")
    return {"answer": text, "usage": usage, "model": model_name(provider)}
