"""Background 2 Hz nvidia-smi GPU telemetry collector & summarizer."""
from __future__ import annotations

import csv
import math
import subprocess
import threading
import time
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

import numpy as np


@dataclass(frozen=True)
class GpuTelemetryMetrics:
    csv_path: str
    samples: int
    vram_peak_mb: float
    vram_mean_mb: float
    power_avg_w: float
    power_max_w: float
    temp_max_c: float
    clock_gr_avg_mhz: float
    clock_mem_avg_mhz: float
    gpu_util_avg_pct: float
    power_throttle_pct: float
    thermal_throttle_pct: float

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


_QUERY_FIELDS = [
    "timestamp",
    "temperature.gpu",
    "clocks.gr",
    "clocks.mem",
    "power.draw",
    "memory.used",
    "utilization.gpu",
    "clocks_event_reasons.sw_power_cap",
    "clocks_event_reasons.hw_thermal_slowdown",
]


class GpuMonitor:
    def __init__(self, output_csv: Path, interval_s: float = 0.5) -> None:
        self.output_csv = output_csv
        self.interval_s = interval_s
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def start(self) -> None:
        self.output_csv.parent.mkdir(parents=True, exist_ok=True)
        self._stop.clear()
        self._thread = threading.Thread(target=self._loop, daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=5.0)
            self._thread = None

    def _loop(self) -> None:
        query = ",".join(_QUERY_FIELDS)
        with self.output_csv.open("w", encoding="utf-8", newline="") as fh:
            writer = csv.writer(fh)
            writer.writerow(_QUERY_FIELDS)
            while not self._stop.is_set():
                t0 = time.monotonic()
                try:
                    res = subprocess.run(
                        [
                            "nvidia-smi",
                            f"--query-gpu={query}",
                            "--format=csv,noheader,nounits",
                        ],
                        capture_output=True,
                        text=True,
                        timeout=3.0,
                        check=False,
                    )
                    if res.returncode == 0:
                        for line in res.stdout.strip().splitlines():
                            parts = [p.strip() for p in line.split(",")]
                            if len(parts) == len(_QUERY_FIELDS):
                                writer.writerow(parts)
                        fh.flush()
                except Exception:
                    pass
                elapsed = time.monotonic() - t0
                wait_s = max(0.05, self.interval_s - elapsed)
                self._stop.wait(wait_s)


def _to_float(val: str) -> float:
    try:
        return float(val)
    except (TypeError, ValueError):
        return math.nan


def parse_gpu_csv(csv_path: Path) -> GpuTelemetryMetrics:
    if not csv_path.exists():
        nan = math.nan
        return GpuTelemetryMetrics(str(csv_path), 0, nan, nan, nan, nan, nan, nan, nan, nan, nan, nan)

    temps, gr_clks, mem_clks, powers, vrams, utils = [], [], [], [], [], []
    pwr_cap, therm_slow = [], []
    with csv_path.open("r", encoding="utf-8", errors="replace", newline="") as fh:
        reader = csv.DictReader(fh)
        for row in reader:
            temps.append(_to_float(row.get("temperature.gpu", "")))
            gr_clks.append(_to_float(row.get("clocks.gr", "")))
            mem_clks.append(_to_float(row.get("clocks.mem", "")))
            powers.append(_to_float(row.get("power.draw", "")))
            vrams.append(_to_float(row.get("memory.used", "")))
            utils.append(_to_float(row.get("utilization.gpu", "")))
            pwr_cap.append((row.get("clocks_event_reasons.sw_power_cap", "")).strip().lower() == "active")
            therm_slow.append((row.get("clocks_event_reasons.hw_thermal_slowdown", "")).strip().lower() == "active")

    def _safe(arr: list[float], fn: Any) -> float:
        a = np.asarray([x for x in arr if np.isfinite(x)], dtype=np.float64)
        return float(fn(a)) if a.size else math.nan

    n = len(temps)
    return GpuTelemetryMetrics(
        csv_path=str(csv_path),
        samples=n,
        vram_peak_mb=_safe(vrams, np.max),
        vram_mean_mb=_safe(vrams, np.mean),
        power_avg_w=_safe(powers, np.mean),
        power_max_w=_safe(powers, np.max),
        temp_max_c=_safe(temps, np.max),
        clock_gr_avg_mhz=_safe(gr_clks, np.mean),
        clock_mem_avg_mhz=_safe(mem_clks, np.mean),
        gpu_util_avg_pct=_safe(utils, np.mean),
        power_throttle_pct=100.0 * sum(pwr_cap) / n if n else math.nan,
        thermal_throttle_pct=100.0 * sum(therm_slow) / n if n else math.nan,
    )
