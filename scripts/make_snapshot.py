"""Build snapshot/: everything the dashboard needs, without the 8 GB raw dataset (for hosting).

  python scripts/make_snapshot.py

Copies, for every case: the precomputed steps 1-3 (cache/prepared), the AI answers saved so far
(cache/*.json) and the evaluation results (results/). Commit snapshot/ and deploy; when data/ is
missing (e.g. on Vercel) the app serves these. Re-run after new AI runs or evaluations.
"""
import json
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from src.config import CONFIG, SNAPSHOT_DIR
from src.loader import list_cases, case_label, dataset_mode
from src.pipeline import prepare, PREPARE_VERSION

if dataset_mode(CONFIG.data_dir) != "raw":
    raise SystemExit(f"Needs the raw dataset under {CONFIG.data_dir}")

cases = list_cases(CONFIG.data_dir)
if SNAPSHOT_DIR.exists():
    shutil.rmtree(SNAPSHOT_DIR)
(SNAPSHOT_DIR / "prepared").mkdir(parents=True)
(SNAPSHOT_DIR / "ai").mkdir()
(SNAPSHOT_DIR / "results").mkdir()

for i, case in enumerate(cases, 1):
    prepare(case)                                             # makes sure the cache is current
    name = f"{case.parent.name}_{case.name}_v{PREPARE_VERSION}.json"
    shutil.copy2(CONFIG.cache_dir / "prepared" / name, SNAPSHOT_DIR / "prepared" / name)
    print(f"\r[{i}/{len(cases)}] {case_label(case)}      ", end="", flush=True)
print()

answers = 0
for path in CONFIG.cache_dir.glob("*.json"):                  # AI answers, keyed by evidence hash
    shutil.copy2(path, SNAPSHOT_DIR / "ai" / path.name)
    answers += 1

results = 0
for path in CONFIG.results_dir.glob("*"):
    if path.suffix in (".csv", ".json"):
        shutil.copy2(path, SNAPSHOT_DIR / "results" / path.name)
        results += 1

(SNAPSHOT_DIR / "cases.json").write_text(json.dumps(
    {"version": PREPARE_VERSION, "cases": [case_label(c) for c in cases]}, indent=1), encoding="utf-8")
size = sum(p.stat().st_size for p in SNAPSHOT_DIR.rglob("*") if p.is_file()) / 1e6
print(f"snapshot/: {len(cases)} cases, {answers} saved AI answers, {results} result files, {size:.1f} MB")
