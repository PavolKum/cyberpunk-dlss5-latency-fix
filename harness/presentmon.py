"""PresentMon_x64.exe launcher and CSV telemetry parser (supports PresentMon v1 & v2 columns)."""
from __future__ import annotations

import csv
import math
import subprocess
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

import numpy as np

from .paths import PRESENTMON_EXE


@dataclass(frozen=True)
class PresentMonMetrics:
    csv_path: str
    available: bool
    error: str
    total_rows: int
    displayed_rows: int
    dropped_rows: int
    dropped_pct: float
    duration_s: float
    displayed_avg_fps: float
    frametime_mean_ms: float
    frametime_median_ms: float
    frametime_p95_ms: float
    frametime_p99_ms: float
    frametime_p999_ms: float
    p1_low_fps: float
    p01_low_fps: float
    pct_over_10_42ms: float
    gpu_busy_mean_ms: float
    display_latency_mean_ms: float
    display_latency_p95_ms: float
    input_latency_mean_ms: float
    frame_type_counts: dict[str, int]
    columns_present: list[str]

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def _empty_metrics(csv_path: Path, error: str) -> PresentMonMetrics:
    nan = math.nan
    return PresentMonMetrics(
        csv_path=str(csv_path),
        available=False,
        error=error,
        total_rows=0,
        displayed_rows=0,
        dropped_rows=0,
        dropped_pct=nan,
        duration_s=nan,
        displayed_avg_fps=nan,
        frametime_mean_ms=nan,
        frametime_median_ms=nan,
        frametime_p95_ms=nan,
        frametime_p99_ms=nan,
        frametime_p999_ms=nan,
        p1_low_fps=nan,
        p01_low_fps=nan,
        pct_over_10_42ms=nan,
        gpu_busy_mean_ms=nan,
        display_latency_mean_ms=nan,
        display_latency_p95_ms=nan,
        input_latency_mean_ms=nan,
        frame_type_counts={},
        columns_present=[],
    )


def _tail_low_fps(vals_ms: np.ndarray, frac: float) -> float:
    if vals_ms.size == 0:
        return math.nan
    n = max(1, int(math.ceil(vals_ms.size * frac)))
    slow = np.partition(vals_ms, vals_ms.size - n)[-n:]
    m = float(np.mean(slow))
    return 1000.0 / m if m > 0 else math.nan


def _parse_float(raw: str | None) -> float:
    if raw is None:
        return math.nan
    s = raw.strip()
    if not s or s.upper() in {"NA", "N/A", "NAN", "NONE"}:
        return math.nan
    try:
        return float(s)
    except ValueError:
        return math.nan


class PresentMonRecorder:
    """Starts PresentMon_x64.exe targeting Cyberpunk2077.exe and stops cleanly."""

    def __init__(
        self,
        output_csv: Path,
        process_name: str = "Cyberpunk2077.exe",
        session_name: str = "CP2077Bench",
        track_frame_type: bool = True,
    ) -> None:
        self.output_csv = output_csv
        self.process_name = process_name
        self.session_name = session_name
        self.track_frame_type = track_frame_type
        self.proc: subprocess.Popen[str] | None = None
        self.stderr_log = output_csv.with_suffix(".stderr.log")
        self._stderr_fh: Any = None

    def start(self) -> bool:
        if not PRESENTMON_EXE.exists():
            return False
        self.output_csv.parent.mkdir(parents=True, exist_ok=True)
        cmd = [
            str(PRESENTMON_EXE),
            "--process_name",
            self.process_name,
            "--session_name",
            self.session_name,
            "--stop_existing_session",
            "--no_console_stats",
            "--output_file",
            str(self.output_csv),
        ]
        if self.track_frame_type:
            cmd.append("--track_frame_type")

        self._stderr_fh = self.stderr_log.open("w", encoding="utf-8", errors="replace")
        self.proc = subprocess.Popen(
            cmd,
            stdout=subprocess.DEVNULL,
            stderr=self._stderr_fh,
            text=True,
        )
        return True

    def stop(self, timeout_s: float = 10.0) -> None:
        if self.proc is None:
            return
        try:
            # Ask PresentMon to terminate its own ETW session cleanly so CSV flushes.
            subprocess.run(
                [
                    str(PRESENTMON_EXE),
                    "--session_name",
                    self.session_name,
                    "--terminate_existing_session",
                ],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=timeout_s,
                check=False,
            )
            try:
                self.proc.wait(timeout=timeout_s)
            except subprocess.TimeoutExpired:
                self.proc.terminate()
                try:
                    self.proc.wait(timeout=5.0)
                except subprocess.TimeoutExpired:
                    self.proc.kill()
        finally:
            if self._stderr_fh is not None:
                self._stderr_fh.close()
                self._stderr_fh = None
            self.proc = None


def _pick_column(headers: list[str], candidates: list[str]) -> str | None:
    lower_map = {h.lower(): h for h in headers}
    for c in candidates:
        if c.lower() in lower_map:
            return lower_map[c.lower()]
    return None


def parse_presentmon_csv(
    csv_path: Path,
    trim_window_s: float | None = None,
) -> PresentMonMetrics:
    """Parse a PresentMon CSV file.

    If `trim_window_s` is provided (e.g., Cyberpunk's ~64.4 s benchmark duration),
    we focus on the last `trim_window_s` seconds before the final 2 seconds of exit
    teardown when the trace includes startup loading screens.
    """
    if not csv_path.exists():
        return _empty_metrics(csv_path, "PresentMon CSV not created (may require elevated privileges for ETW)")
    if csv_path.stat().st_size == 0:
        return _empty_metrics(csv_path, "PresentMon CSV is empty")

    with csv_path.open("r", encoding="utf-8", errors="replace", newline="") as fh:
        reader = csv.DictReader(fh)
        headers = list(reader.fieldnames or [])
        if not headers:
            return _empty_metrics(csv_path, "PresentMon CSV missing headers")

        col_time = _pick_column(headers, ["CPUStartTime", "TimeInSeconds"])
        col_ft = _pick_column(headers, ["MsBetweenDisplayChange", "FrameTime", "MsBetweenPresents"])
        col_present_ft = _pick_column(headers, ["FrameTime", "MsBetweenPresents"])
        col_gpu_busy = _pick_column(headers, ["GPUBusy", "MsGPUActive", "GPUTime"])
        col_disp_lat = _pick_column(headers, ["DisplayLatency", "MsUntilDisplayed"])
        col_input_lat = _pick_column(
            headers,
            [
                "ClickToPhotonLatency",
                "MsClickToPhotonLatency",
                "AllInputToPhotonLatency",
                "MsAllInputToPhotonLatency",
            ],
        )
        col_dropped = _pick_column(headers, ["Dropped"])
        col_frame_type = _pick_column(headers, ["FrameType"])

        rows = list(reader)

    if not rows:
        return _empty_metrics(csv_path, "PresentMon CSV contains 0 frame rows")

    times = np.array([_parse_float(r.get(col_time)) if col_time else math.nan for r in rows], dtype=np.float64)
    # Optional slice to benchmark active window (skip startup menu/loading).
    if trim_window_s is not None and col_time and np.isfinite(times).any():
        valid_t = times[np.isfinite(times)]
        if valid_t.size > 10 and (valid_t[-1] - valid_t[0]) > (trim_window_s + 5.0):
            t_end = valid_t[-1] - 1.5
            t_start = t_end - trim_window_s
            rows = [r for r, t in zip(rows, times) if np.isfinite(t) and t_start <= t <= t_end]
            times = np.array([_parse_float(r.get(col_time)) for r in rows], dtype=np.float64)

    total = len(rows)
    if total == 0:
        return _empty_metrics(csv_path, "No PresentMon rows inside active benchmark window")

    ft_vals: list[float] = []
    gpu_busy_vals: list[float] = []
    disp_lat_vals: list[float] = []
    input_lat_vals: list[float] = []
    frame_types: dict[str, int] = {}
    dropped = 0

    for r in rows:
        is_dropped = False
        if col_dropped:
            dv = (r.get(col_dropped) or "").strip().lower()
            is_dropped = dv in {"1", "true", "yes"}
        if is_dropped:
            dropped += 1

        ft = _parse_float(r.get(col_ft)) if col_ft else math.nan
        if not np.isfinite(ft) and col_present_ft:
            ft = _parse_float(r.get(col_present_ft))
        if np.isfinite(ft) and ft > 0 and not is_dropped:
            ft_vals.append(ft)

        if col_gpu_busy:
            gb = _parse_float(r.get(col_gpu_busy))
            if np.isfinite(gb) and gb >= 0:
                gpu_busy_vals.append(gb)

        if col_disp_lat:
            dl = _parse_float(r.get(col_disp_lat))
            if np.isfinite(dl) and dl >= 0:
                disp_lat_vals.append(dl)

        if col_input_lat:
            il = _parse_float(r.get(col_input_lat))
            if np.isfinite(il) and il >= 0:
                input_lat_vals.append(il)

        if col_frame_type:
            ft_label = (r.get(col_frame_type) or "Unknown").strip() or "Unknown"
            frame_types[ft_label] = frame_types.get(ft_label, 0) + 1

    ft_arr = np.asarray(ft_vals, dtype=np.float64)
    gpu_arr = np.asarray(gpu_busy_vals, dtype=np.float64)
    dl_arr = np.asarray(disp_lat_vals, dtype=np.float64)
    il_arr = np.asarray(input_lat_vals, dtype=np.float64)

    valid_t = times[np.isfinite(times)]
    duration_s = float(valid_t[-1] - valid_t[0]) if valid_t.size >= 2 else (float(np.sum(ft_arr) / 1000.0) if ft_arr.size else math.nan)
    displayed_rows = int(ft_arr.size)
    disp_fps = (displayed_rows / duration_s) if (duration_s and np.isfinite(duration_s) and duration_s > 0) else (1000.0 / float(np.mean(ft_arr)) if ft_arr.size else math.nan)

    return PresentMonMetrics(
        csv_path=str(csv_path),
        available=True,
        error="",
        total_rows=total,
        displayed_rows=displayed_rows,
        dropped_rows=dropped,
        dropped_pct=100.0 * dropped / total if total else math.nan,
        duration_s=duration_s,
        displayed_avg_fps=disp_fps,
        frametime_mean_ms=float(np.mean(ft_arr)) if ft_arr.size else math.nan,
        frametime_median_ms=float(np.median(ft_arr)) if ft_arr.size else math.nan,
        frametime_p95_ms=float(np.percentile(ft_arr, 95)) if ft_arr.size else math.nan,
        frametime_p99_ms=float(np.percentile(ft_arr, 99)) if ft_arr.size else math.nan,
        frametime_p999_ms=float(np.percentile(ft_arr, 99.9)) if ft_arr.size else math.nan,
        p1_low_fps=_tail_low_fps(ft_arr, 0.01),
        p01_low_fps=_tail_low_fps(ft_arr, 0.001),
        pct_over_10_42ms=float(100.0 * np.mean(ft_arr > 10.42)) if ft_arr.size else math.nan,
        gpu_busy_mean_ms=float(np.mean(gpu_arr)) if gpu_arr.size else math.nan,
        display_latency_mean_ms=float(np.mean(dl_arr)) if dl_arr.size else math.nan,
        display_latency_p95_ms=float(np.percentile(dl_arr, 95)) if dl_arr.size else math.nan,
        input_latency_mean_ms=float(np.mean(il_arr)) if il_arr.size else math.nan,
        frame_type_counts=frame_types,
        columns_present=headers,
    )
