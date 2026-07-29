#!/usr/bin/env python3
"""Run the whole prediction pipeline, from download to pred.csv.

The download step blocks until the JR East WAF lets us back in, so this can be
started once and left alone: every later step fires by itself the moment the
ridership pages land.

Steps that only need the standard library run on the system interpreter; the
modelling steps run on the project venv.
"""

from __future__ import annotations

import argparse
import os
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
VENV_PYTHON = ROOT / ".venv" / "bin" / "python"
LOG = ROOT / "artifacts" / "pipeline.log"


def log(message: str) -> None:
    line = f"[{time.strftime('%Y-%m-%dT%H:%M:%S')}] {message}"
    print(line, flush=True)
    LOG.parent.mkdir(parents=True, exist_ok=True)
    with LOG.open("a", encoding="utf-8") as handle:
        handle.write(line + "\n")


def run(step: str, command: list[str], required: bool = True) -> bool:
    log(f"STEP START {step}")
    environment = {**os.environ, "PYTHONPATH": str(ROOT / "src")}
    started = time.time()
    process = subprocess.run(
        command, cwd=ROOT, env=environment, capture_output=True, text=True
    )
    seconds = time.time() - started
    tail = (process.stdout or process.stderr or "").strip().splitlines()[-8:]
    for line in tail:
        log(f"    {line}")
    if process.returncode == 0:
        log(f"STEP OK {step} ({seconds:.0f}s)")
        return True
    log(f"STEP FAILED {step} (exit {process.returncode}, {seconds:.0f}s)")
    if required:
        log("PIPELINE ABORTED")
    return False


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--skip-download",
        action="store_true",
        help="use the pages already on disk instead of waiting for the WAF",
    )
    parser.add_argument(
        "--csv-root",
        help="build labels from pre-scraped annual CSV files instead of raw HTML",
    )
    args = parser.parse_args()

    python = sys.executable
    venv = str(VENV_PYTHON) if VENV_PYTHON.exists() else python
    if venv == python:
        log("warning: .venv not found; modelling steps may lack boosting libraries")

    log("PIPELINE START")

    if not args.skip_download and not args.csv_root:
        # Blocks on the WAF probe until access returns, then crawls politely.
        if not run("download_ridership", [python, "scripts/download_ridership.py"]):
            return

    build_labels_cmd = [python, "scripts/build_ridership_labels.py"]
    if args.csv_root:
        build_labels_cmd.extend(["--csv-root", args.csv_root])
    if not run("build_labels", build_labels_cmd):
        return

    labels = ROOT / "data" / "processed" / "labels.csv"
    row_count = (
        sum(1 for _ in labels.open(encoding="utf-8")) - 1 if labels.exists() else 0
    )
    if row_count <= 0:
        log("labels.csv is empty; not enough fiscal years were downloaded")
        log("PIPELINE ABORTED")
        return
    log(f"labels.csv has {row_count} rows")

    if not run("build_geography", [python, "scripts/build_geography.py"]):
        return

    history = ROOT / "data" / "processed" / "station_municipality_history.csv"
    if not history.exists():
        run("assign_municipality_history", [venv, "scripts/assign_municipality_history.py"])

    if not run("train_models", [venv, "scripts/train_models.py"]):
        return
    run("make_figures", [venv, "scripts/make_figures.py"], required=False)
    run("run_sensitivity", [venv, "scripts/run_sensitivity.py"], required=False)
    run(
        "validate_contract",
        [python, "scripts/validate_contract.py", "pred", "data/processed/pred.csv"],
        required=False,
    )

    # The scatter needs 担当B's half of the contract, which may not exist yet.
    impact = ROOT / "data" / "processed" / "impact.csv"
    if impact.exists():
        run("make_scatter", [venv, "scripts/make_scatter.py"], required=False)
    else:
        log("impact.csv not present; skipping the scatter (rerun make_scatter.py later)")

    log("PIPELINE DONE")


if __name__ == "__main__":
    main()
