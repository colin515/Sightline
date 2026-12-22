"""Run from the project root with python -m scripts.verify."""

import json
import subprocess
import sys
import time
from pathlib import Path

from bench.router_latency import bench

reports = Path("docs/verification")
reports.mkdir(parents=True, exist_ok=True)
results = {}
for tool, cmd in {
    "pytest": [
        "pytest",
        "-v",
        f"--junitxml={reports}/junit.xml",
        "--cov=sightline",
        f"--cov-report=xml:{reports}/coverage.xml",
        "--cov-report=term",
    ],
    "ruff": ["ruff", "check", "."],
    "mypy": ["mypy", "sightline"],
}.items():
    start = time.perf_counter()
    run = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    results[tool] = {"exit": run.returncode, "seconds": round(time.perf_counter() - start, 3)}
    (reports / f"{tool}.txt").write_text(run.stdout, encoding="utf-8")
    print(run.stdout[-450:])
results["router"] = bench()
(reports / "results.json").write_text(json.dumps(results, indent=2), encoding="utf-8")
print(results)
sys.exit(int(any(results[k]["exit"] for k in ("pytest", "ruff", "mypy"))))
