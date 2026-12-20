"""M0 acceptance test: reproduce exact metrics on historical Feb 9 Cyberpunk benchmark."""
from __future__ import annotations

from pathlib import Path
import pytest

from harness.cyberpunk_parser import parse_benchmark_dir
from harness.paths import get_benchmark_results_dir


def test_historical_feb09_benchmark() -> None:
    bench_root = get_benchmark_results_dir()
    target = bench_root / "benchmark_2026-02-09_21-10-46"
    if not target.exists():
        pytest.skip(f"Historical benchmark fixture not found at {target}")

    m = parse_benchmark_dir(target)
    assert m.game_version == "2.31"
    assert m.resolution == "3440x1440"
    assert abs(m.duration_s - 64.391) < 0.002
    assert m.real_frame_count == 3581
    assert m.reported_frame_count == 5835
    assert m.inferred_displayed_frame_count == 5835
    assert m.mfg_ratio_histogram == {"1x": 2454, "3x": 1127}
    assert abs(m.real_avg_fps - 55.61) < 0.01
    assert abs(m.reported_avg_fps - 90.62) < 0.01
    assert abs(m.real_frame_time_sum_s - 64.393) < 0.01
    assert m.path_tracing_enabled is True
    assert m.dlss_rr_enabled is True
