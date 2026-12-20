"""Experiment ledger (results.tsv) writer and campaign comparator."""
from __future__ import annotations

import csv
import math
from pathlib import Path
from typing import Any

from .paths import RESULTS_TSV

COLUMNS = [
    "run_id",
    "timestamp_utc",
    "campaign",
    "profile",
    "category",
    "status",
    "steam_build",
    "game_version",
    "resolution",
    "path_tracing",
    "dlss_preset",
    "mfg_mode",
    "real_fps",
    "real_p1_fps",
    "real_p01_fps",
    "real_ft_p99_ms",
    "reported_fps",
    "fv_displayed_fps",
    "fv_p1_fps",
    "fv_ft_p99_ms",
    "fv_pcl_mean_ms",
    "fv_pcl_p95_ms",
    "display_target",
    "effective_mfg",
    "vram_peak_mb",
    "power_avg_w",
    "temp_max_c",
    "power_throttle_pct",
    "notes",
]


def _fmt(val: Any, digits: int = 2) -> str:
    if val is None:
        return ""
    if isinstance(val, float):
        if not math.isfinite(val):
            return ""
        return f"{val:.{digits}f}"
    return str(val)


def append_result(row: dict[str, Any], tsv_path: Path = RESULTS_TSV) -> None:
    exists = tsv_path.exists() and tsv_path.stat().st_size > 0
    with tsv_path.open("a", encoding="utf-8", newline="") as fh:
        writer = csv.writer(fh, delimiter="\t")
        if not exists:
            writer.writerow(COLUMNS)
        writer.writerow([_fmt(row.get(c)) for c in COLUMNS])


def load_results(tsv_path: Path = RESULTS_TSV, campaign: str | None = None) -> list[dict[str, str]]:
    if not tsv_path.exists():
        return []
    with tsv_path.open("r", encoding="utf-8", newline="") as fh:
        reader = csv.DictReader(fh, delimiter="\t")
        rows = list(reader)
    if campaign:
        rows = [r for r in rows if r.get("campaign") == campaign]
    return rows
