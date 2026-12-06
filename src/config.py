"""All tunable settings in one place (guide C1). Values can be overridden in .env."""
from dataclasses import dataclass
from pathlib import Path
import os

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parents[1]
load_dotenv(ROOT / ".env")


# Serverless hosts (Vercel, AWS Lambda): read-only code folder, no raw dataset, no background work.
IS_SERVERLESS = bool(os.getenv("VERCEL") or os.getenv("AWS_LAMBDA_FUNCTION_NAME"))
SNAPSHOT_DIR = ROOT / "snapshot"          # precomputed results for hosting (scripts/make_snapshot.py)


def _path(value: str) -> Path:
    path = Path(value)
    return path if path.is_absolute() else ROOT / path


@dataclass(frozen=True)
class Config:
    data_dir: Path = _path(os.getenv("DATA_DIR", "data/RE2-OB"))
    cache_dir: Path = Path("/tmp/rca-cache") if IS_SERVERLESS else ROOT / "cache"
    results_dir: Path = ROOT / "results"
    llm_provider: str = os.getenv("LLM_PROVIDER", "none").lower()
    gemini_api_key: str = os.getenv("GEMINI_API_KEY") or os.getenv("GOOGLE_API_KEY", "")
    gemini_model: str = os.getenv("GEMINI_MODEL", "gemini-3.5-flash-lite")
    ollama_url: str = os.getenv("OLLAMA_URL", "http://localhost:11434")
    ollama_model: str = os.getenv("OLLAMA_MODEL", "llama3.1:8b")
    normal_minutes: int = 10        # window before the alert treated as "normal"
    after_minutes: int = 5          # window after the alert that is searched for anomalies
    z_threshold: float = 3.0        # 3-sigma rule
    smooth_seconds: int = 5         # rolling median removes one-off blips
    log_spike_ratio: float = 5.0    # a log template must grow 5x to count as a spike
    top_metrics: int = 15           # evidence pack sizes
    top_traces: int = 10
    top_logs: int = 15


CONFIG = Config()

FAULT_TYPES = ("cpu", "mem", "disk", "socket", "delay", "loss")
PROVIDERS = ("gemini", "ollama", "none")
SOURCES = ("metrics", "traces", "logs")


def model_name(provider: str) -> str:
    provider = (provider or "none").lower()
    if provider == "gemini":
        return CONFIG.gemini_model
    if provider == "ollama":
        return CONFIG.ollama_model
    return "rules"


def canonical_sources(sources: str) -> str:
    """'logs,metrics' -> 'metrics,logs' so file names and cache keys are stable."""
    chosen = {s.strip().lower() for s in str(sources).split(",") if s.strip()}
    unknown = chosen - set(SOURCES)
    if unknown:
        raise ValueError(f"Unknown source(s): {', '.join(sorted(unknown))}; use {', '.join(SOURCES)}")
    if not chosen:
        raise ValueError("Select at least one data source")
    return ",".join(s for s in SOURCES if s in chosen)


def run_name(provider: str, sources: str) -> str:
    """Name used for results files, e.g. 'gemini-gemini-3.5-flash-lite_metrics+traces+logs'."""
    provider = (provider or "none").lower()
    label = provider if provider == "none" else f"{provider}-{model_name(provider)}"
    label = label.replace(":", "-").replace("/", "-")
    return f"{label}_{canonical_sources(sources).replace(',', '+')}"
