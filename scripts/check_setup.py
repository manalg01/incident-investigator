"""Verify everything is installed (guide B3.3). Add --ping to make one tiny real AI call."""
import importlib.util
import platform
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from src.config import CONFIG
from src.loader import list_cases

ok = True


def line(status: str, text: str) -> None:
    global ok
    ok = ok and status != "FAIL"
    print(f"  [{status}]{' ' * (6 - len(status))}{text}")


print("1) Python")
version = sys.version_info
line("OK" if version >= (3, 10) else "FAIL", f"Python {platform.python_version()} (need 3.10+)")

print("2) Packages")
for package in ("pandas", "numpy", "pyarrow", "drain3", "fastapi", "uvicorn", "requests", "anthropic", "dotenv"):
    line("OK" if importlib.util.find_spec(package) else "FAIL", package)

print("3) Dataset")
cases = list_cases(CONFIG.data_dir)
line("OK" if cases else "FAIL", f"{len(cases)} failure cases found under {CONFIG.data_dir}")

print(f"4) AI provider: {CONFIG.llm_provider}")
if CONFIG.llm_provider == "anthropic":
    line("OK" if CONFIG.anthropic_api_key else "WARN",
         "ANTHROPIC_API_KEY is set in .env" if CONFIG.anthropic_api_key
         else "ANTHROPIC_API_KEY is empty (fine only if you used `ant auth login`)")
    line("INFO", f"model = {CONFIG.anthropic_model}")
elif CONFIG.llm_provider == "ollama":
    import requests
    try:
        tags = requests.get(f"{CONFIG.ollama_url.rstrip('/')}/api/tags", timeout=5).json()
        names = [m["name"] for m in tags.get("models", [])]
        line("OK" if CONFIG.ollama_model in names else "FAIL",
             f"Ollama reachable; model {CONFIG.ollama_model} {'available' if CONFIG.ollama_model in names else 'NOT pulled'}"
             f" (installed: {', '.join(names) or 'none'})")
    except Exception as exc:
        line("FAIL", f"Ollama not reachable at {CONFIG.ollama_url}: {exc}")
else:
    line("OK", "AI disabled; statistics-only mode")

if "--ping" in sys.argv and CONFIG.llm_provider in ("anthropic", "ollama"):
    from src.llm import _call, LLMError
    print("5) Live call")
    try:
        text, usage = _call(CONFIG.llm_provider, "Reply with exactly one word.",
                            [{"role": "user", "content": "Reply with exactly: pong"}], json_mode=False)
        line("OK", f"API call worked with {CONFIG.anthropic_model if CONFIG.llm_provider == 'anthropic' else CONFIG.ollama_model}: {text.strip()!r}")
    except LLMError as exc:
        line("FAIL", str(exc))

print("ALL GOOD" if ok else "SOMETHING NEEDS FIXING (see FAIL lines above)")
sys.exit(0 if ok else 1)
