from dataclasses import dataclass
from pathlib import Path
import os
from dotenv import load_dotenv

load_dotenv()

ROOT = Path(__file__).resolve().parents[1]


@dataclass(frozen=True)
class Config:
    data_dir: Path = Path(os.getenv("DATA_DIR", ROOT / "data" / "RE2-OB"))
    cache_dir: Path = ROOT / "cache"
    results_dir: Path = ROOT / "results"
    llm_provider: str = os.getenv("LLM_PROVIDER", "none").lower()
    anthropic_api_key: str = os.getenv("ANTHROPIC_API_KEY", "")
    anthropic_model: str = os.getenv("ANTHROPIC_MODEL", "claude-sonnet-5-5")
    ollama_url: str = os.getenv("OLLAMA_URL", "http://localhost:11434")
    ollama_model: str = os.getenv("OLLAMA_MODEL", "llama3.1:8b")
    normal_minutes: int = 10
    after_minutes: int = 5
    z_threshold: float = 3.0
    log_spike_ratio: float = 5.0


CONFIG = Config()
