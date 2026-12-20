"""Parser for Cyberpunk 2077 benchmarkResults (summary.json + frames.csv)."""
from __future__ import annotations

import json
import math
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

import numpy as np


@dataclass(frozen=True)
class CyberpunkBenchmarkMetrics:
    result_dir: str
    game_version: str
    gpu_name: str
    gpu_driver: str
    resolution: str
    duration_s: float
    reported_frame_count: int
    reported_avg_fps: float
    reported_min_fps: float
    reported_max_fps: float
    real_frame_count: int
    real_frame_time_sum_s: float
    real_avg_fps: float
    real_frametime_mean_ms: float
    real_frametime_median_ms: float
    real_frametime_p95_ms: float
    real_frametime_p99_ms: float
    real_frametime_p999_ms: float
    real_p1_low_fps: float
    real_p01_low_fps: float
    dlss_fg_avg_fps: float
    dlss_fg_p1_low_fps: float
    dlss_fg_p01_low_fps: float
    inferred_displayed_frame_count: int
    effective_mfg_ratio: float
    mfg_ratio_histogram: dict[str, int]
    pct_real_over_16_7ms: float
    pct_real_over_25ms: float
    pct_fg_over_10_42ms: float
    dlss_enabled: bool
    dlss_quality: int
    dlss_preset: int
    dlss_rr_enabled: bool
    dlss_fg_enabled: bool
    dlss_mfg_enabled: bool
    dlss_mfg_frames_to_gen: int
    path_tracing_enabled: bool
    raw_summary: dict[str, Any]

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def _tail_low_fps(frame_times_ms: np.ndarray, tail_fraction: float) -> float:
    """Compute standard 1% or 0.1% low FPS as 1000 / mean(slowest tail_fraction of frames)."""
    if frame_times_ms.size == 0:
        return math.nan
    n_tail = max(1, int(math.ceil(frame_times_ms.size * tail_fraction)))
    slowest = np.partition(frame_times_ms, frame_times_ms.size - n_tail)[-n_tail:]
    mean_ms = float(np.mean(slowest))
    return 1000.0 / mean_ms if mean_ms > 0 else math.nan


def parse_frames_csv(frames_csv: Path) -> tuple[np.ndarray, np.ndarray]:
    """Parse Cyberpunk's frames.csv (handles the 7-header / 5-column quirk).

    Returns:
        real_ms: shape (N,) array of real engine frame times in ms (col 1)
        dlss_fg_ms: shape (N,) array of DLSS Frame Generation frame times in ms (col 2)
    """
    real_list: list[float] = []
    fg_list: list[float] = []
    with frames_csv.open("r", encoding="utf-8", errors="replace") as fh:
        header = fh.readline()
        if not header:
            raise ValueError(f"Empty frames.csv: {frames_csv}")
        for line_no, raw in enumerate(fh, start=2):
            line = raw.strip()
            if not line:
                continue
            parts = [p.strip() for p in line.split(",")]
            if len(parts) < 3:
                raise ValueError(f"Unexpected column count on line {line_no} of {frames_csv}: {line!r}")
            real_ms = float(parts[1])
            fg_ms = float(parts[2])
            real_list.append(real_ms)
            fg_list.append(fg_ms)
    return np.asarray(real_list, dtype=np.float64), np.asarray(fg_list, dtype=np.float64)


def parse_benchmark_dir(result_dir: Path) -> CyberpunkBenchmarkMetrics:
    summary_path = result_dir / "summary.json"
    frames_path = result_dir / "frames.csv"
    if not summary_path.exists():
        raise FileNotFoundError(f"Missing summary.json in {result_dir}")
    if not frames_path.exists():
        raise FileNotFoundError(f"Missing frames.csv in {result_dir}")

    summary_root = json.loads(summary_path.read_text(encoding="utf-8"))
    data = summary_root.get("Data", summary_root)

    real_ms, fg_ms = parse_frames_csv(frames_path)
    real_count = int(real_ms.size)
    duration_s = float(data["time"])
    real_sum_s = float(np.sum(real_ms) / 1000.0)
    real_avg_fps = real_count / duration_s if duration_s > 0 else math.nan

    # Compute per-engine-frame MFG multiplier ratio (real_ms / fg_ms), rounded to nearest int.
    hist: dict[str, int] = {}
    inferred_displayed = 0
    for r, g in zip(real_ms, fg_ms):
        if g > 0:
            mult = max(1, int(round(r / g)))
        else:
            mult = 1
        key = f"{mult}x"
        hist[key] = hist.get(key, 0) + 1
        inferred_displayed += mult

    # For FG displayed frame metrics, expand each engine frame by its multiplier (approximating paced intervals).
    fg_mean_fps = inferred_displayed / duration_s if duration_s > 0 else math.nan
    fg_expanded = np.repeat(fg_ms, [max(1, int(round(r / g))) if g > 0 else 1 for r, g in zip(real_ms, fg_ms)])

    reported_frame_count = int(data["frameNumber"])
    effective_mfg_ratio = (reported_frame_count / real_count) if real_count > 0 else math.nan

    return CyberpunkBenchmarkMetrics(
        result_dir=str(result_dir),
        game_version=str(data.get("gameVersion", "")),
        gpu_name=str(data.get("gpuName", "")),
        gpu_driver=str(data.get("gpuDriverVersion", "")),
        resolution=f"{data.get('renderWidth', 0)}x{data.get('renderHeight', 0)}",
        duration_s=duration_s,
        reported_frame_count=reported_frame_count,
        reported_avg_fps=float(data["averageFps"]),
        reported_min_fps=float(data.get("minFps", math.nan)),
        reported_max_fps=float(data.get("maxFps", math.nan)),
        real_frame_count=real_count,
        real_frame_time_sum_s=real_sum_s,
        real_avg_fps=real_avg_fps,
        real_frametime_mean_ms=float(np.mean(real_ms)) if real_count else math.nan,
        real_frametime_median_ms=float(np.median(real_ms)) if real_count else math.nan,
        real_frametime_p95_ms=float(np.percentile(real_ms, 95)) if real_count else math.nan,
        real_frametime_p99_ms=float(np.percentile(real_ms, 99)) if real_count else math.nan,
        real_frametime_p999_ms=float(np.percentile(real_ms, 99.9)) if real_count else math.nan,
        real_p1_low_fps=_tail_low_fps(real_ms, 0.01),
        real_p01_low_fps=_tail_low_fps(real_ms, 0.001),
        dlss_fg_avg_fps=fg_mean_fps,
        dlss_fg_p1_low_fps=_tail_low_fps(fg_expanded, 0.01),
        dlss_fg_p01_low_fps=_tail_low_fps(fg_expanded, 0.001),
        inferred_displayed_frame_count=inferred_displayed,
        effective_mfg_ratio=effective_mfg_ratio,
        mfg_ratio_histogram=hist,
        pct_real_over_16_7ms=float(100.0 * np.mean(real_ms > 16.7)) if real_count else math.nan,
        pct_real_over_25ms=float(100.0 * np.mean(real_ms > 25.0)) if real_count else math.nan,
        pct_fg_over_10_42ms=float(100.0 * np.mean(fg_expanded > 10.42)) if fg_expanded.size else math.nan,
        dlss_enabled=bool(data.get("DLSSEnabled", False)),
        dlss_quality=int(data.get("DLSSQuality", -1)),
        dlss_preset=int(data.get("DLSSPreset", -1)),
        dlss_rr_enabled=bool(data.get("DLSSDEnabled", False)),
        dlss_fg_enabled=bool(data.get("DLSSFrameGenEnabled", False)),
        dlss_mfg_enabled=bool(data.get("DLSSMultiFrameGenEnabled", False)),
        dlss_mfg_frames_to_gen=int(data.get("DLSSMultiFrameGenFrameToGenerate", 0)),
        path_tracing_enabled=bool(data.get("rayTracedPathTracingEnabled", False)),
        raw_summary=data,
    )
