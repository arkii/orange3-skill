"""End-to-end smoke test: build every example, run the saved .ows again, check results.

Usage: python3 tests/smoke.py [--python /path/to/python-with-orange] [--out DIR]
Without --python the interpreter recommended by `orange3_cli.py locate` is used.
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CLI = ROOT / "scripts" / "orange3_cli.py"


def call(py: str, *args: str) -> dict:
    proc = subprocess.run([py, str(CLI), *args], capture_output=True, text=True, encoding="utf-8")
    try:
        payload = json.loads(proc.stdout)
    except json.JSONDecodeError:
        sys.exit(f"non-JSON output from {' '.join(args)}:\n{proc.stdout[-2000:]}\n{proc.stderr[-2000:]}")
    if proc.returncode != 0 or payload.get("error"):
        sys.exit(f"{' '.join(args)} failed: {payload.get('error')}")
    return payload


def check(cond: bool, msg: str) -> None:
    if not cond:
        sys.exit(f"FAIL: {msg}")
    print(f"ok  {msg}")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--python")
    ap.add_argument("--out")
    args = ap.parse_args()

    py = args.python or call(sys.executable, "locate").get("recommended")
    if not py:
        sys.exit("no interpreter with Orange found; see references/install.md")
    out = Path(args.out) if args.out else Path(tempfile.mkdtemp(prefix="orange3-smoke-"))
    out.mkdir(parents=True, exist_ok=True)
    print(f"python: {py}\noutput: {out}")

    clf = call(
        py,
        "build",
        str(ROOT / "examples/classification-holdout.toml"),
        "-o",
        str(out / "clf.ows"),
        "--capture",
        str(out / "clf"),
        "--only",
        "score",
        "--sample-rows",
        "0",
    )
    check(clf["settled"] and not clf["problems"], "classification builds cleanly")
    scores = next(w for w in clf["widgets"] if w["widget"] == "Test and Score")["scores"]
    check(len(scores) == 3 and all(0.5 < s["AUC"] <= 1 for s in scores), "three models scored on hold-out")
    check((out / "clf/00_canvas.png").stat().st_size > 10_000, "canvas screenshot written")

    rerun = call(py, "run", str(out / "clf.ows"), "--only", "Confusion Matrix", "--sample-rows", "0")
    check(rerun["trusted"] and rerun["widgets"][0]["confusion_matrices"], "saved .ows reloads and re-runs")

    seg = call(
        py, "build", str(ROOT / "examples/kmeans-segmentation.toml"), "-o", str(out / "seg.ows"), "--sample-rows", "0"
    )
    km = next(w for w in seg["widgets"] if w["widget"] == "k-Means")
    check(seg["settled"] and km["k"] in range(2, 7) and len(km["silhouette_by_k"]) == 5, "k-Means picks k")

    info = call(py, "inspect", str(out / "clf.ows"))
    check(info["node_count"] == 9 and info["link_count"] == 9, "inspect reads the saved workflow")
    print("all smoke checks passed")


if __name__ == "__main__":
    main()
