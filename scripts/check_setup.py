import sys
from pathlib import Path
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import importlib.util
from src.config import CONFIG
from src.loader import list_cases


print("1) Python")
print(f"[OK] Python {__import__('platform').python_version()} (need 3.10+)")
print("\n2) Packages")
for package in ("pandas", "numpy", "streamlit", "requests", "anthropic", "drain3"):
    found = importlib.util.find_spec(package)
    print(f"[{'OK' if found else 'MISSING'}] {package}")

print("\n3) Dataset")
cases = list_cases(CONFIG.data_dir)
print(f"[{'OK' if cases else 'MISSING'}] {len(cases)} failure cases under {CONFIG.data_dir}")

print(f"\n4) AI provider: {CONFIG.llm_provider}")
if CONFIG.llm_provider == "anthropic":
    print(f"[{'OK' if CONFIG.anthropic_api_key else 'MISSING'}] ANTHROPIC_API_KEY")
elif CONFIG.llm_provider == "ollama":
    print(f"[INFO] OLLAMA_URL={CONFIG.ollama_url} model={CONFIG.ollama_model}")
else:
    print("[OK] AI disabled; statistics-only mode")

if CONFIG.llm_provider == "anthropic" and "--ping" in sys.argv:
    from src.llm import anthropic_request
    print("Calling API...")
    try:
        text = anthropic_request("Reply with exactly: pong")
        print("API call worked:", text)
    except Exception as exc:
        print("API call failed:", exc)
        raise SystemExit(1)
