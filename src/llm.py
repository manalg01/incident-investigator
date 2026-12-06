import hashlib
import json
from pathlib import Path
import requests

from .config import CONFIG

SYSTEM_PROMPT = """You are a senior SRE investigating a microservice incident.
Use only the supplied evidence. Do not mention any service or evidence ID outside the pack.
Failures propagate, so prefer the service with earliest onset and direct CPU, memory, disk,
socket, or first-hop latency/resource signals over a caller that is only secondarily slow.
Choose a fault from cpu, mem, disk, socket, delay, loss, unknown.
Return JSON only with: summary, ranked_causes (service, fault, confidence, evidence, reasoning),
timeline, suggested_actions, how_to_confirm."""


def _prompt(evidence: dict) -> str:
    return SYSTEM_PROMPT + "\n\nEVIDENCE:\n" + json.dumps(evidence, indent=2)


def anthropic_request(prompt: str) -> str:
    if not CONFIG.anthropic_api_key:
        raise RuntimeError("ANTHROPIC_API_KEY is not set")
    try:
        from anthropic import Anthropic
    except ImportError as exc:
        raise RuntimeError("anthropic package is not installed") from exc
    client = Anthropic(api_key=CONFIG.anthropic_api_key)
    response = client.messages.create(
        model=CONFIG.anthropic_model,
        max_tokens=1200,
        temperature=0,
        messages=[{"role": "user", "content": prompt}],
    )
    return response.content[0].text


def ollama_request(prompt: str) -> str:
    response = requests.post(
        f"{CONFIG.ollama_url.rstrip('/')}/api/generate",
        json={"model": CONFIG.ollama_model, "prompt": prompt, "stream": False, "options": {"temperature": 0}},
        timeout=600,
    )
    response.raise_for_status()
    return response.json()["response"]


def extract_json(text: str) -> dict:
    text = text.strip()
    if text.startswith("{"):
        return json.loads(text)
    start, end = text.find("{"), text.rfind("}")
    if start >= 0 and end > start:
        return json.loads(text[start:end + 1])
    raise ValueError("Model response did not contain JSON")


def validate(report: dict, evidence: dict) -> list[str]:
    problems = []
    services = set(evidence["candidate_services"])
    evidence_ids = {item["id"] for key in ("metrics", "traces", "logs") for item in evidence[key]}
    allowed_faults = {"cpu", "mem", "disk", "socket", "delay", "loss", "unknown"}
    for cause in report.get("ranked_causes", []):
        if cause.get("service") not in services:
            problems.append(f"hallucinated service: {cause.get('service')}")
        if cause.get("fault") not in allowed_faults:
            problems.append(f"invalid fault: {cause.get('fault')}")
        cited = cause.get("evidence", [])
        if isinstance(cited, str):
            cited = [part.strip() for part in cited.replace(",", " ").split() if part.strip()]
        elif not isinstance(cited, list):
            cited = []
        if not cited:
            problems.append(f"missing evidence for {cause.get('service')}")
        for evidence_id in cited:
            if evidence_id not in evidence_ids:
                problems.append(f"unknown evidence ID: {evidence_id}")
    return problems


def rule_based_report(baseline, metric_items, trace_items, log_items) -> dict:
    ranked = []
    for rank, service in enumerate(baseline[:3], 1):
        evidence = [item["id"] for item in metric_items if item["service"] == service][:4]
        evidence += [item["id"] for item in trace_items if item["service"] == service][:2]
        ranked.append({"service": service, "fault": "unknown", "confidence": None,
                       "evidence": evidence, "reasoning": "Ranked by strongest statistical anomaly."})
    return {"summary": "Rule-based ranking (AI disabled).",
            "ranked_causes": ranked,
            "timeline": ["Anomalies detected after the alert time"],
            "suggested_actions": ["Inspect the top-ranked service and verify the signal source"],
            "how_to_confirm": "Compare pre/post-alert metrics and service logs"}


def investigate(evidence: dict, provider: str = None) -> dict:
    provider = (provider or CONFIG.llm_provider).lower()
    prompt = _prompt(evidence)
    key = hashlib.sha256(prompt.encode()).hexdigest()
    cache_file = CONFIG.cache_dir / f"{key}.json"
    CONFIG.cache_dir.mkdir(parents=True, exist_ok=True)
    if cache_file.exists():
        return json.loads(cache_file.read_text())
    if provider in ("none", "rule", "statistics"):
        raise ValueError("AI provider is disabled")
    raw = anthropic_request(prompt) if provider == "anthropic" else ollama_request(prompt)
    try:
        report = extract_json(raw)
    except Exception:
        raw = anthropic_request(prompt) if provider == "anthropic" else ollama_request(prompt)
        report = extract_json(raw)
    cache_file.write_text(json.dumps(report, indent=2))
    return report
